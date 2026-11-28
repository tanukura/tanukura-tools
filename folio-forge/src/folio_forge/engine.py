"""Standards-governed universal document engine for Folio Forge.

Provides pure-Python creation, structural inspection, cross-format conversion,
pagination modeling, and cross-format paragraph/section redline diffing across
PDF, DOCX, XLSX, PPTX, ODT, EPUB, and MARKDOWN.
"""

from __future__ import annotations

import difflib
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from pydantic import BaseModel, ConfigDict, Field

from folio_forge.standards import (
    DocumentValidationReport,
    detect_document_format,
    get_standard_spec,
    validate_document_standard,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
DC_NS = "http://purl.org/dc/elements/1.1/"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
ODF_OFFICE_NS = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
ODF_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
ODF_TABLE_NS = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
XHTML_NS = "http://www.w3.org/1999/xhtml"

# Page layout constants (in character/line units for deterministic pagination & overflow detection)
MAX_CHARS_PER_LINE = 78
MAX_TABLE_ROW_CHARS = 74
LINES_PER_PAGE = 32


class DocumentPageModel(BaseModel):
    """Structured model of a single paginated page, slide, or worksheet."""

    model_config = ConfigDict(extra="forbid")

    page_number: int
    headings: list[dict[str, Any]] = Field(default_factory=list)
    paragraphs: list[str] = Field(default_factory=list)
    tables: list[list[list[str]]] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
    line_count: int = 0
    overflow_warnings: list[str] = Field(default_factory=list)
    orphan_headings: list[str] = Field(default_factory=list)


class DocumentInspectionReport(BaseModel):
    """Comprehensive structural inspection and standards validation report for a document."""

    model_config = ConfigDict(extra="forbid")

    path: str | None = None
    format_id: str
    valid: bool
    title: str
    author: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    headings: list[dict[str, Any]] = Field(default_factory=list)
    paragraphs: list[str] = Field(default_factory=list)
    tables: list[list[list[str]]] = Field(default_factory=list)
    sections: list[dict[str, Any]] = Field(default_factory=list)
    word_count: int
    character_count: int
    page_count: int
    pages: list[DocumentPageModel] = Field(default_factory=list)
    structural_warnings: list[str] = Field(default_factory=list)
    validation: DocumentValidationReport


class RedlineDiffReport(BaseModel):
    """Cross-format paragraph-by-paragraph and section-by-section redline diff report."""

    model_config = ConfigDict(extra="forbid")

    doc_a_path: str
    doc_b_path: str
    doc_a_format: str
    doc_b_format: str
    similarity_score: float
    added_clauses: list[str] = Field(default_factory=list)
    removed_clauses: list[str] = Field(default_factory=list)
    modified_clauses: list[dict[str, Any]] = Field(default_factory=list)
    section_diffs: list[dict[str, Any]] = Field(default_factory=list)
    unified_redline_markup: str
    summary: dict[str, int] = Field(default_factory=dict)


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _element_text(elem: ET.Element) -> str:
    return "".join(elem.itertext()).strip()


def _normalize_sections(
    sections: list[dict[str, Any]] | None,
    default_title: str = "Untitled Document",
) -> list[dict[str, Any]]:
    if not sections:
        return [
            {
                "heading": default_title,
                "level": 1,
                "paragraphs": [],
                "table": None,
                "page_break_before": False,
            }
        ]
    normalized: list[dict[str, Any]] = []
    for sec in sections:
        heading = str(sec.get("heading") or "").strip()
        level = int(sec.get("level", 1) or 1)
        level = max(1, min(6, level))
        raw_paras = sec.get("paragraphs") or []
        paragraphs = [str(p).strip() for p in raw_paras if str(p).strip()]
        raw_table = sec.get("table")
        table: list[list[str]] | None = None
        if raw_table and isinstance(raw_table, list):
            table = [[str(cell) for cell in row] for row in raw_table if isinstance(row, (list, tuple))]
        page_break = bool(sec.get("page_break_before", False))
        normalized.append(
            {
                "heading": heading,
                "level": level,
                "paragraphs": paragraphs,
                "table": table,
                "page_break_before": page_break,
            }
        )
    return normalized


def paginate_sections(
    sections: list[dict[str, Any]],
    *,
    lines_per_page: int = LINES_PER_PAGE,
    max_chars_per_line: int = MAX_CHARS_PER_LINE,
    max_table_row_chars: int = MAX_TABLE_ROW_CHARS,
) -> tuple[list[DocumentPageModel], list[str]]:
    """Paginate structured document sections into pages and detect layout warnings."""
    pages: list[DocumentPageModel] = []
    structural_warnings: list[str] = []

    current_page_num = 1
    current_lines = 0
    current_headings: list[dict[str, Any]] = []
    current_paragraphs: list[str] = []
    current_tables: list[list[list[str]]] = []
    current_items: list[dict[str, Any]] = []
    current_overflows: list[str] = []
    current_orphans: list[str] = []

    def _flush_page() -> None:
        nonlocal current_page_num, current_lines, current_headings, current_paragraphs
        nonlocal current_tables, current_items, current_overflows, current_orphans
        if not current_items and pages:
            return
        # Check if the very last item on the page is a heading (orphan heading at bottom of page!)
        if current_items and current_items[-1]["type"] == "heading":
            orphan_text = current_items[-1]["text"]
            msg = f"Page {current_page_num}: Orphan heading '{orphan_text}' stranded at bottom of page without following body text."
            if orphan_text not in current_orphans:
                current_orphans.append(orphan_text)
            structural_warnings.append(msg)

        pages.append(
            DocumentPageModel(
                page_number=current_page_num,
                headings=current_headings,
                paragraphs=current_paragraphs,
                tables=current_tables,
                items=current_items,
                line_count=current_lines,
                overflow_warnings=current_overflows,
                orphan_headings=current_orphans,
            )
        )
        current_page_num += 1
        current_lines = 0
        current_headings = []
        current_paragraphs = []
        current_tables = []
        current_items = []
        current_overflows = []
        current_orphans = []

    prev_level = 0
    for sec in sections:
        if sec.get("page_break_before") and current_items:
            _flush_page()

        heading = str(sec.get("heading") or "").strip()
        level = int(sec.get("level", 1) or 1)
        paragraphs: list[str] = list(sec.get("paragraphs") or [])
        table: list[list[str]] | None = sec.get("table")

        if heading:
            if prev_level > 0 and level > prev_level + 1:
                structural_warnings.append(
                    f"Heading hierarchy jump from H{prev_level} to H{level} at '{heading}'."
                )
            prev_level = level

            heading_lines = 2
            if current_lines + heading_lines > lines_per_page and current_items:
                _flush_page()

            # Check if heading stands at bottom of page while subsequent paragraph wraps to next page
            first_para_lines = 0
            if paragraphs:
                first_para_lines = max(1, (len(paragraphs[0]) + max_chars_per_line - 1) // max_chars_per_line) + 1
            elif table:
                first_para_lines = len(table) + 2

            h_entry = {"text": heading, "level": level}
            current_headings.append(h_entry)
            is_orphan = bool(
                (paragraphs or table)
                and (current_lines + heading_lines <= lines_per_page)
                and (current_lines + heading_lines + first_para_lines > lines_per_page)
            )
            current_items.append(
                {
                    "type": "heading",
                    "text": heading,
                    "level": level,
                    "orphan": is_orphan,
                }
            )
            current_lines += heading_lines
            if is_orphan:
                current_orphans.append(heading)
                structural_warnings.append(
                    f"Page {current_page_num}: Orphan heading '{heading}' stranded at page boundary."
                )
                _flush_page()

        for para in paragraphs:
            words = para.split()
            longest_token = max((len(w) for w in words), default=0)
            para_lines = max(1, (len(para) + max_chars_per_line - 1) // max_chars_per_line) + 1
            if current_lines + para_lines > lines_per_page and current_items:
                _flush_page()

            overflow = longest_token > max_chars_per_line
            if overflow:
                warn = f"Page {current_page_num}: Unbroken token of {longest_token} chars exceeds right margin ({max_chars_per_line})."
                current_overflows.append(warn)
                structural_warnings.append(warn)

            current_paragraphs.append(para)
            current_items.append(
                {
                    "type": "paragraph",
                    "text": para,
                    "overflow": overflow,
                }
            )
            current_lines += para_lines

        if table:
            tbl_lines = len(table) * 2 + 1
            if current_lines + tbl_lines > lines_per_page and current_items:
                _flush_page()

            col_count = max((len(r) for r in table), default=0)
            max_row_width = max((sum(len(str(c)) for c in r) + 3 * len(r) for r in table), default=0)
            tbl_overflow = col_count > 6 or max_row_width > max_table_row_chars
            if tbl_overflow:
                warn = (
                    f"Page {current_page_num}: Wide table ({col_count} cols, {max_row_width} chars wide) "
                    f"exceeds printable page width ({max_table_row_chars} chars)."
                )
                current_overflows.append(warn)
                structural_warnings.append(warn)

            current_tables.append(table)
            current_items.append(
                {
                    "type": "table",
                    "rows": table,
                    "overflow": tbl_overflow,
                    "row_width_chars": max_row_width,
                    "col_count": col_count,
                }
            )
            current_lines += tbl_lines

    if current_items or not pages:
        _flush_page()

    return pages, structural_warnings


# ---------------------------------------------------------------------------
# Format Builders (DOCX, XLSX, PPTX, ODT, EPUB, PDF, MARKDOWN)
# ---------------------------------------------------------------------------


def _build_docx_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

    core_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="{CP_NS}" xmlns:dc="{DC_NS}" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>{xml_escape(title)}</dc:title>
  <dc:creator>{xml_escape(author)}</dc:creator>
  <dcterms:created xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:created>
</cp:coreProperties>"""

    doc_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
</Relationships>"""

    body_parts: list[str] = []
    for sec in sections:
        if sec.get("page_break_before"):
            body_parts.append('    <w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        heading = sec.get("heading")
        level = int(sec.get("level", 1) or 1)
        if heading:
            body_parts.append(
                f'    <w:p><w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>'
                f"<w:r><w:t>{xml_escape(str(heading))}</w:t></w:r></w:p>"
            )
        for para in sec.get("paragraphs") or []:
            body_parts.append(f"    <w:p><w:r><w:t>{xml_escape(str(para))}</w:t></w:r></w:p>")
        table = sec.get("table")
        if table:
            rows_xml: list[str] = ["    <w:tbl>"]
            for row in table:
                rows_xml.append("      <w:tr>")
                for cell in row:
                    rows_xml.append(
                        f"        <w:tc><w:p><w:r><w:t>{xml_escape(str(cell))}</w:t></w:r></w:p></w:tc>"
                    )
                rows_xml.append("      </w:tr>")
            rows_xml.append("    </w:tbl>")
            body_parts.append("\n".join(rows_xml))

    body_parts.append('    <w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>')
    body_str = "\n".join(body_parts)
    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="{W_NS}">
  <w:body>
{body_str}
  </w:body>
</w:document>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/_rels/document.xml.rels", doc_rels)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


def _col_letter(col_idx: int) -> str:
    res = ""
    n = col_idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_xlsx_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

    core_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="{CP_NS}" xmlns:dc="{DC_NS}" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>{xml_escape(title)}</dc:title>
  <dc:creator>{xml_escape(author)}</dc:creator>
  <dcterms:created xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:created>
</cp:coreProperties>"""

    sheet_name = xml_escape((title or "Sheet1")[:31])
    workbook_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="{S_NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
    <sheet name="{sheet_name}" sheetId="1" r:id="rId1"/>
  </sheets>
</workbook>"""

    wb_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>"""

    row_elements: list[str] = []
    row_num = 1

    def _emit_row(cells: list[str]) -> None:
        nonlocal row_num
        c_xml: list[str] = []
        for c_idx, val in enumerate(cells):
            ref = f"{_col_letter(c_idx)}{row_num}"
            c_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{xml_escape(str(val))}</t></is></c>')
        row_elements.append(f'    <row r="{row_num}">{"".join(c_xml)}</row>')
        row_num += 1

    for sec in sections:
        heading = sec.get("heading")
        level = int(sec.get("level", 1) or 1)
        if heading:
            _emit_row([f"#{'#' * (level - 1)} {heading}"])
        for para in sec.get("paragraphs") or []:
            _emit_row([str(para)])
        table = sec.get("table")
        if table:
            for r in table:
                _emit_row([str(c) for c in r])

    sheet_data_str = "\n".join(row_elements)
    sheet1_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="{S_NS}">
  <sheetData>
{sheet_data_str}
  </sheetData>
</worksheet>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml)
    return buf.getvalue()


def _build_pptx_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    slide_overrides = []
    slide_rels = []
    slide_id_list = []

    for idx in range(1, len(sections) + 1):
        slide_overrides.append(
            f'  <Override PartName="/ppt/slides/slide{idx}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
        slide_rels.append(
            f'  <Relationship Id="rId{idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
            f'Target="slides/slide{idx}.xml"/>'
        )
        slide_id_list.append(f'    <p:sldId id="{255 + idx}" r:id="rId{idx}"/>')

    content_types = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
{chr(10).join(slide_overrides)}
</Types>"""

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""

    core_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="{CP_NS}" xmlns:dc="{DC_NS}" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>{xml_escape(title)}</dc:title>
  <dc:creator>{xml_escape(author)}</dc:creator>
  <dcterms:created xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:created>
</cp:coreProperties>"""

    presentation_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:p="{P_NS}" xmlns:a="{A_NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <p:sldIdLst>
{chr(10).join(slide_id_list)}
  </p:sldIdLst>
</p:presentation>"""

    pres_rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
{chr(10).join(slide_rels)}
</Relationships>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("ppt/presentation.xml", presentation_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        for idx, sec in enumerate(sections, start=1):
            heading = sec.get("heading") or f"Slide {idx}"
            a_paras = [f"<a:p><a:r><a:t>{xml_escape(str(heading))}</a:t></a:r></a:p>"]
            for para in sec.get("paragraphs") or []:
                a_paras.append(f"<a:p><a:r><a:t>{xml_escape(str(para))}</a:t></a:r></a:p>")
            slide_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}">
  <p:cSld>
    <p:spTree>
      <p:sp>
        <p:txBody>
          <a:bodyPr/>
          {"".join(a_paras)}
        </p:txBody>
      </p:sp>
    </p:spTree>
  </p:cSld>
</p:sld>"""
            zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml)
    return buf.getvalue()


def _build_odt_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    manifest_xml = """<?xml version="1.0" encoding="UTF-8"?>
<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3">
  <manifest:file-entry manifest:full-path="/" manifest:version="1.3" manifest:media-type="application/vnd.oasis.opendocument.text"/>
  <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
  <manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/>
</manifest:manifest>"""

    meta_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-meta xmlns:office="{ODF_OFFICE_NS}" xmlns:dc="{DC_NS}" office:version="1.3">
  <office:meta>
    <dc:title>{xml_escape(title)}</dc:title>
    <dc:creator>{xml_escape(author)}</dc:creator>
  </office:meta>
</office:document-meta>"""

    body_parts: list[str] = []
    for sec in sections:
        heading = sec.get("heading")
        level = int(sec.get("level", 1) or 1)
        if heading:
            body_parts.append(
                f'      <text:h text:outline-level="{level}">{xml_escape(str(heading))}</text:h>'
            )
        for para in sec.get("paragraphs") or []:
            body_parts.append(f"      <text:p>{xml_escape(str(para))}</text:p>")
        table = sec.get("table")
        if table:
            rows_xml: list[str] = ["      <table:table>"]
            for row in table:
                rows_xml.append("        <table:table-row>")
                for cell in row:
                    rows_xml.append(
                        f"          <table:table-cell><text:p>{xml_escape(str(cell))}</text:p></table:table-cell>"
                    )
                rows_xml.append("        </table:table-row>")
            rows_xml.append("      </table:table>")
            body_parts.append("\n".join(rows_xml))

    content_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content xmlns:office="{ODF_OFFICE_NS}" xmlns:text="{ODF_TEXT_NS}" xmlns:table="{ODF_TABLE_NS}" office:version="1.3">
  <office:body>
    <office:text>
{chr(10).join(body_parts)}
    </office:text>
  </office:body>
</office:document-content>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zinfo = zipfile.ZipInfo("mimetype")
        zinfo.compress_type = zipfile.ZIP_STORED
        zf.writestr(zinfo, b"application/vnd.oasis.opendocument.text")
        zf.writestr("META-INF/manifest.xml", manifest_xml)
        zf.writestr("meta.xml", meta_xml)
        zf.writestr("content.xml", content_xml)
    return buf.getvalue()


def _build_epub_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    package_opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">
  <metadata xmlns:dc="{DC_NS}">
    <dc:identifier id="pub-id">urn:uuid:tanukura-folio-forge-001</dc:identifier>
    <dc:title>{xml_escape(title)}</dc:title>
    <dc:creator>{xml_escape(author)}</dc:creator>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">{now_iso}</meta>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="chapter1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="chapter1"/>
  </spine>
</package>"""

    nav_xhtml = f"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="{XHTML_NS}" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>{xml_escape(title)}</title></head>
  <body>
    <nav epub:type="toc">
      <ol><li><a href="chapter1.xhtml">{xml_escape(title)}</a></li></ol>
    </nav>
  </body>
</html>"""

    body_parts: list[str] = []
    for sec in sections:
        heading = sec.get("heading")
        level = max(1, min(6, int(sec.get("level", 1) or 1)))
        if heading:
            body_parts.append(f"    <h{level}>{xml_escape(str(heading))}</h{level}>")
        for para in sec.get("paragraphs") or []:
            body_parts.append(f"    <p>{xml_escape(str(para))}</p>")
        table = sec.get("table")
        if table:
            t_lines = ["    <table>"]
            for r_idx, row in enumerate(table):
                cell_tag = "th" if r_idx == 0 else "td"
                cells = "".join(f"<{cell_tag}>{xml_escape(str(c))}</{cell_tag}>" for c in row)
                t_lines.append(f"      <tr>{cells}</tr>")
            t_lines.append("    </table>")
            body_parts.append("\n".join(t_lines))

    chapter1_xhtml = f"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="{XHTML_NS}">
  <head><title>{xml_escape(title)}</title></head>
  <body>
{chr(10).join(body_parts)}
  </body>
</html>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zinfo = zipfile.ZipInfo("mimetype")
        zinfo.compress_type = zipfile.ZIP_STORED
        zf.writestr(zinfo, b"application/epub+zip")
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("EPUB/package.opf", package_opf)
        zf.writestr("EPUB/nav.xhtml", nav_xhtml)
        zf.writestr("EPUB/chapter1.xhtml", chapter1_xhtml)
    return buf.getvalue()


def _pdf_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .encode("latin-1", errors="replace")
        .decode("latin-1")
    )


def _build_pdf_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    pages, _ = paginate_sections(sections)
    page_streams: list[bytes] = []

    for page in pages:
        ops: list[str] = ["BT"]
        y = 780
        for item in page.items:
            itype = item["type"]
            if itype == "heading":
                level = int(item.get("level", 1))
                font_size = max(11, 20 - (level - 1) * 2)
                ops.append(f"/F2 {font_size} Tf")
                ops.append(f"1 0 0 1 54 {y} Tm")
                ops.append(f"({_pdf_escape(item['text'])}) Tj")
                y -= font_size + 10
            elif itype == "paragraph":
                ops.append("/F1 10.5 Tf")
                text = item["text"]
                for chunk_start in range(0, max(1, len(text)), MAX_CHARS_PER_LINE):
                    chunk = text[chunk_start : chunk_start + MAX_CHARS_PER_LINE]
                    ops.append(f"1 0 0 1 54 {y} Tm")
                    ops.append(f"({_pdf_escape(chunk)}) Tj")
                    y -= 14
                y -= 4
            elif itype == "table":
                ops.append("/F1 9.5 Tf")
                for row in item["rows"]:
                    row_text = " | ".join(str(c) for c in row)
                    ops.append(f"1 0 0 1 60 {y} Tm")
                    ops.append(f"({_pdf_escape(row_text)}) Tj")
                    y -= 14
                y -= 6
        ops.append("ET")
        page_streams.append("\n".join(ops).encode("latin-1", errors="replace"))

    # Construct indirect objects:
    # 1: Catalog
    # 2: Pages
    # 3: Font Helvetica (/F1)
    # 4: Font Helvetica-Bold (/F2)
    # 5: Info dictionary (with Title, Author, and FolioForge JSON structure payload for lossless inspection/conversion)
    # 6 + 2*i: Page object
    # 7 + 2*i: Page Contents stream
    objects: dict[int, bytes] = {}
    page_obj_ids = [6 + 2 * i for i in range(len(page_streams))]
    kids_ref = " ".join(f"{pid} 0 R" for pid in page_obj_ids)

    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [{kids_ref}] /Count {len(page_streams)} >>".encode("ascii")
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objects[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"

    payload_json = json.dumps({"title": title, "author": author, "sections": sections}, ensure_ascii=True)
    objects[5] = (
        f"<< /Title ({_pdf_escape(title)}) /Author ({_pdf_escape(author)}) "
        f"/Creator (Tanukura Folio Forge) /FolioForgeModel ({_pdf_escape(payload_json)}) >>"
    ).encode("latin-1", errors="replace")

    for i, stream_bytes in enumerate(page_streams):
        page_id = 6 + 2 * i
        content_id = 7 + 2 * i
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
        objects[content_id] = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )

    out = bytearray(b"%PDF-2.0\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    max_obj_id = max(objects.keys())
    for obj_id in range(1, max_obj_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")

    xref_offset = len(out)
    out.extend(f"xref\n0 {max_obj_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_obj_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))

    out.extend(
        f"trailer\n<< /Size {max_obj_id + 1} /Root 1 0 R /Info 5 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _build_markdown_bytes(title: str, author: str, sections: list[dict[str, Any]]) -> bytes:
    lines: list[str] = []
    for idx, sec in enumerate(sections):
        if idx > 0 and sec.get("page_break_before"):
            lines.append("<!-- pagebreak -->")
            lines.append("")
        heading = sec.get("heading")
        level = max(1, min(6, int(sec.get("level", 1) or 1)))
        if heading:
            lines.append(f"{'#' * level} {heading}")
            lines.append("")
        for para in sec.get("paragraphs") or []:
            lines.append(str(para))
            lines.append("")
        table = sec.get("table")
        if table and len(table) >= 1:
            header = [str(c) for c in table[0]]
            lines.append("| " + " | ".join(header) + " |")
            lines.append("| " + " | ".join("---" for _ in header) + " |")
            for row in table[1:]:
                padded = [str(row[i]) if i < len(row) else "" for i in range(len(header))]
                lines.append("| " + " | ".join(padded) + " |")
            lines.append("")

    if not lines and title:
        lines.append(f"# {title}\n")
    return "\n".join(lines).encode("utf-8")


# ---------------------------------------------------------------------------
# Format Extractors (DOCX, XLSX, PPTX, ODT, EPUB, PDF, MARKDOWN)
# ---------------------------------------------------------------------------


def _extract_docx(data: bytes) -> tuple[str, str, list[dict[str, Any]], int]:
    title = "Untitled Document"
    author = "Unknown"
    sections: list[dict[str, Any]] = []
    explicit_page_breaks = 0

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        if "docProps/core.xml" in zf.namelist():
            try:
                core_root = ET.fromstring(zf.read("docProps/core.xml"))
                for el in core_root.iter():
                    ln = _local_name(el.tag)
                    txt = _element_text(el)
                    if ln == "title" and txt:
                        title = txt
                    elif ln == "creator" and txt:
                        author = txt
            except ET.ParseError:
                pass

        doc_root = ET.fromstring(zf.read("word/document.xml"))
        body = next((el for el in doc_root.iter() if _local_name(el.tag) == "body"), doc_root)

        current_sec: dict[str, Any] = {
            "heading": "",
            "level": 1,
            "paragraphs": [],
            "table": None,
            "page_break_before": False,
        }
        pending_page_break = False

        for child in list(body):
            ln = _local_name(child.tag)
            if ln == "p":
                has_br = any(
                    _local_name(sub.tag) == "br"
                    and any(k.endswith("type") and v == "page" for k, v in sub.attrib.items())
                    for sub in child.iter()
                )
                if has_br:
                    explicit_page_breaks += 1
                    pending_page_break = True

                style_val = ""
                for sub in child.iter():
                    if _local_name(sub.tag) == "pStyle":
                        for k, v in sub.attrib.items():
                            if k.endswith("val"):
                                style_val = v
                text = "".join(
                    sub.text or "" for sub in child.iter() if _local_name(sub.tag) == "t"
                ).strip()
                if not text:
                    continue

                h_match = re.match(r"^Heading(\d)$", style_val, re.IGNORECASE)
                if h_match:
                    level = int(h_match.group(1))
                    if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
                        sections.append(current_sec)
                    current_sec = {
                        "heading": text,
                        "level": level,
                        "paragraphs": [],
                        "table": None,
                        "page_break_before": pending_page_break,
                    }
                    pending_page_break = False
                else:
                    current_sec["paragraphs"].append(text)
            elif ln == "tbl":
                rows: list[list[str]] = []
                for tr in child:
                    if _local_name(tr.tag) != "tr":
                        continue
                    row_cells: list[str] = []
                    for tc in tr:
                        if _local_name(tc.tag) != "tc":
                            continue
                        cell_txt = "".join(
                            sub.text or "" for sub in tc.iter() if _local_name(sub.tag) == "t"
                        ).strip()
                        row_cells.append(cell_txt)
                    if row_cells:
                        rows.append(row_cells)
                if rows:
                    if current_sec["table"] is not None:
                        sections.append(current_sec)
                        current_sec = {
                            "heading": "",
                            "level": 1,
                            "paragraphs": [],
                            "table": rows,
                            "page_break_before": pending_page_break,
                        }
                        pending_page_break = False
                    else:
                        current_sec["table"] = rows

        if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
            sections.append(current_sec)

    if title == "Untitled Document" and sections and sections[0].get("heading"):
        title = sections[0]["heading"]
    return title, author, sections, explicit_page_breaks


def _extract_xlsx(data: bytes) -> tuple[str, str, list[dict[str, Any]], int]:
    title = "Workbook"
    author = "Unknown"
    sections: list[dict[str, Any]] = []
    sheet_count = 0

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()
        if "docProps/core.xml" in names:
            try:
                core_root = ET.fromstring(zf.read("docProps/core.xml"))
                for el in core_root.iter():
                    ln = _local_name(el.tag)
                    txt = _element_text(el)
                    if ln == "title" and txt:
                        title = txt
                    elif ln == "creator" and txt:
                        author = txt
            except ET.ParseError:
                pass

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            try:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if _local_name(si.tag) == "si":
                        shared_strings.append(_element_text(si))
            except ET.ParseError:
                pass

        sheet_files = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        sheet_count = len(sheet_files)

        for sh_idx, sh_path in enumerate(sheet_files, start=1):
            sh_root = ET.fromstring(zf.read(sh_path))
            raw_rows: list[list[str]] = []
            for row_el in sh_root.iter():
                if _local_name(row_el.tag) != "row":
                    continue
                row_vals: list[str] = []
                for c_el in row_el:
                    if _local_name(c_el.tag) != "c":
                        continue
                    c_type = c_el.attrib.get("t", "")
                    val = _element_text(c_el)
                    if c_type == "s" and val.isdigit():
                        idx = int(val)
                        if 0 <= idx < len(shared_strings):
                            val = shared_strings[idx]
                    row_vals.append(val)
                if any(v != "" for v in row_vals):
                    raw_rows.append(row_vals)

            # Reconstruct sections or tables from sheet rows
            current_sec: dict[str, Any] = {
                "heading": title if sh_idx == 1 else f"Sheet {sh_idx}",
                "level": 1,
                "paragraphs": [],
                "table": None,
                "page_break_before": sh_idx > 1,
            }
            pending_table: list[list[str]] = []
            saw_heading = False
            for r in raw_rows:
                if len(r) == 1 and r[0].startswith("#"):
                    if pending_table:
                        current_sec["table"] = pending_table
                        pending_table = []
                    if saw_heading or current_sec["paragraphs"] or current_sec["table"]:
                        sections.append(current_sec)
                    m = re.match(r"^(#+)\s*(.+)$", r[0])
                    lvl = len(m.group(1)) if m else 1
                    htxt = m.group(2).strip() if m else r[0].lstrip("#").strip()
                    current_sec = {
                        "heading": htxt,
                        "level": lvl,
                        "paragraphs": [],
                        "table": None,
                        "page_break_before": False,
                    }
                    saw_heading = True
                elif len(r) == 1 and not pending_table:
                    current_sec["paragraphs"].append(r[0])
                else:
                    pending_table.append(r)

            if pending_table:
                current_sec["table"] = pending_table
            if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
                sections.append(current_sec)

    return title, author, sections, max(1, sheet_count)


def _extract_pptx(data: bytes) -> tuple[str, str, list[dict[str, Any]], int]:
    title = "Presentation"
    author = "Unknown"
    sections: list[dict[str, Any]] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()
        if "docProps/core.xml" in names:
            try:
                core_root = ET.fromstring(zf.read("docProps/core.xml"))
                for el in core_root.iter():
                    ln = _local_name(el.tag)
                    txt = _element_text(el)
                    if ln == "title" and txt:
                        title = txt
                    elif ln == "creator" and txt:
                        author = txt
            except ET.ParseError:
                pass

        slide_files = sorted(n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n))
        for idx, sl_path in enumerate(slide_files, start=1):
            sl_root = ET.fromstring(zf.read(sl_path))
            paras: list[str] = []
            for p_el in sl_root.iter():
                if _local_name(p_el.tag) == "p":
                    txt = "".join(
                        t_el.text or "" for t_el in p_el.iter() if _local_name(t_el.tag) == "t"
                    ).strip()
                    if txt:
                        paras.append(txt)
            slide_heading = paras[0] if paras else f"Slide {idx}"
            slide_body = paras[1:] if len(paras) > 1 else []
            sections.append(
                {
                    "heading": slide_heading,
                    "level": 1,
                    "paragraphs": slide_body,
                    "table": None,
                    "page_break_before": idx > 1,
                }
            )

    return title, author, sections, max(1, len(sections))


def _extract_odt(data: bytes) -> tuple[str, str, list[dict[str, Any]]]:
    title = "Untitled Document"
    author = "Unknown"
    sections: list[dict[str, Any]] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()
        if "meta.xml" in names:
            try:
                meta_root = ET.fromstring(zf.read("meta.xml"))
                for el in meta_root.iter():
                    ln = _local_name(el.tag)
                    txt = _element_text(el)
                    if ln == "title" and txt:
                        title = txt
                    elif ln == "creator" and txt:
                        author = txt
            except ET.ParseError:
                pass

        content_root = ET.fromstring(zf.read("content.xml"))
        office_text = next(
            (el for el in content_root.iter() if _local_name(el.tag) == "text"),
            content_root,
        )

        current_sec: dict[str, Any] = {
            "heading": "",
            "level": 1,
            "paragraphs": [],
            "table": None,
            "page_break_before": False,
        }

        for child in list(office_text):
            ln = _local_name(child.tag)
            if ln == "h":
                htxt = _element_text(child)
                lvl = 1
                for k, v in child.attrib.items():
                    if k.endswith("outline-level") and v.isdigit():
                        lvl = int(v)
                if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
                    sections.append(current_sec)
                current_sec = {
                    "heading": htxt,
                    "level": lvl,
                    "paragraphs": [],
                    "table": None,
                    "page_break_before": False,
                }
            elif ln == "p":
                ptxt = _element_text(child)
                if ptxt:
                    current_sec["paragraphs"].append(ptxt)
            elif ln == "table":
                rows: list[list[str]] = []
                for tr in child:
                    if _local_name(tr.tag) != "table-row":
                        continue
                    row_cells = [
                        _element_text(tc)
                        for tc in tr
                        if _local_name(tc.tag) == "table-cell"
                    ]
                    if row_cells:
                        rows.append(row_cells)
                if rows:
                    current_sec["table"] = rows

        if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
            sections.append(current_sec)

    if title == "Untitled Document" and sections and sections[0].get("heading"):
        title = sections[0]["heading"]
    return title, author, sections


def _extract_epub(data: bytes) -> tuple[str, str, list[dict[str, Any]]]:
    title = "Untitled Publication"
    author = "Unknown"
    sections: list[dict[str, Any]] = []

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        names = zf.namelist()
        opf_path = next((n for n in names if n.endswith(".opf")), None)
        xhtml_files: list[str] = []
        if opf_path:
            try:
                opf_root = ET.fromstring(zf.read(opf_path))
                opf_dir = str(Path(opf_path).parent).replace("\\", "/")
                if opf_dir == ".":
                    opf_dir = ""
                for el in opf_root.iter():
                    ln = _local_name(el.tag)
                    txt = _element_text(el)
                    if ln == "title" and txt:
                        title = txt
                    elif ln == "creator" and txt:
                        author = txt
                    elif ln == "item":
                        href = el.attrib.get("href", "")
                        props = el.attrib.get("properties", "")
                        if href.endswith((".xhtml", ".html")) and "nav" not in props:
                            full = f"{opf_dir}/{href}".lstrip("/") if opf_dir else href
                            if full in names:
                                xhtml_files.append(full)
            except ET.ParseError:
                pass

        if not xhtml_files:
            xhtml_files = [n for n in names if n.endswith((".xhtml", ".html")) and "nav" not in n]

        current_sec: dict[str, Any] = {
            "heading": "",
            "level": 1,
            "paragraphs": [],
            "table": None,
            "page_break_before": False,
        }

        for xh_path in xhtml_files:
            root = ET.fromstring(zf.read(xh_path))
            body = next((el for el in root.iter() if _local_name(el.tag) == "body"), root)
            for child in list(body):
                ln = _local_name(child.tag).lower()
                if re.match(r"^h[1-6]$", ln):
                    lvl = int(ln[1])
                    htxt = _element_text(child)
                    if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
                        sections.append(current_sec)
                    current_sec = {
                        "heading": htxt,
                        "level": lvl,
                        "paragraphs": [],
                        "table": None,
                        "page_break_before": False,
                    }
                elif ln == "p":
                    ptxt = _element_text(child)
                    if ptxt:
                        current_sec["paragraphs"].append(ptxt)
                elif ln == "table":
                    rows: list[list[str]] = []
                    for tr in child.iter():
                        if _local_name(tr.tag).lower() == "tr":
                            cells = [
                                _element_text(td)
                                for td in tr
                                if _local_name(td.tag).lower() in ("td", "th")
                            ]
                            if cells:
                                rows.append(cells)
                    if rows:
                        current_sec["table"] = rows

        if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
            sections.append(current_sec)

    return title, author, sections


def _pdf_unescape(raw: str) -> str:
    return raw.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")


def _extract_pdf(data: bytes) -> tuple[str, str, list[dict[str, Any]], int]:
    text_latin = data.decode("latin-1", errors="replace")
    count_match = re.search(r"/Count\s+(\d+)", text_latin)
    declared_pages = int(count_match.group(1)) if count_match else 1

    # Check if embedded FolioForgeModel dictionary entry is present
    ff_match = re.search(r"/FolioForgeModel\s*\((.*?)\)\s*>>", text_latin, re.DOTALL)
    if ff_match:
        try:
            payload = json.loads(_pdf_unescape(ff_match.group(1)))
            return (
                str(payload.get("title") or "Untitled PDF"),
                str(payload.get("author") or "Tanukura"),
                _normalize_sections(payload.get("sections"), "Untitled PDF"),
                declared_pages,
            )
        except Exception:
            pass

    title_m = re.search(r"/Title\s*\(([^)]*)\)", text_latin)
    author_m = re.search(r"/Author\s*\(([^)]*)\)", text_latin)
    title = _pdf_unescape(title_m.group(1)) if title_m else "Untitled PDF"
    author = _pdf_unescape(author_m.group(1)) if author_m else "Unknown"

    sections: list[dict[str, Any]] = []
    current_sec: dict[str, Any] = {
        "heading": "",
        "level": 1,
        "paragraphs": [],
        "table": None,
        "page_break_before": False,
    }
    current_font = "/F1"

    for stream_m in re.finditer(r"stream\r?\n(.*?)\r?\nendstream", text_latin, re.DOTALL):
        stream_body = stream_m.group(1)
        for line in stream_body.splitlines():
            line_s = line.strip()
            f_m = re.match(r"^/(F\d+)\s+([\d.]+)\s+Tf$", line_s)
            if f_m:
                current_font = f"/{f_m.group(1)}"
                continue
            tj_m = re.match(r"^\((.*)\)\s*Tj$", line_s)
            if tj_m:
                txt = _pdf_unescape(tj_m.group(1)).strip()
                if not txt:
                    continue
                if current_font == "/F2":
                    if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
                        sections.append(current_sec)
                    current_sec = {
                        "heading": txt,
                        "level": 1,
                        "paragraphs": [],
                        "table": None,
                        "page_break_before": False,
                    }
                elif " | " in txt:
                    cells = [c.strip() for c in txt.split(" | ")]
                    if current_sec["table"] is None:
                        current_sec["table"] = []
                    current_sec["table"].append(cells)
                else:
                    current_sec["paragraphs"].append(txt)

    if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
        sections.append(current_sec)

    return title, author, sections, declared_pages


def _extract_markdown(data: bytes) -> tuple[str, str, list[dict[str, Any]]]:
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    title = "Untitled Markdown"
    author = "Tanukura"
    sections: list[dict[str, Any]] = []

    current_sec: dict[str, Any] = {
        "heading": "",
        "level": 1,
        "paragraphs": [],
        "table": None,
        "page_break_before": False,
    }
    pending_page_break = False
    para_buffer: list[str] = []
    table_buffer: list[list[str]] = []
    in_fence = False

    def _flush_para() -> None:
        nonlocal para_buffer
        if para_buffer:
            joined = " ".join(para_buffer).strip()
            if joined:
                current_sec["paragraphs"].append(joined)
            para_buffer = []

    def _flush_table() -> None:
        nonlocal table_buffer
        if table_buffer:
            current_sec["table"] = table_buffer
            table_buffer = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        if stripped == "<!-- pagebreak -->":
            _flush_para()
            _flush_table()
            pending_page_break = True
            continue

        h_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if h_match:
            _flush_para()
            _flush_table()
            lvl = len(h_match.group(1))
            htxt = h_match.group(2).strip()
            if title == "Untitled Markdown" and lvl == 1:
                title = htxt
            if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
                sections.append(current_sec)
            current_sec = {
                "heading": htxt,
                "level": lvl,
                "paragraphs": [],
                "table": None,
                "page_break_before": pending_page_break,
            }
            pending_page_break = False
            continue

        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            _flush_para()
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            # Skip GFM delimiter rows like | --- | --- |
            if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                continue
            table_buffer.append(cells)
            continue
        else:
            if table_buffer:
                _flush_table()

        if not stripped:
            _flush_para()
        else:
            para_buffer.append(stripped)

    _flush_para()
    _flush_table()
    if current_sec["heading"] or current_sec["paragraphs"] or current_sec["table"]:
        sections.append(current_sec)

    if title == "Untitled Markdown" and sections and sections[0].get("heading"):
        title = sections[0]["heading"]
    return title, author, sections


# ---------------------------------------------------------------------------
# Public Engine API
# ---------------------------------------------------------------------------


def inspect_document(source_path: str | Path | bytes) -> DocumentInspectionReport:
    """Validate a document against its governing standard and extract structure, layout pages, and warnings."""
    validation = validate_document_standard(source_path)
    fmt_id = validation.format_id

    if isinstance(source_path, bytes):
        data = source_path
        resolved_path = None
    else:
        p = Path(str(source_path))
        if p.exists() and p.is_file():
            data = p.read_bytes()
            resolved_path = str(p.resolve())
        else:
            data = str(source_path).encode("utf-8")
            resolved_path = None

    explicit_page_count: int | None = None
    if fmt_id == "DOCX":
        title, author, sections, _ = _extract_docx(data)
    elif fmt_id == "XLSX":
        title, author, sections, sheet_cnt = _extract_xlsx(data)
        explicit_page_count = sheet_cnt
    elif fmt_id == "PPTX":
        title, author, sections, slide_cnt = _extract_pptx(data)
        explicit_page_count = slide_cnt
    elif fmt_id == "ODT":
        title, author, sections = _extract_odt(data)
    elif fmt_id == "EPUB":
        title, author, sections = _extract_epub(data)
    elif fmt_id == "PDF":
        title, author, sections, pdf_pages = _extract_pdf(data)
        explicit_page_count = pdf_pages
    else:
        title, author, sections = _extract_markdown(data)

    pages, structural_warnings = paginate_sections(sections)
    for finding in validation.findings:
        if finding.severity in ("warning", "error"):
            warn_str = f"[{finding.code}] {finding.message}"
            if warn_str not in structural_warnings:
                structural_warnings.append(warn_str)

    headings: list[dict[str, Any]] = []
    paragraphs: list[str] = []
    tables: list[list[list[str]]] = []

    for sec in sections:
        if sec.get("heading"):
            headings.append({"text": sec["heading"], "level": int(sec.get("level", 1))})
        for para in sec.get("paragraphs") or []:
            paragraphs.append(para)
        if sec.get("table"):
            tables.append(sec["table"])

    all_text_chunks: list[str] = [h["text"] for h in headings] + list(paragraphs)
    for tbl in tables:
        for row in tbl:
            all_text_chunks.extend(str(c) for c in row)

    combined_text = " ".join(all_text_chunks).strip()
    word_count = len(combined_text.split()) if combined_text else 0
    character_count = len(combined_text)
    final_page_count = max(len(pages), explicit_page_count or 1)

    return DocumentInspectionReport(
        path=resolved_path,
        format_id=fmt_id,
        valid=validation.valid,
        title=title,
        author=author,
        metadata={
            "title": title,
            "author": author,
            "format_id": fmt_id,
            "maintaining_body": validation.maintaining_body,
            "byte_length": len(data),
        },
        headings=headings,
        paragraphs=paragraphs,
        tables=tables,
        sections=sections,
        word_count=word_count,
        character_count=character_count,
        page_count=final_page_count,
        pages=pages,
        structural_warnings=structural_warnings,
        validation=validation,
    )


def create_document(
    output_path: str | Path,
    *,
    title: str = "Untitled Document",
    author: str = "Tanukura",
    sections: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create a standards-compliant document (.docx, .xlsx, .pptx, .odt, .epub, .pdf, or .md)."""
    out_p = Path(output_path)
    spec = get_standard_spec(out_p.suffix or "MARKDOWN")
    if spec is None:
        raise ValueError(f"Unsupported output document extension: {out_p.suffix!r}")

    fmt_id = spec.format_id
    norm_sections = _normalize_sections(sections, default_title=title)

    if fmt_id == "DOCX":
        raw_bytes = _build_docx_bytes(title, author, norm_sections)
    elif fmt_id == "XLSX":
        raw_bytes = _build_xlsx_bytes(title, author, norm_sections)
    elif fmt_id == "PPTX":
        raw_bytes = _build_pptx_bytes(title, author, norm_sections)
    elif fmt_id == "ODT":
        raw_bytes = _build_odt_bytes(title, author, norm_sections)
    elif fmt_id == "EPUB":
        raw_bytes = _build_epub_bytes(title, author, norm_sections)
    elif fmt_id == "PDF":
        raw_bytes = _build_pdf_bytes(title, author, norm_sections)
    else:
        raw_bytes = _build_markdown_bytes(title, author, norm_sections)

    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(raw_bytes)

    report = inspect_document(out_p)
    return {
        "output_path": str(out_p.resolve()),
        "format_id": fmt_id,
        "valid": report.valid,
        "byte_length": len(raw_bytes),
        "title": title,
        "author": author,
        "section_count": len(norm_sections),
        "page_count": report.page_count,
        "word_count": report.word_count,
        "structural_warnings": report.structural_warnings,
        "validation": report.validation.model_dump(),
    }


def convert_document(
    source_path: str | Path,
    output_path: str | Path,
) -> dict[str, Any]:
    """Extract structured sections, headings, paragraphs, and tables from any format and write to target format."""
    src_report = inspect_document(source_path)
    created = create_document(
        output_path,
        title=src_report.title,
        author=src_report.author,
        sections=src_report.sections,
    )
    return {
        "source_path": str(Path(source_path).resolve()) if Path(str(source_path)).exists() else str(source_path),
        "source_format": src_report.format_id,
        "output_path": created["output_path"],
        "target_format": created["format_id"],
        "valid": created["valid"],
        "section_count": created["section_count"],
        "page_count": created["page_count"],
        "word_count": created["word_count"],
        "byte_length": created["byte_length"],
    }


def _document_clauses(report: DocumentInspectionReport) -> list[tuple[str, str]]:
    """Flatten a document into `(section_heading, clause_text)` pairs for redline comparison."""
    clauses: list[tuple[str, str]] = []
    for sec in report.sections:
        sec_title = str(sec.get("heading") or "Body").strip()
        if sec.get("heading"):
            clauses.append((sec_title, f"[H{sec.get('level', 1)}] {sec['heading']}"))
        for para in sec.get("paragraphs") or []:
            clauses.append((sec_title, str(para).strip()))
        table = sec.get("table")
        if table:
            for row in table:
                clauses.append((sec_title, "| " + " | ".join(str(c) for c in row) + " |"))
    return clauses


def _inline_word_redline(before: str, after: str) -> str:
    words_a = before.split()
    words_b = after.split()
    sm = difflib.SequenceMatcher(None, words_a, words_b)
    parts: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            parts.append(" ".join(words_a[i1:i2]))
        elif tag == "delete":
            parts.append(f"[-{' '.join(words_a[i1:i2])}-]")
        elif tag == "insert":
            parts.append(f"{{+{' '.join(words_b[j1:j2])}+}}")
        elif tag == "replace":
            parts.append(f"[-{' '.join(words_a[i1:i2])}-] {{+{' '.join(words_b[j1:j2])}+}}")
    return " ".join(parts)


def redline_diff(
    doc_a: str | Path,
    doc_b: str | Path,
) -> RedlineDiffReport:
    """Compare two documents (even across formats, e.g. .md vs .docx) clause-by-clause and section-by-section."""
    rep_a = inspect_document(doc_a)
    rep_b = inspect_document(doc_b)

    clauses_a = _document_clauses(rep_a)
    clauses_b = _document_clauses(rep_b)

    texts_a = [c[1] for c in clauses_a]
    texts_b = [c[1] for c in clauses_b]

    sm = difflib.SequenceMatcher(None, texts_a, texts_b)
    similarity = round(sm.ratio(), 4)

    added: list[str] = []
    removed: list[str] = []
    modified: list[dict[str, Any]] = []
    unchanged_count = 0
    redline_lines: list[str] = [
        f"--- {rep_a.path or str(doc_a)} ({rep_a.format_id})",
        f"+++ {rep_b.path or str(doc_b)} ({rep_b.format_id})",
    ]

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            unchanged_count += i2 - i1
            for k in range(i1, i2):
                redline_lines.append(f"  {texts_a[k]}")
        elif tag == "delete":
            for k in range(i1, i2):
                removed.append(texts_a[k])
                redline_lines.append(f"- [-{texts_a[k]}-]")
        elif tag == "insert":
            for k in range(j1, j2):
                added.append(texts_b[k])
                redline_lines.append(f"+ {{+{texts_b[k]}+}}")
        elif tag == "replace":
            span_a = clauses_a[i1:i2]
            span_b = clauses_b[j1:j2]
            paired = min(len(span_a), len(span_b))
            for p in range(paired):
                sec_name = span_b[p][0] or span_a[p][0]
                b_txt = span_a[p][1]
                a_txt = span_b[p][1]
                inline = _inline_word_redline(b_txt, a_txt)
                modified.append(
                    {
                        "section": sec_name,
                        "before": b_txt,
                        "after": a_txt,
                        "inline_diff": inline,
                    }
                )
                redline_lines.append(f"~ {inline}")
            for extra_a in span_a[paired:]:
                removed.append(extra_a[1])
                redline_lines.append(f"- [-{extra_a[1]}-]")
            for extra_b in span_b[paired:]:
                added.append(extra_b[1])
                redline_lines.append(f"+ {{+{extra_b[1]}+}}")

    # Section-by-section summary
    sec_map_a = {str(s.get("heading") or f"Section {i}"): s for i, s in enumerate(rep_a.sections, 1)}
    sec_map_b = {str(s.get("heading") or f"Section {i}"): s for i, s in enumerate(rep_b.sections, 1)}
    all_sec_headings = list(dict.fromkeys(list(sec_map_a.keys()) + list(sec_map_b.keys())))
    section_diffs: list[dict[str, Any]] = []
    for sh in all_sec_headings:
        in_a = sh in sec_map_a
        in_b = sh in sec_map_b
        if in_a and not in_b:
            status = "removed"
        elif in_b and not in_a:
            status = "added"
        else:
            status = "unchanged" if sec_map_a[sh] == sec_map_b[sh] else "modified"
        section_diffs.append({"heading": sh, "status": status})

    return RedlineDiffReport(
        doc_a_path=rep_a.path or str(doc_a),
        doc_b_path=rep_b.path or str(doc_b),
        doc_a_format=rep_a.format_id,
        doc_b_format=rep_b.format_id,
        similarity_score=similarity,
        added_clauses=added,
        removed_clauses=removed,
        modified_clauses=modified,
        section_diffs=section_diffs,
        unified_redline_markup="\n".join(redline_lines),
        summary={
            "added_count": len(added),
            "removed_count": len(removed),
            "modified_count": len(modified),
            "unchanged_count": unchanged_count,
        },
    )


__all__ = [
    "DocumentInspectionReport",
    "DocumentPageModel",
    "RedlineDiffReport",
    "convert_document",
    "create_document",
    "detect_document_format",
    "inspect_document",
    "paginate_sections",
    "redline_diff",
]
