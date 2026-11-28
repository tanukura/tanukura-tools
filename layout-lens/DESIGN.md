# Layout Lens — Architecture &amp; Standards Design (`v0.1.0`)

## 1. Architectural Goal

Provide **Code Puppy**, **`pydantic-ai`**, and the **Tanukura · Bento** suite with an in-process, zero-daemon, zero-port UI layout geometry, W3C WCAG 2.2 contrast, WAI-ARIA 1.2 accessibility, and ECMA-48 TUI auditing and visual heatmap engine.

---

## 2. Agentic Visual Layout Audit Loop

```mermaid
sequenceDiagram
    participant Agent as Code Puppy / LLM Agent
    participant Plugin as LayoutLens Toolset (layout_lens)
    participant Engine as Audit Engine (engine.py)
    participant Heatmap as Pillow Heatmap Compositor (visual_feedback.py)

    Agent->>Plugin: layout_render_heatmap(source, mode="html" | "boxes" | "tui")
    Plugin->>Engine: Parse HTML/CSS, 2D Boxes, or ECMA-48 ANSI SGR + CJK/Emoji grid
    Engine->>Engine: Check WCAG 2.2 contrast, SC 2.5.8 24x24 target sizes, WAI-ARIA 1.2, collisions & overflow
    Plugin->>Heatmap: Render viewport frame, ruler ticks, red hatched collisions & amber WCAG/overflow badges
    Plugin-->>Agent: ToolReturn(BinaryContent(image/png) + Structured LayoutAuditReport JSON)
    Note over Agent: Agent inspects collision coordinates & auto-remediated hex colors and fixes layout
```

---

## 3. Module Architecture

| Module | Responsibility |
| :--- | :--- |
| [`src/layout_lens/standards.py`](src/layout_lens/standards.py) | Strict Pydantic v2 models (`LayoutStandardSpec`, `LayoutFinding`, `ContrastAuditResult`) and `LAYOUT_STANDARDS_REGISTRY` covering `WCAG_22`, `WAI_ARIA`, `HTML_LIVING`, `CSS_BOX_GRID`, and `ECMA_48_TUI`. |
| [`src/layout_lens/engine.py`](src/layout_lens/engine.py) | Pure-Python + stdlib (`html.parser`, `unicodedata`, `re`, `math`) implementation of `compute_wcag_contrast`, `audit_html_accessibility_and_layout`, `audit_layout_boxes`, and `audit_tui_ansi_screen`. |
| [`src/layout_lens/visual_feedback.py`](src/layout_lens/visual_feedback.py) | Pillow-based `render_layout_heatmap` rendering viewport frames, ruler ticks, red hatched collision zones, amber WCAG/overflow callouts, and ECMA-48 TUI character grids. |
| [`src/layout_lens/code_puppy_plugin.py`](src/layout_lens/code_puppy_plugin.py) | 6 agentic tools (`layout_render_heatmap`, `layout_audit_html`, `layout_audit_boxes`, `layout_audit_tui`, `layout_wcag_contrast`, `layout_standards_info`), `get_toolset()`, and `install_into_code_puppy()`. |
| [`src/layout_lens/cli.py`](src/layout_lens/cli.py) | Typer CLI (`layout-lens` and `llens`). |
