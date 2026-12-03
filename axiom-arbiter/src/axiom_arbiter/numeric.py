"""Deterministic, seeded numerical sandbox (Playbook 08 §5 Track B).

Claims are expressed as a declarative spec and evaluated by a whitelisted AST interpreter: no `eval`, no `exec`,
no imports, no attribute access, bounded size. Exact rational linear algebra (`rank`, `det`) supports small-n
tensor/matrix identities. Nothing from the paper under test is ever executed.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import operator
import random
from fractions import Fraction
from typing import Any

MAX_EXPR_CHARS = 2000
MAX_NODES = 600
MAX_TRIALS = 100_000
MAX_DIM = 12
MAX_INT_POW = 64

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_CMP = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Eq: operator.eq,
        ast.NotEq: operator.ne}


class SandboxError(ValueError):
    """Spec or expression rejected by the sandbox."""


def _frac_matrix(m: Any) -> list[list[Fraction]]:
    if not isinstance(m, (list, tuple)) or not m or not all(isinstance(r, (list, tuple)) and r for r in m):
        raise SandboxError("matrix must be a non-empty list of non-empty rows")
    width = len(m[0])
    if len(m) > MAX_DIM or width > MAX_DIM or any(len(r) != width for r in m):
        raise SandboxError(f"matrix must be rectangular with dimensions <= {MAX_DIM}")
    return [[Fraction(x).limit_denominator(10**12) if isinstance(x, float) else Fraction(x) for x in r] for r in m]


def rank(m: Any) -> int:
    a = _frac_matrix(m)
    rows, cols, r = len(a), len(a[0]), 0
    for c in range(cols):
        piv = next((i for i in range(r, rows) if a[i][c] != 0), None)
        if piv is None:
            continue
        a[r], a[piv] = a[piv], a[r]
        for i in range(r + 1, rows):
            f = a[i][c] / a[r][c]
            a[i] = [x - f * y for x, y in zip(a[i], a[r], strict=True)]
        r += 1
        if r == rows:
            break
    return r


def det(m: Any) -> Fraction:
    a = _frac_matrix(m)
    n = len(a)
    if any(len(r) != n for r in a):
        raise SandboxError("det requires a square matrix")
    sign, result = 1, Fraction(1)
    for c in range(n):
        piv = next((i for i in range(c, n) if a[i][c] != 0), None)
        if piv is None:
            return Fraction(0)
        if piv != c:
            a[c], a[piv] = a[piv], a[c]
            sign = -sign
        result *= a[c][c]
        for i in range(c + 1, n):
            f = a[i][c] / a[c][c]
            a[i] = [x - f * y for x, y in zip(a[i], a[c], strict=True)]
    return sign * result


def matmul(a: Any, b: Any) -> list[list[Fraction]]:
    x, y = _frac_matrix(a), _frac_matrix(b)
    if len(x[0]) != len(y):
        raise SandboxError("matmul dimension mismatch")
    return [[sum((x[i][k] * y[k][j] for k in range(len(y))), Fraction(0)) for j in range(len(y[0]))] for i in range(len(x))]


def transpose(a: Any) -> list[list[Fraction]]:
    x = _frac_matrix(a)
    return [list(col) for col in zip(*x, strict=True)]


_FUNCS: dict[str, Any] = {
    "abs": abs, "min": min, "max": max, "sum": sum, "len": len, "sqrt": math.sqrt, "exp": math.exp,
    "log": math.log, "sin": math.sin, "cos": math.cos, "floor": math.floor, "ceil": math.ceil,
    "rank": rank, "det": det, "matmul": matmul, "transpose": transpose, "Fraction": Fraction,
}
_CONSTS = {"pi": math.pi, "e": math.e}


def _validate(tree: ast.AST) -> None:
    n = 0
    for node in ast.walk(tree):
        n += 1
        if n > MAX_NODES:
            raise SandboxError("expression too large")
        if isinstance(node, (ast.Attribute, ast.Subscript, ast.Lambda, ast.ListComp, ast.GeneratorExp, ast.DictComp,
                             ast.SetComp, ast.Starred, ast.NamedExpr, ast.Await, ast.Yield, ast.JoinedStr)):
            raise SandboxError(f"construct not allowed: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise SandboxError("names may not start with underscore")
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS or node.keywords):
            raise SandboxError("only whitelisted functions may be called (positional args only)")


def _ev(node: ast.AST, env: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _ev(node.body, env)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, bool)):
            return node.value
        raise SandboxError("only numeric/boolean constants allowed")
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise SandboxError(f"undefined name {node.id!r}")
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_ev(e, env) for e in node.elts]
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, env)
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.Not):
            return not v
        raise SandboxError("unary operator not allowed")
    if isinstance(node, ast.BinOp):
        op = _BIN.get(type(node.op))
        if op is None:
            raise SandboxError("operator not allowed")
        a, b = _ev(node.left, env), _ev(node.right, env)
        if isinstance(node.op, ast.Pow):
            if not isinstance(b, (int, Fraction)) or abs(b) > MAX_INT_POW:
                if not isinstance(b, float) or abs(b) > MAX_INT_POW:
                    raise SandboxError(f"exponent must be a number with |exp| <= {MAX_INT_POW}")
        return op(a, b)
    if isinstance(node, ast.BoolOp):
        vals = [_ev(v, env) for v in node.values]
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.Compare):
        left = _ev(node.left, env)
        for op_node, comp in zip(node.ops, node.comparators, strict=True):
            fn = _CMP.get(type(op_node))
            if fn is None:
                raise SandboxError("comparison not allowed")
            right = _ev(comp, env)
            if not fn(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _ev(node.body, env) if _ev(node.test, env) else _ev(node.orelse, env)
    if isinstance(node, ast.Call):
        return _FUNCS[node.func.id](*[_ev(a, env) for a in node.args])  # type: ignore[attr-defined]
    raise SandboxError(f"unsupported syntax: {type(node).__name__}")


def compile_expression(expr: str) -> ast.Expression:
    if not isinstance(expr, str) or not expr.strip() or len(expr) > MAX_EXPR_CHARS:
        raise SandboxError(f"expression must be 1..{MAX_EXPR_CHARS} characters")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise SandboxError(f"syntax error: {exc.msg}") from exc
    _validate(tree)
    return tree


def _sample(rng: random.Random, spec: dict[str, Any]) -> Any:
    dist = spec.get("dist", "uniform")
    if dist == "uniform":
        return rng.uniform(float(spec["lo"]), float(spec["hi"]))
    if dist == "int":
        return rng.randint(int(spec["lo"]), int(spec["hi"]))
    if dist == "choice":
        return rng.choice(list(spec["values"]))
    if dist == "matrix":
        rows, cols = int(spec["rows"]), int(spec["cols"])
        if not (1 <= rows <= MAX_DIM and 1 <= cols <= MAX_DIM):
            raise SandboxError(f"matrix dims must be within 1..{MAX_DIM}")
        lo, hi = spec.get("lo", -3), spec.get("hi", 3)
        return [[rng.randint(int(lo), int(hi)) if spec.get("integer", True) else rng.uniform(float(lo), float(hi))
                 for _ in range(cols)] for _ in range(rows)]
    raise SandboxError(f"unknown distribution {dist!r}")


def run_numeric_check(spec: dict[str, Any]) -> dict[str, Any]:
    """Run `trials` seeded samples of `spec['assert']`; report pass rate, first counterexample and convergence."""
    if not isinstance(spec, dict) or "assert" not in spec:
        raise SandboxError("spec must be a mapping with an 'assert' expression")
    trials = int(spec.get("trials", 200))
    if not 1 <= trials <= MAX_TRIALS:
        raise SandboxError(f"trials must be within 1..{MAX_TRIALS}")
    seed = int(spec.get("seed", 0))
    tol = float(spec.get("tolerance", 1e-9))
    tree = compile_expression(str(spec["assert"]))
    pre = compile_expression(str(spec["assume"])) if spec.get("assume") else None
    var_specs = spec.get("vars") or {}
    rng = random.Random(seed)  # noqa: S311 - reproducible science sampling, not security
    passes = evaluated = 0
    first_bad: dict[str, Any] | None = None
    curve: list[float] = []
    stride = max(1, trials // 50)
    for i in range(trials):
        env = {name: _sample(rng, vs) for name, vs in var_specs.items()}
        env["tol"] = tol
        if pre is not None and not _ev(pre, env):
            continue
        evaluated += 1
        try:
            ok = bool(_ev(tree, env))
        except SandboxError:
            raise  # an invalid / over-limit spec is an error, never a "false claim"
        except (ArithmeticError, TypeError, ValueError) as exc:
            ok = False
            env["_error"] = f"{type(exc).__name__}: {exc}"
        passes += ok
        if not ok and first_bad is None:
            first_bad = {"trial": i, "inputs": json.loads(json.dumps({k: v for k, v in env.items() if k != "tol"}, default=str))}
        if (i + 1) % stride == 0 or i == trials - 1:
            curve.append(round(passes / evaluated, 6) if evaluated else 1.0)
    spec_sha = hashlib.sha256(json.dumps(spec, sort_keys=True, default=str).encode()).hexdigest()
    return {
        "ok": evaluated > 0 and passes == evaluated, "seed": seed, "trials": trials, "evaluated": evaluated,
        "passes": passes, "failures": evaluated - passes, "first_counterexample": first_bad,
        "convergence": curve, "spec_sha256": spec_sha, "vacuous": evaluated == 0,
    }
