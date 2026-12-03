"""4-panel Proof & Verification Audit Card PNG (Playbook 08 §5 step 5): DAG, axiom footprint, convergence, telemetry."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from axiom_arbiter.lean import ALLOWED_AXIOMS, extract_theorems

if TYPE_CHECKING:
    from PIL import ImageDraw

W, H = 1200, 800
BG, PANEL, INK, DIM = (10, 9, 8), (22, 20, 18), (245, 236, 220), (150, 140, 125)
GOOD, BAD, ACCENT = (79, 170, 120), (224, 62, 38), (212, 160, 60)


def theorem_dependency_edges(solution_text: str) -> list[tuple[str, str]]:
    """Edges (dependency -> user) where a theorem's body mentions another theorem by name."""
    thms = extract_theorems(solution_text)
    edges = []
    for user, info in thms.items():
        for dep in thms:
            if dep != user and re.search(rf"(?<![\w.]){re.escape(dep)}(?![\w'])", info["body"]):
                edges.append((dep, user))
    return edges


def _layers(names: list[str], edges: list[tuple[str, str]]) -> list[list[str]]:
    depth = {n: 0 for n in names}
    for _ in range(len(names)):
        changed = False
        for dep, user in edges:
            if depth[user] < depth[dep] + 1:
                depth[user] = depth[dep] + 1
                changed = True
        if not changed:
            break
    out: dict[int, list[str]] = {}
    for n, d in depth.items():
        out.setdefault(d, []).append(n)
    return [sorted(out[k]) for k in sorted(out)]


def _panel(d: ImageDraw.ImageDraw, box: tuple[int, int, int, int], title: str) -> None:
    d.rectangle(box, fill=PANEL, outline=DIM)
    d.text((box[0] + 12, box[1] + 8), title, fill=ACCENT)


def render_audit_card(report: dict[str, Any], *, solution_text: str = "", save_path: str | Path | None = None) -> dict[str, Any]:
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:  # Pillow is only needed to rasterise the card
        raise RuntimeError("Pillow is required to render the audit card (pip install pillow)") from exc
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    hw, hh = W // 2, H // 2
    boxes = [(8, 8, hw - 4, hh - 4), (hw + 4, 8, W - 8, hh - 4), (8, hh + 4, hw - 4, H - 8), (hw + 4, hh + 4, W - 8, H - 8)]
    verdict = str(report.get("verdict", "UNKNOWN"))
    d.text((W // 2 - 140, 0), f"AXIOM ARBITER  |  {verdict}", fill=GOOD if verdict.startswith("VERIFIED") else BAD)

    # 1. theorem dependency DAG
    _panel(d, boxes[0], "Theorem Dependency DAG")
    thms = report.get("theorems") or sorted(extract_theorems(solution_text))
    edges = theorem_dependency_edges(solution_text) if solution_text else []
    names = list(dict.fromkeys([*thms, *[n for e in edges for n in e]]))
    pos: dict[str, tuple[int, int]] = {}
    if names:
        layers = _layers(names, edges)
        x0, y0, x1, y1 = boxes[0]
        for li, layer in enumerate(layers):
            for ni, n in enumerate(layer):
                pos[n] = (x0 + 70 + int((x1 - x0 - 140) * (li / max(1, len(layers) - 1 or 1))),
                          y0 + 50 + int((y1 - y0 - 90) * ((ni + 0.5) / len(layer))))
        for dep, user in edges:
            d.line([pos[dep], pos[user]], fill=DIM, width=2)
        for n, (x, y) in pos.items():
            d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=ACCENT)
            d.text((x + 9, y - 6), n[:22], fill=INK)

    # 2. axiom footprint
    _panel(d, boxes[1], "Lean 4 Axiom Footprint")
    axioms = list(report.get("axioms_used") or [])
    x0, y0, x1, y1 = boxes[1]
    if not axioms:
        d.text((x0 + 12, y0 + 40), "no axioms reported (kernel not run or axiom-free)", fill=DIM)
    for i, a in enumerate(axioms[:12]):
        ok = a in ALLOWED_AXIOMS
        y = y0 + 40 + i * 22
        d.rectangle((x0 + 12, y, x0 + 12 + 200, y + 14), fill=GOOD if ok else BAD)
        d.text((x0 + 224, y), f"{a}  ({'standard' if ok else 'FORBIDDEN'})", fill=INK)
    for i, v in enumerate((report.get("violations") or [])[:5]):
        d.text((x0 + 12, y1 - 90 + i * 16), f"! {v.get('code')}", fill=BAD)

    # 3. numerical convergence
    _panel(d, boxes[2], "Numerical Convergence (pass rate)")
    num = report.get("numeric") or {}
    curve = list(num.get("convergence") or [])
    x0, y0, x1, y1 = boxes[2]
    px0, py0, px1, py1 = x0 + 30, y0 + 40, x1 - 20, y1 - 30
    d.rectangle((px0, py0, px1, py1), outline=DIM)
    if len(curve) >= 2:
        pts = [(px0 + (px1 - px0) * i / (len(curve) - 1), py1 - (py1 - py0) * max(0.0, min(1.0, v))) for i, v in enumerate(curve)]
        d.line(pts, fill=GOOD if num.get("ok") else BAD, width=3)
    elif not curve:
        d.text((px0 + 8, py0 + 8), "no numerical run", fill=DIM)
    d.text((px0, y1 - 22), f"trials={num.get('trials', 0)} passes={num.get('passes', 0)} seed={num.get('seed', '-')}", fill=INK)

    # 4. telemetry / provenance
    _panel(d, boxes[3], "Environment & Provenance")
    x0, y0, _, _ = boxes[3]
    lines = [
        f"verdict: {verdict}", f"lean available: {report.get('lean_available', False)}",
        f"kernel passed: {report.get('lean_kernel_passed', False)}",
        f"challenge sha256: {str(report.get('challenge_sha256', ''))[:24]}",
        f"solution sha256:  {str(report.get('solution_sha256', ''))[:24]}",
        f"conditional premises flagged: {len(report.get('conditional_premises') or [])}",
    ]
    for i, ln in enumerate(lines):
        d.text((x0 + 12, y0 + 40 + i * 20), ln, fill=INK)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png = buf.getvalue()
    if save_path:
        Path(save_path).write_bytes(png)
    return {"png_bytes": png, "sha256": hashlib.sha256(png).hexdigest(), "width": W, "height": H,
            "path": str(save_path) if save_path else None}
