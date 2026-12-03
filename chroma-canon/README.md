<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Chroma Canon

**Standards-Governed Universal Imaging Engine &amp; Ultra-Fast Agentic W3C SVG 2 Visual-Feedback Studio**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Engine-resvg--py_%2B_Pillow-06B6D4?style=flat" alt="resvg-py + Pillow" />
  <img src="https://img.shields.io/badge/Standards-W3C_·_ISO_·_IETF_·_CIPA-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_Pax_Plugin-F59E0B?style=flat" alt="Code Puppy Plugin" />
</p>

</div>

---

## Overview

**Chroma Canon** (`chroma-canon` / `ccanon`) solves two fundamental problems in agentic coding:

1. **Instant Agentic Visual Feedback for SVG Creation &amp; Editing:**
   LLMs write SVG code blindly—guessing path coordinates, clipping elements outside the `viewBox`, or overlapping text. Chroma Canon rasterizes SVGs in memory in **~2–5 ms** using Rust's **`resvg-py`** and composites a **`viewBox`-mapped `(x, y)` coordinate ruler grid** plus **color-coded `#id` element bounding boxes** over a transparency checkerboard. It returns the rendered PNG directly to the model via `BinaryContent(media_type="image/png")` alongside exact analytical `(min_x, min_y, max_x, max_y)` bounds and W3C SVG 2 diagnostics.
2. **All-Inclusive Standards-Governed Universal Imaging:**
   Opens, reads, inspects, validates, creates, edits, diffs, and converts across **12 major vector, raster, container, icon, and document formats** using the binary and structural rules defined by the official organizing body that created and/or maintains each specification.

---

## Canonical Image Format Standards Registry

Every file opened, validated, created, or converted by Chroma Canon is checked against its authoritative governing body's specification (`src/chroma_canon/standards.py`):

| Format ID | Extensions | Creating / Maintaining Body | Governing Standards Enforced |
| :--- | :--- | :--- | :--- |
| **`SVG`** | `.svg`, `.svgz` | **W3C** (SVG Working Group) | **W3C SVG 2**, **W3C SVG 1.1 (2nd Ed.)**, **W3C XML 1.0 (5th Ed.)**, Path Data BNF Grammar (Sec 9.3.9), `viewBox` clipping, IRI `#id` resolution, SVG-AAM (`<title>`/`<desc>`) |
| **`PNG`** | `.png`, `.apng` | **W3C PNG Working Group &amp; ISO/IEC JTC 1/SC 24** | **W3C PNG (3rd Ed.)**, **ISO/IEC 15948**, **RFC 2083** — 8-byte signature, `IHDR` first-chunk rule, Table 11.1 bit-depth/color-type pairs, `PLTE`-before-`IDAT`, IEEE 802.3 CRC-32 per chunk, `IEND` trailer |
| **`JPEG`** | `.jpg`, `.jpeg`, `.jfif` | **ISO/IEC JTC 1/SC 29 / WG 1, ITU-T VCEG &amp; CIPA** | **ISO/IEC 10918-1 \| ITU-T T.81**, **ISO/IEC 10918-5 (JFIF)**, **CIPA DC-008 (Exif 2.32/3.0)**, **ICC.1:2022 (`APP2`)** — `SOI` (`0xFFD8`), marker segment framing, `SOF0..2`, `SOS`, `EOI` (`0xFFD9`) |
| **`WEBP`** | `.webp` | **Google &amp; IETF** | **IETF RFC 9649**, **RIFF Container** — `RIFF....WEBP` header, container payload length verification, primary `VP8 ` / `VP8L` / `VP8X` chunk validation |
| **`AVIF`** | `.avif` | **Alliance for Open Media (AOMedia) &amp; MPEG** | **AOMedia AVIF v1.1.0**, **ISO/IEC 23008-12 (HEIF)**, **ISO/IEC 14496-12 (ISOBMFF)** — `ftyp` box brand validation (`avif`, `avis`, `mif1`) |
| **`GIF`** | `.gif` | **CompuServe** | **CompuServe GIF87a &amp; GIF89a Specification** — 6-byte signature, Logical Screen Descriptor, Global Color Table flags, `0x3B` trailer |
| **`TIFF`** | `.tif`, `.tiff` | **Adobe Inc. &amp; ISO TC 130** | **Adobe TIFF Revision 6.0**, **ISO 12639**, **ISO 12234-2** — `II`/`MM` endian BOM, magic `42` (Classic) / `43` (BigTIFF), in-bounds `IFD0` offset |
| **`BMP`** | `.bmp`, `.dib` | **Microsoft &amp; IBM** | **MS Windows GDI `BITMAPFILEHEADER` &amp; `BITMAPINFOHEADER` / `BITMAPV5HEADER`** — `BM` signature, DIB header size, pixel array offset bounds |
| **`ICO`** | `.ico`, `.cur` | **Microsoft** | **MS Windows `ICONDIR` &amp; `ICONDIRENTRY`** — multi-resolution `[16, 32, 48, 64, 128, 256]` directory entries and payload offset bounds |
| **`PDF`** | `.pdf` | **Adobe &amp; ISO TC 171/SC 2** | **ISO 32000-1 (PDF 1.7) &amp; ISO 32000-2 (PDF 2.0)** — `%PDF-` header &amp; `%%EOF` trailer |
| **`PPM`** | `.ppm`, `.pgm`, `.pbm` | **Netpbm Project** | **Netpbm `P1`–`P6` Specification** |
| **`TGA`** | `.tga` | **Truevision Inc.** | **Truevision TGA Specification v2.0** |

---

## Code Puppy &amp; `pydantic-ai-pax` Integration

Chroma Canon ships with both a **native `pydantic_ai_pax.plugins.Plugin`** (`ChromaCanonPlugin`) and a **Code Puppy drop-in plugin bridge** (`chroma-canon install-puppy`).

### 10 Agentic Tools Exposed to the Model

| Tool Name | Vision (`BinaryContent`) | Capabilities |
| :--- | :---: | :--- |
| **`svg_render_feedback`** | Yes (`code_mode_native`) | Renders SVG in ~3 ms with `(x, y)` coordinate grid + element `#id` bounding boxes and returns the PNG + full W3C SVG 2 analysis. |
| **`svg_create`** | Yes (`code_mode_native`) | Builds a W3C SVG 2 document from declarative elements or raw markup, validates it, and returns the rendered visual-feedback PNG. |
| **`svg_edit`** | Yes (`code_mode_native`) | Mutates elements by `#id`/`<tag>` (`update`, `append`, `delete`, `fit_viewbox`) and immediately returns the updated visual preview. |
| **`svg_validate`** | JSON Report | Validates XML 1.0, W3C SVG 2 namespace, `viewBox`, Path BNF grammar, `#id` references, out-of-bounds geometry, and optimizes SVG. |
| **`image_inspect`** | Yes (`code_mode_native`) | Validates any image against its governing standard, extracts dimensions, mode, Exif (CIPA DC-008), ICC profile, dominant palette, and preview. |
| **`image_create`** | JSON Report | Creates a new image in any standard format (`solid`, `checkerboard`, `linear_gradient`, `grid`, `test_card`). |
| **`image_edit`** | Yes (`code_mode_native`) | Applies deterministic edit pipelines (`resize`, `crop`, `pad`, `rotate`, `flip`, `adjust`, `filter`, `annotate`, `strip_metadata`). |
| **`image_convert`** | JSON Report | Translates between any vector, raster, icon, or PDF format, including true raster-to-SVG scanline vector tracing (`svg_trace_mode="vector"`). |
| **`image_visual_diff`** | Yes (`code_mode_native`) | Computes pixel-level MAE, RMSE, PSNR (dB), % changed pixels, diff bounding box, and returns a 3-panel `[A \| B \| Heatmap]` PNG. |
| **`image_standards_info`** | JSON Report | Queries the governing body, specification IDs, color modes, metadata containers, and structural rules for any image format. |

### Slash Commands in Code Puppy

- `/svg view <path>` — Render with coordinate grid &amp; bounding boxes and emit terminal/file preview
- `/svg validate <path>` — Run full W3C SVG 2 &amp; Path BNF grammar validation
- `/svg optimize <path>` — Prune unused `<defs>`, upgrade `xlink:href` → `href`, and round float coordinates
- `/svg fit <path>` — Auto-crop `viewBox` to tightly wrap all graphical elements
- `/image inspect <path>` — Full binary standard compliance, Exif/ICC metadata, and palette report
- `/image convert <src> <dst>` — Convert across any supported vector/raster/icon/PDF formats
- `/image diff <a> <b> [out.png]` — Pixel-level PSNR/MAE comparison &amp; heatmap
- `/image standards [format]` — Inspect organizing body specification rules

---

## CLI Quick Start (`chroma-canon` / `ccanon`)

### 1. Make `chroma-canon` &amp; `ccanon` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\chroma-canon" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" chroma-canon standards
```

### 2. Core CLI Commands
```powershell
# List all 12 governing image standards (or use short alias `ccanon`)
chroma-canon standards

# Create a W3C SVG 2 graphic and render its visual-feedback PNG with coordinate grid + bboxes
chroma-canon create-svg badge.svg -w 400 -h 200 --title "Tanukura Badge" --body "<circle id='orb' cx='100' cy='100' r='50' fill='#06B6D4'/>"
chroma-canon render badge.svg -o badge.feedback.png --grid --bboxes

# Convert SVG or raster to any standard format (PNG, WEBP, AVIF, ICO, PDF, TIFF, BMP, GIF, SVG)
chroma-canon convert badge.svg badge.webp
chroma-canon convert badge.svg badge.ico
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
