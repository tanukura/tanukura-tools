<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Folio Forge

**Standards-Governed Universal Document Studio &amp; Multi-Page Visual Contact-Sheet Layout Verifier**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Engine-Pure_Python_%2B_Pillow-06B6D4?style=flat" alt="Pure Python + Pillow" />
  <img src="https://img.shields.io/badge/Standards-ISO_·_ECMA_·_OASIS_·_W3C_·_IETF-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_pydantic--ai-F59E0B?style=flat" alt="Code Puppy Plugin" />
</p>

</div>

---

## Overview

**Folio Forge** (`folio-forge` / `fforge`) is an in-process, zero-daemon, standards-governed document creation, inspection, cross-format conversion, redline diffing, and multi-page visual layout verification engine for **Code Puppy** and **Tanukura Bento**:

1. **Multi-Page Visual Contact-Sheet Layout Verifier:**
   Agents frequently generate documents with tables wider than the printable margins, broken heading hierarchies, or orphaned headings stranded at the bottom of a page. Folio Forge paginates any document and renders a **Multi-Page Visual Contact-Sheet PNG** with dashed margin guides, running headers/footers, red right-margin **`OVERFLOW ->`** badges, and amber **`ORPHAN HEADING`** warning badges.
2. **Standards-Governed Document Creation, Validation &amp; Cross-Format Conversion:**
   Directly builds, inspects, validates, diffs, and converts across **7 canonical document standards** (`PDF`, `DOCX`, `XLSX`, `PPTX`, `ODT`, `EPUB`, `MARKDOWN`) using pure Python stdlib (`zipfile`, `xml.etree.ElementTree`, `re`, `difflib`) + `Pillow` + strict `pydantic` v2 models.

---

## Canonical Document Standards Registry

Every file validated, inspected, created, or converted by Folio Forge is checked against its authoritative governing body's specification (`src/folio_forge/standards.py`):

| Format ID | Extensions | Creating / Maintaining Body | Governing Standards Enforced |
| :--- | :--- | :--- | :--- |
| **`PDF`** | `.pdf` | **Adobe Inc. &amp; ISO TC 171/SC 2** | **ISO 32000-2:2020 (PDF 2.0)** &amp; **ISO 19005 (PDF/A)** — `%PDF-1.x`/`%PDF-2.0` header, `/Type /Catalog`, `/Type /Pages`, `/Count`, `xref` cross-reference table, `%%EOF` trailer |
| **`DOCX`** | `.docx` | **ECMA TC45 &amp; ISO/IEC JTC 1/SC 34** | **ISO/IEC 29500 / ECMA-376 Open Packaging Conventions WordprocessingML** — ZIP OPC container, `[Content_Types].xml`, `_rels/.rels`, `word/document.xml` W3C XML well-formedness &amp; namespace |
| **`XLSX`** | `.xlsx` | **ECMA TC45 &amp; ISO/IEC JTC 1/SC 34** | **ISO/IEC 29500 / ECMA-376 SpreadsheetML** — ZIP OPC container, `[Content_Types].xml`, `xl/workbook.xml`, `xl/worksheets/sheet*.xml` |
| **`PPTX`** | `.pptx` | **ECMA TC45 &amp; ISO/IEC JTC 1/SC 34** | **ISO/IEC 29500 / ECMA-376 PresentationML** — ZIP OPC container, `[Content_Types].xml`, `ppt/presentation.xml`, `ppt/slides/slide*.xml` |
| **`ODT`** | `.odt` | **OASIS &amp; ISO/IEC JTC 1/SC 34** | **ISO/IEC 26300 / OASIS OpenDocument Text v1.3** — ZIP container, `mimetype` (`application/vnd.oasis.opendocument.text`), `META-INF/manifest.xml`, `content.xml` |
| **`EPUB`** | `.epub` | **IDPF &amp; W3C Publishing WG** | **W3C EPUB 3.3 Recommendation** — ZIP OCF container, uncompressed first entry `mimetype` == `application/epub+zip`, `META-INF/container.xml`, package `.opf` |
| **`MARKDOWN`** | `.md`, `.markdown` | **IETF &amp; CommonMark / GitHub** | **IETF RFC 7763 CommonMark / GitHub Flavored Markdown** — monotonic heading hierarchy, closed code fences, GFM table column count consistency, relative link integrity |

---

## Agentic Tools (`pydantic-ai` &amp; Code Puppy UC)

| Tool Name | Vision (`BinaryContent`) | Capabilities |
| :--- | :---: | :--- |
| **`folio_render_contact_sheet`** | Yes (`code_mode_native`) | Paginates a document and renders a multi-page contact-sheet PNG with margin guides, red overflow badges, and amber orphan-heading badges. |
| **`folio_create`** | Yes (`code_mode_native`) | Creates a standards-compliant `.docx`, `.xlsx`, `.pptx`, `.odt`, `.epub`, `.pdf`, or `.md` and returns its rendered contact-sheet preview. |
| **`folio_inspect`** | JSON Report | Validates and extracts headings, paragraphs, structured tables, metadata, word/page counts, and layout warnings. |
| **`folio_validate`** | JSON Report | Enforces ISO/IEC, ECMA, OASIS, W3C, and IETF specification checks on headers, ZIP OPC streams, XML namespaces, and Markdown structure. |
| **`folio_convert`** | JSON Report | Converts structured sections, headings, paragraphs, and tables across any supported format (`.md -> .docx -> .pdf -> .odt`). |
| **`folio_redline_diff`** | JSON Report | Compares two documents (even across formats, e.g. `.md` vs `.docx`) clause-by-clause and section-by-section with inline redline markup. |
| **`folio_standards_info`** | JSON Report | Queries governing standards bodies, specification IDs, MIME types, and structural rules for any document format. |

---

## CLI Quick Start (`folio-forge` / `fforge`)

### 1. Make `folio-forge` &amp; `fforge` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\folio-forge" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" folio-forge standards
```

### 2. Core CLI Commands
```powershell
# List all 7 governing document & office archive standards (or use short alias `fforge`)
folio-forge standards

# Inspect & validate any PDF, DOCX, XLSX, PPTX, ODT, EPUB, or Markdown file
folio-forge inspect spec.docx
folio-forge validate spec.docx

# Render a Multi-Page Visual Contact-Sheet PNG with margin guides & overflow/orphan badges
folio-forge contact-sheet spec.docx -o spec.contact.png

# Convert between any supported document formats (.md <-> .docx <-> .pdf <-> .odt <-> .epub)
folio-forge convert README.md README.docx

# Run a cross-format clause-by-clause redline diff
folio-forge diff v1.md v2.docx
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
