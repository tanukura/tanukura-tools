<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Layout Lens

**Standards-Governed UI Layout Collision, Viewport Overflow, W3C WCAG 2.2 Contrast, WAI-ARIA 1.2 Accessibility &amp; ECMA-48 TUI Visual Heatmap Engine**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Engine-Pure_Python_%2B_Pillow-06B6D4?style=flat" alt="Pure Python + Pillow" />
  <img src="https://img.shields.io/badge/Standards-WCAG_2.2_·_WAI--ARIA_1.2_·_WHATWG_·_ECMA--48-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_Pax_Plugin-F59E0B?style=flat" alt="Code Puppy Plugin" />
</p>

</div>

---

## Overview

**Layout Lens** (`layout-lens` / `llens`) gives coding agents and developers deterministic, standards-governed spatial and accessibility vision across **Web HTML/CSS**, **2D Desktop/Component Box Layouts**, and **ECMA-48 / ANSI Terminal UIs (TUIs)**—with zero daemons, zero servers, and zero browser dependencies:

1. **W3C WCAG 2.2 Contrast Math &amp; Auto-Remediation:**
   Computes exact relative luminance ($L = 0.2126R + 0.7152G + 0.0722B$) and contrast ratios ($1.0:1 \dots 21.0:1$), evaluates AA (`4.5:1` normal, `3.0:1` large/UI) and AAA (`7.0:1` normal, `4.5:1` large), and automatically solves for the **closest accessible foreground hex color** when contrast fails.
2. **HTML Living Standard, WAI-ARIA 1.2 &amp; CSS Box Layout Auditing:**
   Parses HTML and CSS (`<style>` + inline styles) to catch missing `<img alt>`, unlabeled `<input>`/`<button>` controls, nested interactive elements (`<button>` inside `<a>`), duplicate IDs, skipped heading levels (`<h1>` → `<h3>`), undersized interactive targets (`< 24x24` CSS px per WCAG 2.2 SC 2.5.8), **sibling bounding-box collisions**, and **viewport overflow**.
3. **ECMA-48 / ANSI X3.64 Terminal Grid &amp; Box-Drawing Continuity:**
   Parses 16-color, 256-color, and 24-bit truecolor CSI SGR sequences, calculates exact terminal column coordinates accounting for 2-column CJK/Fullwidth/Emoji glyphs (`unicodedata.east_asian_width`), flags lines overflowing `cols` or `rows`, checks per-cell contrast, and detects **broken Unicode box-drawing corners** (`─│┌┐└┘├┤┬┴┼╭╮╯╰═║╔╗╚╝`).
4. **Pillow Visual Layout &amp; Accessibility Heatmap PNGs:**
   Synthesizes annotated PNG heatmaps overlaying **bright red hatched intersection zones** on colliding sibling boxes, **amber callout borders** on viewport overflows and WCAG 2.2 violations, and a top telemetry banner returned directly to multimodal agents via `BinaryContent(media_type="image/png")`.

---

## Canonical UI Layout &amp; Accessibility Standards Registry

Every audit executed by Layout Lens is governed by five authoritative standards in [`src/layout_lens/standards.py`](src/layout_lens/standards.py):

| Standard ID | Maintaining Body | Governing Specifications | Enforced Invariants |
| :--- | :--- | :--- | :--- |
| **`WCAG_22`** | **W3C** (AG WG) | **W3C WCAG 2.2**, **ISO/IEC 40500** (SC 1.4.3, 1.4.6, 1.4.11, 2.5.8) | Relative luminance contrast `>= 4.5:1` (AA normal), `>= 3.0:1` (AA large/UI), `>= 7.0:1` (AAA normal), interactive target size `>= 24x24` CSS px |
| **`WAI_ARIA`** | **W3C** (ARIA WG) | **W3C WAI-ARIA 1.2**, **HTML-AAM 1.0**, **AccName 1.2** | Valid ARIA role taxonomy, non-empty accessible names on `<button>`/`<a>`/inputs, `<img alt>`, `<label for>` associations, sequential `<h1>..<h6>` hierarchy |
| **`HTML_LIVING`** | **WHATWG** | **WHATWG HTML Living Standard** (§3.2.5.2.7, §3.2.6, §4.10) | Globally unique `id` attributes, prohibition of nested interactive controls (`<button>`, `<a>`, `<input>`, `<select>`, `<textarea>`) |
| **`CSS_BOX_GRID`** | **W3C** (CSSWG) | **W3C CSS Box Model Level 3**, **Box Alignment 3**, **CSS Grid 2**, **Flexbox 1** | Zero unpermitted pairwise sibling bounding-box intersections, strict `[0, viewport_width] x [0, viewport_height]` containment |
| **`ECMA_48_TUI`** | **Ecma International &amp; Unicode Consortium** | **ECMA-48 (5th Ed.) / ISO/IEC 6429**, **ANSI X3.64**, **Unicode UAX #11** | CSI SGR parsing, 2-column East Asian Wide/Fullwidth &amp; Emoji cell math, line width `<= cols`, screen height `<= rows`, continuous Unicode box-drawing corners |

---

## Code Puppy &amp; `pydantic-ai` Integration

Layout Lens provides a `pydantic_ai.toolsets.FunctionToolset(id="layout_lens")` (`get_toolset()`), a native `pydantic_ai_pax.plugins.Plugin`, and a Code Puppy Universal Constructor installer (`layout-lens install-puppy`).

### 6 Agentic Tools

| Tool Name | Vision (`BinaryContent`) | Description |
| :--- | :---: | :--- |
| **`layout_render_heatmap`** | Yes (`code_mode_native`) | Renders a visual layout &amp; accessibility heatmap PNG (`boxes`, `html`, or `tui`) with red hatched collision zones and amber overflow/WCAG callouts. |
| **`layout_audit_html`** | JSON Report | Audits HTML &amp; CSS against WHATWG HTML, W3C WAI-ARIA 1.2, WCAG 2.2 contrast &amp; `24x24` target size, sibling collisions, and viewport overflow. |
| **`layout_audit_boxes`** | JSON Report | Audits explicit 2D UI box specs for pairwise overlaps, viewport clipping, `< 24x24px` target sizes, and WCAG 2.2 contrast. |
| **`layout_audit_tui`** | JSON Report | Audits ECMA-48 ANSI terminal screens for CJK/emoji cell width overflow, row overflow, cell contrast, and box-drawing corner continuity. |
| **`layout_wcag_contrast`** | JSON Report | Computes W3C WCAG 2.2 relative luminance, contrast ratio (`1.0..21.0`), AA/AAA status, and closest accessible foreground hex color. |
| **`layout_standards_info`** | JSON Report | Queries formulas, thresholds, and invariants from `LAYOUT_STANDARDS_REGISTRY`. |

---

## CLI Quick Start (`layout-lens` / `llens`)

### 1. Make `layout-lens` &amp; `llens` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\layout-lens" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" layout-lens standards
```

### 2. Core CLI Commands
```powershell
# List all 5 governing layout & accessibility standards (or use short alias `llens`)
layout-lens standards

# Compute WCAG 2.2 contrast and auto-solve closest accessible foreground hex color
layout-lens contrast "#777777" "#FFFFFF"

# Audit an HTML file and save a visual collision & accessibility heatmap PNG
layout-lens audit-html page.html -o page.heatmap.png

# Audit an ECMA-48 ANSI terminal capture (80x24) and render its TUI grid heatmap
layout-lens audit-tui screen.ansi --cols 80 --rows 24 -o tui.heatmap.png

# Install into Code Puppy (~/.code_puppy/tools/bento/layout_lens.py)
layout-lens install-puppy
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
