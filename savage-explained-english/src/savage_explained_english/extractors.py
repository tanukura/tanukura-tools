"""Pure-Python extractors for auditing user-facing copy across HTML, Markdown, JS/TS, Python, and plain text."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

ZoneType = Literal["ste", "human"]
KindType = Literal["instruction", "label", "explanation", "error", "heading", "hero"]

_SKIP_HTML_TAGS = frozenset({"script", "style", "svg", "noscript", "code", "pre", "template"})
_STE_HTML_TAGS = frozenset(
    {
        "button",
        "a",
        "label",
        "th",
        "td",
        "li",
        "option",
        "nav",
        "dt",
        "dd",
        "figcaption",
        "summary",
        "legend",
    }
)
_HUMAN_CLASS_HINTS = (
    "hero",
    "sub",
    "subtitle",
    "tagline",
    "intro",
    "welcome",
    "summary-card",
    "callout",
    "blurb",
    "story",
    "banner",
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
_TEMPLATE_EXPR_RE = re.compile(r"\$\{[^}]*\}")
_EXPR_SENTINEL = "__SEE_EXPR__"


@dataclass(frozen=True)
class CopySegment:
    text: str
    zone: ZoneType
    kind: KindType
    file: str
    line: int
    source_hint: str = ""


def _clean_text(raw: str) -> str:
    cleaned = _WS_RE.sub(" ", raw).strip()
    return cleaned


def _looks_like_human_prose(text: str) -> bool:
    """Heuristic for plain-text/markdown paragraphs that serve as human context vs. STE procedure."""
    low = text.lower()
    if any(
        marker in low
        for marker in (
            "think of it as",
            "like a ",
            "why it helps",
            "you focus on",
            "we're waiting",
            "we’re waiting",
            "while we finish",
            "while we build",
            "it takes a few seconds",
            "in everyday",
            "imagine ",
        )
    ):
        return True
    return False


class _HtmlCopyParser(HTMLParser):
    def __init__(self, source: str, line_offset: int = 0) -> None:
        super().__init__(convert_charrefs=True)
        self.source = source
        self.line_offset = line_offset
        self.segments: list[CopySegment] = []
        self._skip_depth = 0
        self._tag_stack: list[tuple[str, str]] = []
        self._buf: list[str] = []
        self._buf_line = 1

    def _current_line(self) -> int:
        line, _ = self.getpos()
        return line + self.line_offset

    def _flush(self) -> None:
        if not self._buf:
            return
        raw = "".join(self._buf)
        self._buf.clear()
        text = _clean_text(raw)
        if not text or len(text) < 2:
            return
        # Skip pure dynamic template placeholders (e.g., `${esc(err.message)}`)
        without_sentinels = _clean_text(text.replace(_EXPR_SENTINEL, ""))
        if not without_sentinels or not re.search(r"[A-Za-z]", without_sentinels):
            return
        text = _clean_text(text.replace(_EXPR_SENTINEL, "value"))
        zone, kind, hint = self._classify_context(text)
        self.segments.append(
            CopySegment(
                text=text,
                zone=zone,
                kind=kind,
                file=self.source,
                line=self._buf_line,
                source_hint=hint,
            )
        )

    def _classify_context(self, text: str) -> tuple[ZoneType, KindType, str]:
        if not self._tag_stack:
            return ("human" if _looks_like_human_prose(text) else "ste"), "explanation", "html"
        tag, classes = self._tag_stack[-1]
        all_classes = " ".join(cls for _, cls in self._tag_stack).lower()
        all_tags = {t for t, _ in self._tag_stack}

        if tag in ("h1", "h2", "h3", "h4"):
            if tag == "h1" or any(h in all_classes for h in _HUMAN_CLASS_HINTS):
                return "human", "hero", f"<{tag}>"
            return "ste", "heading", f"<{tag}>"

        if "error" in all_classes or "err" in all_classes or "alert" in all_classes:
            return "ste", "error", f"<{tag}.{classes}>"

        if tag in _STE_HTML_TAGS or (all_tags & {"button", "nav", "label", "table", "form"}):
            if tag == "p" and any(h in all_classes for h in _HUMAN_CLASS_HINTS):
                return "human", "explanation", f"<{tag}>"
            if tag == "p":
                return "ste", "instruction", f"<{tag}>"
            return "ste", "label", f"<{tag}>"

        if tag == "p":
            if any(h in all_classes for h in _HUMAN_CLASS_HINTS) or _looks_like_human_prose(text):
                return "human", "explanation", f"<{tag}>"
            return "ste", "explanation", f"<{tag}>"

        if any(h in all_classes for h in _HUMAN_CLASS_HINTS) or _looks_like_human_prose(text):
            return "human", "explanation", f"<{tag}>"
        return "ste", "label", f"<{tag}>"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_HTML_TAGS:
            self._flush()
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if t not in ("strong", "em", "b", "i", "span", "small", "mark", "u", "code"):
            self._flush()

        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")
        self._tag_stack.append((t, cls))

        line = self._current_line()
        if t == "meta" and attr_map.get("name", "").lower() == "description":
            content = _clean_text(attr_map.get("content", ""))
            if content and re.search(r"[A-Za-z]", content):
                self.segments.append(
                    CopySegment(
                        text=content,
                        zone="human",
                        kind="hero",
                        file=self.source,
                        line=line,
                        source_hint="<meta description>",
                    )
                )
        for attr_name in ("placeholder", "title", "aria-label"):
            val = _clean_text(attr_map.get(attr_name, ""))
            if val and re.search(r"[A-Za-z]", val):
                self.segments.append(
                    CopySegment(
                        text=val,
                        zone="ste",
                        kind="label",
                        file=self.source,
                        line=line,
                        source_hint=f"<{t} {attr_name}>",
                    )
                )

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_HTML_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        if t not in ("strong", "em", "b", "i", "span", "small", "mark", "u", "code"):
            self._flush()
        for i in range(len(self._tag_stack) - 1, -1, -1):
            if self._tag_stack[i][0] == t:
                del self._tag_stack[i]
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if not self._buf and data.strip():
            self._buf_line = self._current_line()
        self._buf.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def extract_html(text: str, source: str = "<html", line_offset: int = 0) -> list[CopySegment]:
    """Extract visible copy segments and UI attributes from HTML markup."""
    parser = _HtmlCopyParser(source=source, line_offset=line_offset)
    parser.feed(text)
    parser.close()
    return parser.segments


def extract_markdown(text: str, source: str = "<markdown>") -> list[CopySegment]:
    """Extract prose, headings, and steps from Markdown while skipping code blocks and frontmatter."""
    segments: list[CopySegment] = []
    lines = text.splitlines()
    in_fence = False
    in_frontmatter = False
    para_buf: list[str] = []
    para_start = 1

    def flush_para() -> None:
        if not para_buf:
            return
        raw = " ".join(para_buf)
        para_buf.clear()
        cleaned = _strip_md_inline(raw)
        if not cleaned or not re.search(r"[A-Za-z]", cleaned):
            return
        zone: ZoneType = "human" if _looks_like_human_prose(cleaned) else "ste"
        segments.append(
            CopySegment(
                text=cleaned,
                zone=zone,
                kind="explanation",
                file=source,
                line=para_start,
                source_hint="md:paragraph",
            )
        )

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if idx == 1 and stripped == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if stripped == "---":
                in_frontmatter = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush_para()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not stripped or re.fullmatch(r"[-*_]{3,}", stripped):
            flush_para()
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            flush_para()
            # Table row (skip separator rows like | :--- |)
            if re.fullmatch(r"[|\s:\-]+", stripped):
                continue
            cells = [_strip_md_inline(c) for c in stripped.strip("|").split("|")]
            for cell in cells:
                if cell and re.search(r"[A-Za-z]", cell):
                    segments.append(
                        CopySegment(
                            text=cell,
                            zone="ste",
                            kind="label",
                            file=source,
                            line=idx,
                            source_hint="md:table",
                        )
                    )
            continue

        heading_m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading_m:
            flush_para()
            level = len(heading_m.group(1))
            content = _strip_md_inline(heading_m.group(2))
            if content and re.search(r"[A-Za-z]", content):
                segments.append(
                    CopySegment(
                        text=content,
                        zone="human" if level == 1 else "ste",
                        kind="hero" if level == 1 else "heading",
                        file=source,
                        line=idx,
                        source_hint=f"md:h{level}",
                    )
                )
            continue

        list_m = re.match(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*)$", stripped)
        if list_m:
            flush_para()
            content = _strip_md_inline(list_m.group(1))
            if content and re.search(r"[A-Za-z]", content):
                segments.append(
                    CopySegment(
                        text=content,
                        zone="ste",
                        kind="instruction",
                        file=source,
                        line=idx,
                        source_hint="md:list",
                    )
                )
            continue

        quote_m = re.match(r"^>\s*(?:\[![A-Z]+\]\s*)?(.*)$", stripped)
        if quote_m:
            flush_para()
            content = _strip_md_inline(quote_m.group(1))
            if content and re.search(r"[A-Za-z]", content):
                segments.append(
                    CopySegment(
                        text=content,
                        zone="human",
                        kind="explanation",
                        file=source,
                        line=idx,
                        source_hint="md:blockquote",
                    )
                )
            continue

        if not para_buf:
            para_start = idx
        para_buf.append(stripped)

    flush_para()
    return segments


def _strip_md_inline(text: str) -> str:
    # Remove inline code spans so technical tokens inside backticks aren't flagged as prose
    s = re.sub(r"`[^`]+`", "", text)
    # Replace markdown links [label](url) -> label
    s = re.sub(r"!?\[([^\]]+)\]\([^)]+\)", r"\1", s)
    # Remove emphasis markers
    s = re.sub(r"[*_~]+", "", s)
    s = _URL_RE.sub("", s)
    return _clean_text(s)


def extract_js_ts(text: str, source: str = "<js>") -> list[CopySegment]:
    """Extract user-facing HTML template literals, JSX text, and error/toast strings from JS/TS/TSX."""
    segments: list[CopySegment] = []

    # 1. Extract HTML-bearing template literals (e.g., `innerHTML = \`...\``)
    for match in re.finditer(r"`((?:\\.|[^`\\])*)`", text, flags=re.DOTALL):
        body = match.group(1)
        if "<" in body and ">" in body and re.search(r"<[a-zA-Z][^>]*>", body):
            start_line = text.count("\n", 0, match.start())
            cleaned_html = _TEMPLATE_EXPR_RE.sub(_EXPR_SENTINEL, body)
            segments.extend(extract_html(cleaned_html, source=source, line_offset=start_line))

    # 2. Extract JSX attribute copy (placeholder, title, aria-label)
    for match in re.finditer(
        r"""\b(placeholder|title|aria-label)\s*=\s*(?:"([^"\n]{2,200})"|'([^'\n]{2,200})')""",
        text,
    ):
        attr_name = match.group(1)
        val = _clean_text(match.group(2) or match.group(3) or "")
        if val and re.search(r"[A-Za-z]", val):
            line = text.count("\n", 0, match.start()) + 1
            segments.append(
                CopySegment(
                    text=val,
                    zone="ste",
                    kind="label",
                    file=source,
                    line=line,
                    source_hint=f"jsx:{attr_name}",
                )
            )

    # 3. Extract explicit UI error/status string assignments (e.g., errEl.textContent = '...')
    for match in re.finditer(
        r"""(?:err\w*\.textContent\s*=|showToast\([^,]+,\s*|throw new Error\()\s*(?:"([^"\n]{4,220})"|'([^'\n]{4,220})')""",
        text,
    ):
        val = _clean_text(match.group(1) or match.group(2) or "")
        if val and re.search(r"[A-Za-z]", val):
            line = text.count("\n", 0, match.start()) + 1
            segments.append(
                CopySegment(
                    text=val,
                    zone="ste",
                    kind="error",
                    file=source,
                    line=line,
                    source_hint="js:message",
                )
            )

    return _dedupe_segments(segments)


def extract_python_ui_messages(text: str, source: str = "<py>") -> list[CopySegment]:
    """AST-based extractor for user-facing error messages (`HTTPException(detail=...)`, CLI `help=...`)."""
    segments: list[CopySegment] = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return segments

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg in ("detail", "help", "description") and isinstance(kw.value, ast.Constant):
                    if isinstance(kw.value.value, str):
                        val = _clean_text(kw.value.value)
                        if val and re.search(r"[A-Za-z]", val):
                            kind: KindType = "error" if kw.arg == "detail" else "explanation"
                            segments.append(
                                CopySegment(
                                    text=val,
                                    zone="ste",
                                    kind=kind,
                                    file=source,
                                    line=getattr(kw.value, "lineno", 1),
                                    source_hint=f"py:{kw.arg}",
                                )
                            )
    return _dedupe_segments(segments)


def extract_plain_text(
    text: str,
    source: str = "<text>",
    default_zone: ZoneType = "ste",
) -> list[CopySegment]:
    """Extract paragraph/line segments from raw text."""
    segments: list[CopySegment] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        cleaned = _clean_text(line)
        if not cleaned or not re.search(r"[A-Za-z]", cleaned):
            continue
        zone: ZoneType = "human" if _looks_like_human_prose(cleaned) else default_zone
        segments.append(
            CopySegment(
                text=cleaned,
                zone=zone,
                kind="explanation",
                file=source,
                line=idx,
                source_hint="text",
            )
        )
    return segments


def extract_segments_for_file(path: Path) -> list[CopySegment]:
    """Dispatch extraction by file extension."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    src = str(path)
    ext = path.suffix.lower()
    if ext in (".html", ".htm"):
        return extract_html(raw, source=src)
    if ext in (".md", ".markdown"):
        return extract_markdown(raw, source=src)
    if ext in (".js", ".mjs", ".jsx", ".ts", ".tsx"):
        return extract_js_ts(raw, source=src)
    if ext == ".py":
        return extract_python_ui_messages(raw, source=src)
    return extract_plain_text(raw, source=src)


def _dedupe_segments(segments: list[CopySegment]) -> list[CopySegment]:
    seen: set[tuple[str, int, str]] = set()
    out: list[CopySegment] = []
    for seg in segments:
        key = (seg.file, seg.line, seg.text)
        if key not in seen:
            seen.add(key)
            out.append(seg)
    return out
