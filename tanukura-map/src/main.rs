use clap::{Parser, Subcommand};
use ignore::WalkBuilder;
use rayon::prelude::*;
use rustpython_parser::ast::{self, Constant, Expr, Ranged, Stmt};
use rustpython_parser::Parse;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Instant, UNIX_EPOCH};

const SCHEMA_VERSION: &str = "tanukura.repo_map/v1";
const ENGINE_NAME: &str = "tanukura-map-rust";
const CACHE_VERSION: u32 = 1;

const SKIP_DIRS: &[&str] = &[
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".pytest_tmp",
    ".ruff_cache",
    ".mypy_cache",
    "node_modules",
    "target",
    "dist",
    "build",
    "_backups",
];

#[derive(Parser, Debug)]
#[command(
    name = "tanukura-map",
    version,
    about = "Fast native Rust Python semantic repo-map, caller graph, and AST guardrail indexer."
)]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand, Debug)]
enum Commands {
    /// Emit a compact Tier-1 skeleton of modules, exports, symbols, and dependency hubs.
    Overview {
        /// Path to the Python repository or directory to index.
        repo: PathBuf,
        /// Optional path to an incremental mtime+size JSON cache file.
        #[arg(long)]
        cache: Option<PathBuf>,
        /// Maximum number of modules to include in the overview list.
        #[arg(long, default_value_t = 100)]
        max_modules: usize,
        /// Exclude test files (tests/, e2e_suite/, test_*.py) from overview output.
        #[arg(long)]
        no_tests: bool,
        /// Output machine-readable JSON (default true when piped, flag kept for symmetry).
        #[arg(long)]
        json: bool,
    },
    /// Tier-2 zoom-in: locate exact symbols, typed signatures, line ranges, and reverse importers.
    Query {
        /// Path to the Python repository or directory to index.
        repo: PathBuf,
        /// Symbol name, dotted Python entrypoint, or natural-language keywords.
        query: String,
        /// Maximum results to return.
        #[arg(long, default_value_t = 12)]
        limit: usize,
        /// Exclude test files (tests/, e2e_suite/, test_*.py) from matches.
        #[arg(long)]
        no_tests: bool,
        /// Optional path to an incremental mtime+size JSON cache file.
        #[arg(long)]
        cache: Option<PathBuf>,
        /// Output machine-readable JSON.
        #[arg(long)]
        json: bool,
    },
    /// Blast-radius lookup: find modules importing or referencing a symbol/module.
    Callers {
        /// Path to the Python repository or directory to index.
        repo: PathBuf,
        /// Module name, dotted path, or symbol identifier.
        target: String,
        /// Maximum caller hits to return.
        #[arg(long, default_value_t = 30)]
        limit: usize,
        /// Exclude test files (tests/, e2e_suite/, test_*.py) from caller hits.
        #[arg(long)]
        no_tests: bool,
        /// Optional path to an incremental mtime+size JSON cache file.
        #[arg(long)]
        cache: Option<PathBuf>,
        /// Output machine-readable JSON.
        #[arg(long)]
        json: bool,
    },
    /// Instant AST audit for Tanukura durability guardrails (AP-DUR-001) and syntax errors.
    Audit {
        /// Path to the Python repository or directory to audit.
        repo: PathBuf,
        /// Include test files in audit findings.
        #[arg(long)]
        include_tests: bool,
        /// Optional path to an incremental mtime+size JSON cache file.
        #[arg(long)]
        cache: Option<PathBuf>,
        /// Output machine-readable JSON.
        #[arg(long)]
        json: bool,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct ImportRecord {
    module: String,
    names: Vec<String>,
    line: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct SymbolRecord {
    name: String,
    qualname: String,
    kind: String, // "class" | "function" | "async_function" | "method" | "async_method"
    line_start: usize,
    line_end: usize,
    signature: String,
    decorators: Vec<String>,
    doc: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct AuditFinding {
    rule: String,
    file: String,
    line: usize,
    call: String,
    detail: String,
    in_tests: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct FileIndex {
    rel_path: String,
    module: String,
    mtime_ns: u128,
    size_bytes: u64,
    lines: usize,
    doc: String,
    exports: Vec<String>,
    imports: Vec<ImportRecord>,
    symbols: Vec<SymbolRecord>,
    audit_findings: Vec<AuditFinding>,
    parse_error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct DiskCache {
    version: u32,
    files: BTreeMap<String, FileIndex>,
}

struct IndexBundle {
    repo_root: PathBuf,
    files: Vec<FileIndex>,
    files_parsed: usize,
    files_cached: usize,
    elapsed_ms: f64,
    importers_by_module: HashMap<String, Vec<String>>,
}

struct LineIndex {
    starts: Vec<usize>,
}

impl LineIndex {
    fn new(src: &str) -> Self {
        let mut starts = vec![0usize];
        for (i, b) in src.bytes().enumerate() {
            if b == b'\n' {
                starts.push(i + 1);
            }
        }
        Self { starts }
    }

    fn line_of(&self, offset: usize) -> usize {
        self.starts.partition_point(|&s| s <= offset)
    }

    fn total_lines(&self) -> usize {
        self.starts.len()
    }
}

fn slice_source(src: &str, start: usize, end: usize) -> String {
    let s = start.min(src.len());
    let e = end.min(src.len()).max(s);
    src.get(s..e)
        .unwrap_or("")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn first_doc_line(body: &[Stmt]) -> String {
    if let Some(Stmt::Expr(expr_stmt)) = body.first() {
        if let Expr::Constant(c) = expr_stmt.value.as_ref() {
            if let Constant::Str(s) = &c.value {
                for line in s.lines() {
                    let trimmed = line.trim();
                    if !trimmed.is_empty() {
                        return trimmed.chars().take(160).collect();
                    }
                }
            }
        }
    }
    String::new()
}

fn extract_all_exports(stmts: &[Stmt]) -> Vec<String> {
    let mut exports = Vec::new();
    for stmt in stmts {
        let value_opt = match stmt {
            Stmt::Assign(a) => {
                let is_all = a.targets.iter().any(|t| {
                    matches!(t, Expr::Name(n) if n.id.as_str() == "__all__")
                });
                if is_all {
                    Some(a.value.as_ref())
                } else {
                    None
                }
            }
            Stmt::AnnAssign(a) => {
                let is_all = matches!(a.target.as_ref(), Expr::Name(n) if n.id.as_str() == "__all__");
                if is_all {
                    a.value.as_deref()
                } else {
                    None
                }
            }
            _ => None,
        };
        if let Some(val) = value_opt {
            let elts = match val {
                Expr::List(l) => Some(&l.elts),
                Expr::Tuple(t) => Some(&t.elts),
                _ => None,
            };
            if let Some(items) = elts {
                for item in items {
                    if let Expr::Constant(c) = item {
                        if let Constant::Str(s) = &c.value {
                            exports.push(s.clone());
                        }
                    }
                }
            }
        }
    }
    exports
}

fn format_arg(arg: &ast::ArgWithDefault, src: &str) -> String {
    let mut out = arg.def.arg.to_string();
    if let Some(ann) = &arg.def.annotation {
        let r = ann.range();
        let ann_txt = slice_source(src, r.start().to_usize(), r.end().to_usize());
        if !ann_txt.is_empty() {
            out.push_str(": ");
            out.push_str(&ann_txt);
        }
    }
    if let Some(def) = &arg.default {
        let r = def.range();
        let def_txt = slice_source(src, r.start().to_usize(), r.end().to_usize());
        if !def_txt.is_empty() {
            out.push_str(" = ");
            if def_txt.len() > 32 {
                out.push_str(&def_txt.chars().take(29).collect::<String>());
                out.push_str("...");
            } else {
                out.push_str(&def_txt);
            }
        }
    }
    out
}

fn format_arguments(args: &ast::Arguments, src: &str) -> String {
    let mut parts: Vec<String> = Vec::new();
    for a in &args.posonlyargs {
        parts.push(format_arg(a, src));
    }
    if !args.posonlyargs.is_empty() {
        parts.push("/".to_string());
    }
    for a in &args.args {
        parts.push(format_arg(a, src));
    }
    if let Some(vararg) = &args.vararg {
        let mut s = format!("*{}", vararg.arg);
        if let Some(ann) = &vararg.annotation {
            let r = ann.range();
            s.push_str(": ");
            s.push_str(&slice_source(src, r.start().to_usize(), r.end().to_usize()));
        }
        parts.push(s);
    } else if !args.kwonlyargs.is_empty() {
        parts.push("*".to_string());
    }
    for a in &args.kwonlyargs {
        parts.push(format_arg(a, src));
    }
    if let Some(kwarg) = &args.kwarg {
        let mut s = format!("**{}", kwarg.arg);
        if let Some(ann) = &kwarg.annotation {
            let r = ann.range();
            s.push_str(": ");
            s.push_str(&slice_source(src, r.start().to_usize(), r.end().to_usize()));
        }
        parts.push(s);
    }
    parts.join(", ")
}

fn format_decorators(decs: &[Expr], src: &str) -> Vec<String> {
    decs.iter()
        .map(|d| {
            let r = d.range();
            format!("@{}", slice_source(src, r.start().to_usize(), r.end().to_usize()))
        })
        .collect()
}

fn collect_symbols_from_body(
    stmts: &[Stmt],
    src: &str,
    line_idx: &LineIndex,
    class_prefix: Option<&str>,
    out: &mut Vec<SymbolRecord>,
) {
    for stmt in stmts {
        match stmt {
            Stmt::FunctionDef(f) => {
                let name = f.name.to_string();
                let qualname = match class_prefix {
                    Some(c) => format!("{c}.{name}"),
                    None => name.clone(),
                };
                let args_str = format_arguments(&f.args, src);
                let ret_str = f
                    .returns
                    .as_deref()
                    .map(|ret| {
                        let r = ret.range();
                        format!(" -> {}", slice_source(src, r.start().to_usize(), r.end().to_usize()))
                    })
                    .unwrap_or_default();
                let r = f.range();
                out.push(SymbolRecord {
                    name: name.clone(),
                    qualname,
                    kind: if class_prefix.is_some() {
                        "method".to_string()
                    } else {
                        "function".to_string()
                    },
                    line_start: line_idx.line_of(r.start().to_usize()),
                    line_end: line_idx.line_of(r.end().to_usize().saturating_sub(1)),
                    signature: format!("def {name}({args_str}){ret_str}"),
                    decorators: format_decorators(&f.decorator_list, src),
                    doc: first_doc_line(&f.body),
                });
            }
            Stmt::AsyncFunctionDef(f) => {
                let name = f.name.to_string();
                let qualname = match class_prefix {
                    Some(c) => format!("{c}.{name}"),
                    None => name.clone(),
                };
                let args_str = format_arguments(&f.args, src);
                let ret_str = f
                    .returns
                    .as_deref()
                    .map(|ret| {
                        let r = ret.range();
                        format!(" -> {}", slice_source(src, r.start().to_usize(), r.end().to_usize()))
                    })
                    .unwrap_or_default();
                let r = f.range();
                out.push(SymbolRecord {
                    name: name.clone(),
                    qualname,
                    kind: if class_prefix.is_some() {
                        "async_method".to_string()
                    } else {
                        "async_function".to_string()
                    },
                    line_start: line_idx.line_of(r.start().to_usize()),
                    line_end: line_idx.line_of(r.end().to_usize().saturating_sub(1)),
                    signature: format!("async def {name}({args_str}){ret_str}"),
                    decorators: format_decorators(&f.decorator_list, src),
                    doc: first_doc_line(&f.body),
                });
            }
            Stmt::ClassDef(c) => {
                let name = c.name.to_string();
                let qualname = match class_prefix {
                    Some(p) => format!("{p}.{name}"),
                    None => name.clone(),
                };
                let bases: Vec<String> = c
                    .bases
                    .iter()
                    .map(|b| {
                        let r = b.range();
                        slice_source(src, r.start().to_usize(), r.end().to_usize())
                    })
                    .collect();
                let sig = if bases.is_empty() {
                    format!("class {name}")
                } else {
                    format!("class {name}({})", bases.join(", "))
                };
                let r = c.range();
                out.push(SymbolRecord {
                    name: name.clone(),
                    qualname: qualname.clone(),
                    kind: "class".to_string(),
                    line_start: line_idx.line_of(r.start().to_usize()),
                    line_end: line_idx.line_of(r.end().to_usize().saturating_sub(1)),
                    signature: sig,
                    decorators: format_decorators(&c.decorator_list, src),
                    doc: first_doc_line(&c.body),
                });
                collect_symbols_from_body(&c.body, src, line_idx, Some(&qualname), out);
            }
            _ => {}
        }
    }
}

fn collect_imports_and_audit(
    stmts: &[Stmt],
    rel_path: &str,
    in_tests: bool,
    is_atomic_helper: bool,
    line_idx: &LineIndex,
    imports: &mut Vec<ImportRecord>,
    findings: &mut Vec<AuditFinding>,
) {
    for stmt in stmts {
        match stmt {
            Stmt::Import(imp) => {
                let line = line_idx.line_of(imp.range().start().to_usize());
                for alias in &imp.names {
                    imports.push(ImportRecord {
                        module: alias.name.to_string(),
                        names: vec![],
                        line,
                    });
                }
            }
            Stmt::ImportFrom(imp) => {
                let line = line_idx.line_of(imp.range().start().to_usize());
                let dots = ".".repeat(imp.level.map(|u| u.to_u32() as usize).unwrap_or(0));
                let module = match &imp.module {
                    Some(m) => format!("{dots}{m}"),
                    None => dots,
                };
                let names: Vec<String> = imp.names.iter().map(|a| a.name.to_string()).collect();
                imports.push(ImportRecord {
                    module,
                    names,
                    line,
                });
            }
            Stmt::FunctionDef(f) => {
                collect_imports_and_audit(
                    &f.body,
                    rel_path,
                    in_tests,
                    is_atomic_helper,
                    line_idx,
                    imports,
                    findings,
                );
            }
            Stmt::AsyncFunctionDef(f) => {
                collect_imports_and_audit(
                    &f.body,
                    rel_path,
                    in_tests,
                    is_atomic_helper,
                    line_idx,
                    imports,
                    findings,
                );
            }
            Stmt::ClassDef(c) => {
                collect_imports_and_audit(
                    &c.body,
                    rel_path,
                    in_tests,
                    is_atomic_helper,
                    line_idx,
                    imports,
                    findings,
                );
            }
            Stmt::If(s) => {
                audit_expr(&s.test, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                collect_imports_and_audit(&s.orelse, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::For(s) => {
                audit_expr(&s.iter, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                collect_imports_and_audit(&s.orelse, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::AsyncFor(s) => {
                audit_expr(&s.iter, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                collect_imports_and_audit(&s.orelse, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::While(s) => {
                audit_expr(&s.test, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                collect_imports_and_audit(&s.orelse, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::With(s) => {
                for item in &s.items {
                    audit_expr(&item.context_expr, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                }
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::AsyncWith(s) => {
                for item in &s.items {
                    audit_expr(&item.context_expr, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                }
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::Try(s) => {
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                for h in &s.handlers {
                    let ast::ExceptHandler::ExceptHandler(eh) = h;
                    collect_imports_and_audit(&eh.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                }
                collect_imports_and_audit(&s.orelse, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                collect_imports_and_audit(&s.finalbody, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::TryStar(s) => {
                collect_imports_and_audit(&s.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                for h in &s.handlers {
                    let ast::ExceptHandler::ExceptHandler(eh) = h;
                    collect_imports_and_audit(&eh.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                }
                collect_imports_and_audit(&s.orelse, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                collect_imports_and_audit(&s.finalbody, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
            }
            Stmt::Match(s) => {
                audit_expr(&s.subject, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                for case in &s.cases {
                    collect_imports_and_audit(&case.body, rel_path, in_tests, is_atomic_helper, line_idx, imports, findings);
                }
            }
            Stmt::Expr(s) => {
                audit_expr(&s.value, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
            Stmt::Assign(s) => {
                audit_expr(&s.value, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
            Stmt::AnnAssign(s) => {
                if let Some(v) = &s.value {
                    audit_expr(v, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                }
            }
            Stmt::Return(s) => {
                if let Some(v) = &s.value {
                    audit_expr(v, rel_path, in_tests, is_atomic_helper, line_idx, findings);
                }
            }
            _ => {}
        }
    }
}

fn audit_expr(
    expr: &Expr,
    rel_path: &str,
    in_tests: bool,
    is_atomic_helper: bool,
    line_idx: &LineIndex,
    findings: &mut Vec<AuditFinding>,
) {
    if is_atomic_helper {
        return;
    }
    match expr {
        Expr::Call(call) => {
            if let Expr::Attribute(attr) = call.func.as_ref() {
                let method = attr.attr.as_str();
                let line = line_idx.line_of(call.range().start().to_usize());
                if method == "write_text" || method == "write_bytes" {
                    findings.push(AuditFinding {
                        rule: "AP-DUR-001".to_string(),
                        file: rel_path.to_string(),
                        line,
                        call: format!(".{method}(...)"),
                        detail: "Use atomic_write_text / atomic_write_bytes from tanukura_bento.storage.atomic".to_string(),
                        in_tests,
                    });
                } else if method == "replace" {
                    if let Expr::Name(n) = attr.value.as_ref() {
                        if n.id.as_str() == "os" {
                            findings.push(AuditFinding {
                                rule: "AP-DUR-001".to_string(),
                                file: rel_path.to_string(),
                                line,
                                call: "os.replace(...)".to_string(),
                                detail: "Use atomic_promote_file / atomic_write_* instead of raw os.replace".to_string(),
                                in_tests,
                            });
                        }
                    }
                }
            }
            audit_expr(&call.func, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            for a in &call.args {
                audit_expr(a, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
            for kw in &call.keywords {
                audit_expr(&kw.value, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
        }
        Expr::Await(a) => audit_expr(&a.value, rel_path, in_tests, is_atomic_helper, line_idx, findings),
        Expr::Tuple(t) => {
            for e in &t.elts {
                audit_expr(e, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
        }
        Expr::List(l) => {
            for e in &l.elts {
                audit_expr(e, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
        }
        Expr::Dict(d) => {
            for v in &d.values {
                audit_expr(v, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
        }
        Expr::IfExp(i) => {
            audit_expr(&i.test, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            audit_expr(&i.body, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            audit_expr(&i.orelse, rel_path, in_tests, is_atomic_helper, line_idx, findings);
        }
        Expr::BoolOp(b) => {
            for v in &b.values {
                audit_expr(v, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
        }
        Expr::BinOp(b) => {
            audit_expr(&b.left, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            audit_expr(&b.right, rel_path, in_tests, is_atomic_helper, line_idx, findings);
        }
        Expr::UnaryOp(u) => audit_expr(&u.operand, rel_path, in_tests, is_atomic_helper, line_idx, findings),
        Expr::Compare(c) => {
            audit_expr(&c.left, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            for comp in &c.comparators {
                audit_expr(comp, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            }
        }
        Expr::Attribute(a) => audit_expr(&a.value, rel_path, in_tests, is_atomic_helper, line_idx, findings),
        Expr::Subscript(s) => {
            audit_expr(&s.value, rel_path, in_tests, is_atomic_helper, line_idx, findings);
            audit_expr(&s.slice, rel_path, in_tests, is_atomic_helper, line_idx, findings);
        }
        _ => {}
    }
}

fn path_to_module_name(rel_posix: &str) -> String {
    let trimmed = rel_posix.strip_prefix("src/").unwrap_or(rel_posix);
    let no_ext = trimmed.strip_suffix(".py").unwrap_or(trimmed);
    let no_init = no_ext.strip_suffix("/__init__").unwrap_or(no_ext);
    no_init.replace('/', ".")
}

fn is_test_path(rel_posix: &str) -> bool {
    let lower = rel_posix.to_lowercase();
    lower.starts_with("tests/")
        || lower.contains("/tests/")
        || lower.starts_with("e2e_suite/")
        || lower.ends_with("_test.py")
        || Path::new(&lower)
            .file_name()
            .and_then(|s| s.to_str())
            .map(|n| n.starts_with("test_"))
            .unwrap_or(false)
}

fn parse_python_file(rel_posix: String, full_path: &Path, mtime_ns: u128, size_bytes: u64) -> FileIndex {
    let module = path_to_module_name(&rel_posix);
    let in_tests = is_test_path(&rel_posix);
    let is_atomic_helper = rel_posix.ends_with("storage/atomic.py");

    let src = match fs::read_to_string(full_path) {
        Ok(s) => s,
        Err(e) => {
            return FileIndex {
                rel_path: rel_posix,
                module,
                mtime_ns,
                size_bytes,
                lines: 0,
                doc: String::new(),
                exports: vec![],
                imports: vec![],
                symbols: vec![],
                audit_findings: vec![],
                parse_error: Some(format!("read_error: {e}")),
            };
        }
    };

    let line_idx = LineIndex::new(&src);
    let lines = line_idx.total_lines();

    match ast::Suite::parse(&src, &rel_posix) {
        Ok(stmts) => {
            let doc = first_doc_line(&stmts);
            let exports = extract_all_exports(&stmts);
            let mut symbols = Vec::new();
            collect_symbols_from_body(&stmts, &src, &line_idx, None, &mut symbols);
            let mut imports = Vec::new();
            let mut audit_findings = Vec::new();
            collect_imports_and_audit(
                &stmts,
                &rel_posix,
                in_tests,
                is_atomic_helper,
                &line_idx,
                &mut imports,
                &mut audit_findings,
            );
            FileIndex {
                rel_path: rel_posix,
                module,
                mtime_ns,
                size_bytes,
                lines,
                doc,
                exports,
                imports,
                symbols,
                audit_findings,
                parse_error: None,
            }
        }
        Err(err) => FileIndex {
            rel_path: rel_posix,
            module,
            mtime_ns,
            size_bytes,
            lines,
            doc: String::new(),
            exports: vec![],
            imports: vec![],
            symbols: vec![],
            audit_findings: vec![],
            parse_error: Some(err.to_string()),
        },
    }
}

fn load_cache(path: Option<&Path>) -> DiskCache {
    let Some(p) = path else {
        return DiskCache {
            version: CACHE_VERSION,
            files: BTreeMap::new(),
        };
    };
    if let Ok(raw) = fs::read_to_string(p) {
        if let Ok(parsed) = serde_json::from_str::<DiskCache>(&raw) {
            if parsed.version == CACHE_VERSION {
                return parsed;
            }
        }
    }
    DiskCache {
        version: CACHE_VERSION,
        files: BTreeMap::new(),
    }
}

fn save_cache(path: Option<&Path>, files: &[FileIndex]) {
    let Some(p) = path else { return };
    if let Some(parent) = p.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let mut map = BTreeMap::new();
    for f in files {
        map.insert(f.rel_path.clone(), f.clone());
    }
    let payload = DiskCache {
        version: CACHE_VERSION,
        files: map,
    };
    if let Ok(serialized) = serde_json::to_string(&payload) {
        let tmp = p.with_extension(format!("tmp.{}", std::process::id()));
        if fs::write(&tmp, serialized).is_ok() {
            let _ = fs::rename(&tmp, p);
        }
    }
}

fn should_skip_dir(name: &str) -> bool {
    SKIP_DIRS.iter().any(|&s| s.eq_ignore_ascii_case(name))
}

fn index_repo(repo: &Path, cache_path: Option<&Path>) -> Result<IndexBundle, String> {
    let t0 = Instant::now();
    let repo_root = fs::canonicalize(repo).map_err(|e| format!("Invalid repo path {}: {e}", repo.display()))?;
    let disk_cache = load_cache(cache_path);

    let mut discovered: Vec<(String, PathBuf, u128, u64)> = Vec::new();
    let walker = WalkBuilder::new(&repo_root)
        .hidden(false)
        .git_ignore(true)
        .git_global(false)
        .git_exclude(true)
        .filter_entry(|entry| {
            if entry.depth() == 0 {
                return true;
            }
            if entry.file_type().map(|ft| ft.is_dir()).unwrap_or(false) {
                if let Some(name) = entry.file_name().to_str() {
                    return !should_skip_dir(name);
                }
            }
            true
        })
        .build();

    for entry_res in walker {
        let Ok(entry) = entry_res else { continue };
        if !entry.file_type().map(|ft| ft.is_file()).unwrap_or(false) {
            continue;
        }
        let path = entry.path();
        if path.extension().and_then(|s| s.to_str()) != Some("py") {
            continue;
        }
        let Ok(rel) = path.strip_prefix(&repo_root) else {
            continue;
        };
        let rel_posix = rel.to_string_lossy().replace('\\', "/");
        let meta = match fs::metadata(path) {
            Ok(m) => m,
            Err(_) => continue,
        };
        let mtime_ns = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        discovered.push((rel_posix, path.to_path_buf(), mtime_ns, meta.len()));
    }

    let mut cached_files: Vec<FileIndex> = Vec::new();
    let mut dirty: Vec<(String, PathBuf, u128, u64)> = Vec::new();

    for item in discovered {
        if let Some(hit) = disk_cache.files.get(&item.0) {
            if hit.mtime_ns == item.2 && hit.size_bytes == item.3 {
                cached_files.push(hit.clone());
                continue;
            }
        }
        dirty.push(item);
    }

    let files_cached = cached_files.len();
    let files_parsed = dirty.len();

    let mut parsed_files: Vec<FileIndex> = dirty
        .into_par_iter()
        .map(|(rel, full, mtime, size)| parse_python_file(rel, &full, mtime, size))
        .collect();

    let mut files = cached_files;
    files.append(&mut parsed_files);
    files.sort_by(|a, b| a.rel_path.cmp(&b.rel_path));

    if files_parsed > 0 || cache_path.map(|p| !p.exists()).unwrap_or(false) {
        save_cache(cache_path, &files);
    }

    let known_modules: HashSet<String> = files.iter().map(|f| f.module.clone()).collect();
    let mut importers_by_module: HashMap<String, Vec<String>> = HashMap::new();
    for f in &files {
        let mut seen_targets: BTreeSet<String> = BTreeSet::new();
        for imp in &f.imports {
            let raw_mod = imp.module.trim_start_matches('.');
            if known_modules.contains(raw_mod) {
                seen_targets.insert(raw_mod.to_string());
            } else {
                for n in &imp.names {
                    let combined = if raw_mod.is_empty() {
                        n.clone()
                    } else {
                        format!("{raw_mod}.{n}")
                    };
                    if known_modules.contains(&combined) {
                        seen_targets.insert(combined);
                    }
                }
            }
        }
        for target in seen_targets {
            if target != f.module {
                importers_by_module
                    .entry(target)
                    .or_default()
                    .push(f.module.clone());
            }
        }
    }
    for v in importers_by_module.values_mut() {
        v.sort();
        v.dedup();
    }

    let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
    Ok(IndexBundle {
        repo_root,
        files,
        files_parsed,
        files_cached,
        elapsed_ms,
        importers_by_module,
    })
}

fn tokenize(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string())
        .collect()
}

fn cmd_overview(
    repo: &Path,
    cache: Option<&Path>,
    max_modules: usize,
    no_tests: bool,
) -> Result<serde_json::Value, String> {
    let bundle = index_repo(repo, cache)?;
    let active_files: Vec<&FileIndex> = bundle
        .files
        .iter()
        .filter(|f| !no_tests || !is_test_path(&f.rel_path))
        .collect();
    let symbols_total: usize = active_files.iter().map(|f| f.symbols.len()).sum();
    let parse_errors: usize = active_files.iter().filter(|f| f.parse_error.is_some()).count();

    let mut hubs: Vec<serde_json::Value> = active_files
        .iter()
        .filter_map(|f| {
            let count = bundle
                .importers_by_module
                .get(&f.module)
                .map(|v| v.len())
                .unwrap_or(0);
            if count > 0 {
                Some((count, *f))
            } else {
                None
            }
        })
        .collect::<Vec<_>>()
        .into_iter()
        .map(|(count, f)| {
            serde_json::json!({
                "module": f.module,
                "path": f.rel_path,
                "imported_by_count": count,
                "symbols": f.symbols.len(),
                "doc": f.doc,
            })
        })
        .collect();
    hubs.sort_by(|a, b| {
        b["imported_by_count"]
            .as_u64()
            .cmp(&a["imported_by_count"].as_u64())
            .then_with(|| a["module"].as_str().cmp(&b["module"].as_str()))
    });
    hubs.truncate(15);

    let modules: Vec<serde_json::Value> = active_files
        .iter()
        .take(max_modules)
        .map(|f| {
            let classes: Vec<&str> = f
                .symbols
                .iter()
                .filter(|s| s.kind == "class")
                .map(|s| s.name.as_str())
                .collect();
            let functions: Vec<&str> = f
                .symbols
                .iter()
                .filter(|s| s.kind == "function" || s.kind == "async_function")
                .map(|s| s.name.as_str())
                .collect();
            let imp_count = bundle
                .importers_by_module
                .get(&f.module)
                .map(|v| v.len())
                .unwrap_or(0);
            serde_json::json!({
                "module": f.module,
                "path": f.rel_path,
                "lines": f.lines,
                "doc": f.doc,
                "exports": f.exports,
                "classes": classes,
                "functions": functions,
                "imported_by_count": imp_count,
            })
        })
        .collect();

    Ok(serde_json::json!({
        "schema": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "repo": bundle.repo_root.to_string_lossy(),
        "elapsed_ms": (bundle.elapsed_ms * 100.0).round() / 100.0,
        "files_total": active_files.len(),
        "files_parsed": bundle.files_parsed,
        "files_cached": bundle.files_cached,
        "symbols_total": symbols_total,
        "parse_errors": parse_errors,
        "hub_modules": hubs,
        "modules": modules,
        "truncated": active_files.len() > max_modules,
    }))
}

fn cmd_query(
    repo: &Path,
    query: &str,
    limit: usize,
    no_tests: bool,
    cache: Option<&Path>,
) -> Result<serde_json::Value, String> {
    let bundle = index_repo(repo, cache)?;
    let q_trim = query.trim();
    let q_low = q_trim.to_lowercase();
    let q_tokens: HashSet<String> = tokenize(&q_low).into_iter().collect();
    let query_targets_tests = q_low.contains("test_") || q_tokens.contains("test") || q_tokens.contains("tests");

    let mut scored: Vec<(f64, serde_json::Value)> = Vec::new();

    for f in &bundle.files {
        let in_tests = is_test_path(&f.rel_path);
        if no_tests && in_tests {
            continue;
        }
        let imported_by = bundle
            .importers_by_module
            .get(&f.module)
            .cloned()
            .unwrap_or_default();

        // Module-level match
        let mod_low = f.module.to_lowercase();
        let mut mod_score: f64 = 0.0;
        if mod_low == q_low {
            mod_score += 20.0;
        } else if !q_low.is_empty() && mod_low.ends_with(&q_low) {
            mod_score += 12.0;
        } else if !q_low.is_empty() && (mod_low.contains(&q_low) || f.rel_path.to_lowercase().contains(&q_low)) {
            mod_score += 6.0;
        }
        if mod_score > 0.0 {
            if !in_tests {
                mod_score += 6.0;
            } else if !query_targets_tests {
                mod_score = (mod_score - 4.0).max(0.5);
            }
            scored.push((
                mod_score,
                serde_json::json!({
                    "score": (mod_score * 100.0).round() / 100.0,
                    "kind": "module",
                    "name": f.module,
                    "qualname": f.module,
                    "module": f.module,
                    "file": f.rel_path,
                    "line_start": 1,
                    "line_end": f.lines,
                    "signature": format!("module {}", f.module),
                    "decorators": [],
                    "doc": f.doc,
                    "exports": f.exports,
                    "imported_by_count": imported_by.len(),
                    "imported_by": imported_by.iter().take(8).collect::<Vec<_>>(),
                }),
            ));
        }

        // Symbol-level match
        for sym in &f.symbols {
            let full_dotted = format!("{}.{}", f.module, sym.qualname);
            let full_low = full_dotted.to_lowercase();
            let name_low = sym.name.to_lowercase();
            let qual_low = sym.qualname.to_lowercase();

            let mut score = 0.0;
            if full_low == q_low {
                score += 50.0;
            } else if qual_low == q_low || name_low == q_low {
                score += 30.0;
            } else if !q_low.is_empty() && full_low.ends_with(&q_low) {
                score += 24.0;
            } else if !q_low.is_empty() && name_low.contains(&q_low) {
                score += 12.0;
            } else if !q_low.is_empty() && full_low.contains(&q_low) {
                score += 8.0;
            }

            if !q_tokens.is_empty() {
                let sym_tokens: HashSet<String> = tokenize(&format!(
                    "{} {} {} {}",
                    f.module, sym.qualname, sym.signature, sym.doc
                ))
                .into_iter()
                .collect();
                let overlap = q_tokens.intersection(&sym_tokens).count();
                if overlap > 0 {
                    let name_tokens: HashSet<String> = tokenize(&sym.qualname).into_iter().collect();
                    let name_hits = q_tokens.intersection(&name_tokens).count();
                    score += (overlap as f64) * 2.0 + (name_hits as f64) * 3.5;
                    if overlap == q_tokens.len() {
                        score += 6.0;
                    }
                }
            }

            if score > 0.0 {
                // Production-first ranking unless caller explicitly searches for tests
                if !in_tests {
                    score += 8.0 + (imported_by.len().min(20) as f64) * 0.25;
                } else if !query_targets_tests {
                    score = (score - 5.0).max(0.5);
                }
                scored.push((
                    score,
                    serde_json::json!({
                        "score": (score * 100.0).round() / 100.0,
                        "kind": sym.kind,
                        "name": sym.name,
                        "qualname": sym.qualname,
                        "full_name": full_dotted,
                        "module": f.module,
                        "file": f.rel_path,
                        "line_start": sym.line_start,
                        "line_end": sym.line_end,
                        "signature": sym.signature,
                        "decorators": sym.decorators,
                        "doc": sym.doc,
                        "imported_by_count": imported_by.len(),
                        "imported_by": imported_by.iter().take(8).collect::<Vec<_>>(),
                    }),
                ));
            }
        }
    }

    scored.sort_by(|a, b| {
        b.0.partial_cmp(&a.0)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.1["file"].as_str().cmp(&b.1["file"].as_str()))
            .then_with(|| a.1["line_start"].as_u64().cmp(&b.1["line_start"].as_u64()))
    });
    let total_matches = scored.len();
    let matches: Vec<serde_json::Value> = scored.into_iter().take(limit).map(|(_, v)| v).collect();

    Ok(serde_json::json!({
        "schema": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "repo": bundle.repo_root.to_string_lossy(),
        "query": q_trim,
        "elapsed_ms": (bundle.elapsed_ms * 100.0).round() / 100.0,
        "files_total": bundle.files.len(),
        "files_parsed": bundle.files_parsed,
        "files_cached": bundle.files_cached,
        "total_matches": total_matches,
        "matches": matches,
    }))
}

fn has_word_match(line: &str, needle: &str) -> bool {
    if needle.is_empty() {
        return false;
    }
    let bytes = line.as_bytes();
    let nlen = needle.len();
    let mut start = 0;
    while let Some(pos) = line[start..].find(needle) {
        let abs = start + pos;
        let left_ok = abs == 0
            || !(bytes[abs - 1].is_ascii_alphanumeric() || bytes[abs - 1] == b'_');
        let right_idx = abs + nlen;
        let right_ok = right_idx >= bytes.len()
            || !(bytes[right_idx].is_ascii_alphanumeric() || bytes[right_idx] == b'_');
        if left_ok && right_ok {
            return true;
        }
        start = abs + 1;
    }
    false
}

fn cmd_callers(
    repo: &Path,
    target: &str,
    limit: usize,
    no_tests: bool,
    cache: Option<&Path>,
) -> Result<serde_json::Value, String> {
    let bundle = index_repo(repo, cache)?;
    let needle = target.trim();
    let short_name = needle.rsplit('.').next().unwrap_or(needle);

    let mut import_hits: Vec<serde_json::Value> = Vec::new();
    for f in &bundle.files {
        if no_tests && is_test_path(&f.rel_path) {
            continue;
        }
        for imp in &f.imports {
            let matched = imp.module == needle
                || imp.module.ends_with(&format!(".{needle}"))
                || imp.names.iter().any(|n| n == short_name || n == needle);
            if matched {
                import_hits.push(serde_json::json!({
                    "file": f.rel_path,
                    "module": f.module,
                    "line": imp.line,
                    "import_module": imp.module,
                    "import_names": imp.names,
                }));
            }
        }
    }

    let ref_hits: Vec<serde_json::Value> = bundle
        .files
        .par_iter()
        .filter(|f| !no_tests || !is_test_path(&f.rel_path))
        .flat_map_iter(|f| {
            let full = bundle.repo_root.join(&f.rel_path);
            let mut local = Vec::new();
            if let Ok(content) = fs::read_to_string(&full) {
                for (idx, line) in content.lines().enumerate() {
                    let trimmed = line.trim();
                    if trimmed.starts_with('#') {
                        continue;
                    }
                    if has_word_match(line, short_name) {
                        local.push(serde_json::json!({
                            "file": f.rel_path,
                            "module": f.module,
                            "line": idx + 1,
                            "snippet": trimmed.chars().take(140).collect::<String>(),
                        }));
                    }
                }
            }
            local
        })
        .collect();

    let total_imports = import_hits.len();
    let total_refs = ref_hits.len();
    import_hits.truncate(limit);
    let mut ref_hits_trimmed = ref_hits;
    ref_hits_trimmed.sort_by(|a, b| {
        a["file"]
            .as_str()
            .cmp(&b["file"].as_str())
            .then_with(|| a["line"].as_u64().cmp(&b["line"].as_u64()))
    });
    ref_hits_trimmed.truncate(limit);

    Ok(serde_json::json!({
        "schema": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "repo": bundle.repo_root.to_string_lossy(),
        "target": needle,
        "elapsed_ms": (bundle.elapsed_ms * 100.0).round() / 100.0,
        "import_hits_total": total_imports,
        "reference_hits_total": total_refs,
        "import_hits": import_hits,
        "reference_hits": ref_hits_trimmed,
    }))
}

fn cmd_audit(
    repo: &Path,
    include_tests: bool,
    cache: Option<&Path>,
) -> Result<serde_json::Value, String> {
    let bundle = index_repo(repo, cache)?;
    let mut findings: Vec<AuditFinding> = Vec::new();
    let mut parse_errors: Vec<serde_json::Value> = Vec::new();

    for f in &bundle.files {
        if let Some(err) = &f.parse_error {
            parse_errors.push(serde_json::json!({
                "file": f.rel_path,
                "error": err,
            }));
        }
        for hit in &f.audit_findings {
            if include_tests || !hit.in_tests {
                findings.push(hit.clone());
            }
        }
    }

    Ok(serde_json::json!({
        "schema": SCHEMA_VERSION,
        "engine": ENGINE_NAME,
        "repo": bundle.repo_root.to_string_lossy(),
        "elapsed_ms": (bundle.elapsed_ms * 100.0).round() / 100.0,
        "files_scanned": bundle.files.len(),
        "ok": findings.is_empty() && parse_errors.is_empty(),
        "findings_count": findings.len(),
        "parse_errors_count": parse_errors.len(),
        "findings": findings,
        "parse_errors": parse_errors,
    }))
}

fn main() {
    let cli = Cli::parse();
    let res = match cli.command {
        Commands::Overview {
            repo,
            cache,
            max_modules,
            no_tests,
            json: _,
        } => cmd_overview(&repo, cache.as_deref(), max_modules, no_tests),
        Commands::Query {
            repo,
            query,
            limit,
            no_tests,
            cache,
            json: _,
        } => cmd_query(&repo, &query, limit, no_tests, cache.as_deref()),
        Commands::Callers {
            repo,
            target,
            limit,
            no_tests,
            cache,
            json: _,
        } => cmd_callers(&repo, &target, limit, no_tests, cache.as_deref()),
        Commands::Audit {
            repo,
            include_tests,
            cache,
            json: _,
        } => cmd_audit(&repo, include_tests, cache.as_deref()),
    };

    match res {
        Ok(val) => {
            println!("{}", serde_json::to_string_pretty(&val).unwrap_or_else(|_| "{}".to_string()));
        }
        Err(err) => {
            eprintln!("tanukura-map error: {err}");
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_temp_repo(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "tanukura_map_test_{}_{}",
            name,
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(dir.join("src/demo")).unwrap();
        fs::write(
            dir.join("src/demo/__init__.py"),
            "\"\"\"Demo package.\"\"\"\nfrom demo.core import resolve_model\n__all__ = [\"resolve_model\"]\n",
        )
        .unwrap();
        fs::write(
            dir.join("src/demo/core.py"),
            "\"\"\"Core model resolver.\"\"\"\nimport os\nfrom pathlib import Path\n\nclass VaultClient:\n    \"\"\"Handles vault lookups.\"\"\"\n    async def fetch(self, model_id: str, retries: int = 3) -> Path:\n        return Path(model_id)\n\ndef resolve_model(name: str, vault: Path) -> bool:\n    \"\"\"Check vault for model.\"\"\"\n    vault.write_text(name)\n    os.replace('a', 'b')\n    return True\n",
        )
        .unwrap();
        dir
    }

    #[test]
    fn overview_query_callers_audit_and_incremental_cache() {
        let repo = make_temp_repo("full");
        let cache = repo.join(".cache_test.json");

        // 1. Cold overview parses both files
        let ov1 = cmd_overview(&repo, Some(&cache), 50, false).unwrap();
        assert_eq!(ov1["files_total"], 2);
        assert_eq!(ov1["files_parsed"], 2);
        assert_eq!(ov1["files_cached"], 0);
        assert_eq!(ov1["hub_modules"][0]["module"], "demo.core");

        // 2. Warm overview hits incremental cache (0 parsed!)
        let ov2 = cmd_overview(&repo, Some(&cache), 50, false).unwrap();
        assert_eq!(ov2["files_parsed"], 0);
        assert_eq!(ov2["files_cached"], 2);

        // 3. Query finds exact typed signature & line span
        let q = cmd_query(&repo, "demo.core.resolve_model", 5, true, Some(&cache)).unwrap();
        let top = &q["matches"][0];
        assert_eq!(top["qualname"], "resolve_model");
        assert_eq!(top["signature"], "def resolve_model(name: str, vault: Path) -> bool");
        assert_eq!(top["imported_by_count"], 1);

        // 4. Callers detects importer and reference
        let c = cmd_callers(&repo, "resolve_model", 10, true, Some(&cache)).unwrap();
        assert!(c["import_hits_total"].as_u64().unwrap() >= 1);
        assert!(c["reference_hits_total"].as_u64().unwrap() >= 2);

        // 5. Audit catches both write_text and os.replace
        let a = cmd_audit(&repo, false, Some(&cache)).unwrap();
        assert_eq!(a["ok"], false);
        assert_eq!(a["findings_count"], 2);

        let _ = fs::remove_dir_all(&repo);
    }
}
