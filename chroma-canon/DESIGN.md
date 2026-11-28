# Chroma Canon — Architecture &amp; Standards Design (`v0.1.0`)

## 1. Architectural Goal

Provide **Code Puppy**, **`pydantic-ai-pax`**, and the **Tanukura · Bento** platform with:
1. **Sub-10ms Closed-Loop SVG Visual Feedback:** Let coding agents write or mutate W3C SVG 2 code and immediately *see* the rendered output overlaid with a `viewBox`-accurate `(x, y)` coordinate grid and `#id` element bounding boxes.
2. **Standards-Governed Universal Imaging:** Open, read, validate, create, edit, diff, and translate any image format according to the binary and structural specifications published by its creating and maintaining standards body.

---

## 2. Agentic Visual Feedback Loop

```mermaid
sequenceDiagram
    participant Agent as Code Puppy / LLM Agent
    participant Plugin as ChromaCanonPlugin
    participant SVG as W3C SVG 2 Engine (svg_engine.py)
    participant Resvg as Rust resvg-py + Grid/BBox Compositor
    participant Viewer as Live Workbench (:8775)

    Agent->>Plugin: svg_create / svg_edit / svg_render_feedback(grid=True, show_bboxes=True)
    Plugin->>SVG: Parse XML 1.0, validate Path BNF & url(#id) refs, compute element BBoxes
    Plugin->>Resvg: Rasterize SVG -> PNG bytes in memory (~3 ms)
    Resvg->>Resvg: Composite checkerboard + viewBox (x,y) ruler grid + #id BBox badges
    Plugin-->>Viewer: Push live state update (rev #N)
    Plugin-->>Agent: ToolReturn(BinaryContent(image/png) + W3C SVG Analysis JSON)
    Note over Agent: Agent visually inspects coordinates & fixes clipping/alignment in 1 turn
```

---

## 3. Module Architecture

| Module | Responsibility |
| :--- | :--- |
| [`src/chroma_canon/standards.py`](src/chroma_canon/standards.py) | `FORMAT_STANDARDS_REGISTRY` mapping 12 formats (`SVG`, `PNG`, `JPEG`, `WEBP`, `AVIF`, `GIF`, `TIFF`, `BMP`, `ICO`, `PDF`, `PPM`, `TGA`) to their organizing bodies (`W3C`, `ISO/IEC`, `ITU-T`, `IETF`, `AOMedia`, `CIPA`, `Adobe`, `CompuServe`, `Microsoft`, `Netpbm`, `Truevision`) plus binary chunk/marker/CRC-32 compliance validators. |
| [`src/chroma_canon/svg_engine.py`](src/chroma_canon/svg_engine.py) | W3C SVG 2 / 1.1 creator, 20-command Path Data BNF grammar parser & validator, analytical 2D bounding-box solver, broken `url(#id)` detector, out-of-`viewBox` detector, DOM mutator, and optimizer. |
| [`src/chroma_canon/raster_engine.py`](src/chroma_canon/raster_engine.py) | Universal image reader/inspector (Exif CIPA DC-008, ICC profile, dominant palette), multi-pattern image generator, non-destructive edit pipeline, any-to-any format converter, and scanline run-length raster-to-SVG vector tracer. |
| [`src/chroma_canon/visual_feedback.py`](src/chroma_canon/visual_feedback.py) | `resvg-py` in-memory rasterizer, `viewBox`-mapped coordinate ruler grid renderer, element `#id` bounding-box highlighter, pixel-level `visual_diff` PSNR/MAE heatmap generator, and terminal graphics emitter. |
| [`src/chroma_canon/code_puppy_plugin.py`](src/chroma_canon/code_puppy_plugin.py) | Native `pydantic_ai_pax.plugins.Plugin` (`ChromaCanonPlugin`) + Code Puppy `register_callbacks.py` bridge + `/svg` and `/image` slash commands + `install_into_code_puppy()`. |
| [`src/chroma_canon/viewer_server.py`](src/chroma_canon/viewer_server.py) | FastAPI live interactive workbench (`:8775`) with `/api/bento/manifest`, `/api/standards`, `/api/svg/render`, `/api/svg/edit`, `/api/svg/optimize`, and `/api/image/convert`. |
| [`src/chroma_canon/cli.py`](src/chroma_canon/cli.py) | `chroma-canon` (`ccanon`) Typer CLI. |
