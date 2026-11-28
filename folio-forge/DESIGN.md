# Folio Forge — Architecture & Design Document

## 1. Purpose & Design Philosophy

**Folio Forge** (`folio-forge`) is a pure-Python, zero-server, zero-daemon universal document engineering studio built for **Code Puppy** and the **Tanukura Bento Suite**.

### Core Tenets
- **Zero Daemons / Zero Ports:** Runs 100% in-process using Python's standard library (`zipfile`, `xml.etree.ElementTree`, `re`, `difflib`) plus `Pillow` and strict `pydantic` v2 models.
- **Standards-Governed By Construction:** Every supported document format (`PDF`, `DOCX`, `XLSX`, `PPTX`, `ODT`, `EPUB`, `MARKDOWN`) is mapped to its official creating and maintaining standards body in `DOCUMENT_STANDARDS_REGISTRY`.
- **Visual Pagination & Layout Feedback:** Renders multi-page contact sheets with dashed margin guides, bordered tables, red right-margin overflow indicators, and amber orphan-heading warnings so vision-capable agents can inspect pagination before delivering documents.

---

## 2. Module Architecture

```
folio-forge/
├── pyproject.toml
├── README.md
├── DESIGN.md
├── LICENSE
├── docs/assets/tanukura-bento-shield.svg
├── src/folio_forge/
│   ├── __init__.py
│   ├── standards.py          # DocumentStandardSpec, DocumentFinding, DocumentValidationReport, DOCUMENT_STANDARDS_REGISTRY
│   ├── engine.py             # inspect_document, create_document, convert_document, redline_diff, paginate_sections
│   ├── visual_feedback.py    # render_document_contact_sheet (Pillow multi-page contact-sheet renderer)
│   ├── code_puppy_plugin.py  # 7 folio_* tools, get_toolset(), install_into_code_puppy()
│   └── cli.py                # folio-forge / fforge Typer CLI
└── tests/
    └── test_folio_forge.py
```

---

## 3. Standards Enforcement Matrix

1. **PDF (`ISO 32000-2:2020` & `ISO 19005`)**: Checks `%PDF-1.x`/`%PDF-2.0` magic signature, `/Type /Catalog`, `/Type /Pages`, `/Count`, `xref` cross-reference table, and `%%EOF` trailer.
2. **DOCX (`ISO/IEC 29500` / `ECMA-376` WordprocessingML)**: Verifies PKZIP Open Packaging Conventions container, `[Content_Types].xml`, `_rels/.rels`, and `word/document.xml` W3C XML well-formedness and namespace `http://schemas.openxmlformats.org/wordprocessingml/2006/main`.
3. **XLSX (`ISO/IEC 29500` / `ECMA-376` SpreadsheetML)**: Verifies ZIP OPC container, `[Content_Types].xml`, `xl/workbook.xml`, and `xl/worksheets/sheet*.xml`.
4. **PPTX (`ISO/IEC 29500` / `ECMA-376` PresentationML)**: Verifies ZIP OPC container, `[Content_Types].xml`, `ppt/presentation.xml`, and `ppt/slides/slide*.xml`.
5. **ODT (`ISO/IEC 26300` OASIS OpenDocument Text)**: Verifies ZIP container, `mimetype` entry (`application/vnd.oasis.opendocument.text`), `META-INF/manifest.xml`, and `content.xml`.
6. **EPUB (`W3C EPUB 3.3`)**: Verifies ZIP OCF container, uncompressed (`ZIP_STORED`) first entry `mimetype` == `application/epub+zip`, `META-INF/container.xml`, and package `.opf`.
7. **MARKDOWN (`IETF RFC 7763` CommonMark / GFM)**: Verifies UTF-8 encoding, monotonic heading hierarchy, closed code fences, consistent GFM table column counts, and relative link integrity.
