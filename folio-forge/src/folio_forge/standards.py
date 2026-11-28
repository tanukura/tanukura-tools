"""Standards-governed document format registry and binary/structural compliance validator.

Maps every supported document format (PDF, DOCX, XLSX, PPTX, ODT, EPUB, MARKDOWN) to the
official organizing body that created and/or maintains its specification (ISO/IEC, ECMA,
OASIS, W3C, IETF) and enforces specification-level checks on headers, ZIP Open Packaging
Conventions (OPC), XML schemas/namespaces, uncompressed mimetype entries, cross-reference
tables, and Markdown structural integrity.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from pydantic import BaseModel, ConfigDict, Field


class DocumentStandardSpec(BaseModel):
    """Authoritative specification metadata from the organizing/maintaining standards body."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    format_id: str
    name: str
    mime_types: tuple[str, ...]
    extensions: tuple[str, ...]
    category: str
    creating_body: str
    maintaining_body: str
    standard_ids: tuple[str, ...]
    spec_url: str
    container_type: str
    structural_rules: tuple[str, ...] = Field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format_id": self.format_id,
            "name": self.name,
            "mime_types": list(self.mime_types),
            "extensions": list(self.extensions),
            "category": self.category,
            "creating_body": self.creating_body,
            "maintaining_body": self.maintaining_body,
            "standard_ids": list(self.standard_ids),
            "spec_url": self.spec_url,
            "container_type": self.container_type,
            "structural_rules": list(self.structural_rules),
        }


class DocumentFinding(BaseModel):
    """Single compliance finding referencing the governing document standard clause."""

    model_config = ConfigDict(extra="forbid")

    severity: str = Field(description="error | warning | info")
    code: str
    clause: str
    message: str


class DocumentValidationReport(BaseModel):
    """Result of validating a document file or byte buffer against its governing standard."""

    model_config = ConfigDict(extra="forbid")

    format_id: str
    standard_name: str
    maintaining_body: str
    standard_ids: list[str]
    valid: bool
    byte_length: int
    detected_by: str
    structure_summary: dict[str, Any] = Field(default_factory=dict)
    findings: list[DocumentFinding] = Field(default_factory=list)


DOCUMENT_STANDARDS_REGISTRY: dict[str, DocumentStandardSpec] = {
    "PDF": DocumentStandardSpec(
        format_id="PDF",
        name="Portable Document Format (PDF 2.0 / PDF/A)",
        mime_types=("application/pdf",),
        extensions=(".pdf",),
        category="page_description",
        creating_body="Adobe Inc. & ISO TC 171/SC 2",
        maintaining_body="ISO TC 171/SC 2 & PDF Association",
        standard_ids=(
            "ISO 32000-2:2020 (PDF 2.0)",
            "ISO 32000-1:2008 (PDF 1.7)",
            "ISO 19005-1/2/3/4 (PDF/A)",
        ),
        spec_url="https://www.iso.org/standard/75839.html",
        container_type="PDF Binary Object Stream",
        structural_rules=(
            "Header must start with '%PDF-1.x' or '%PDF-2.0' within first 1024 bytes (ISO 32000-2 Sec 7.5.2)",
            "Root dictionary must declare '/Type /Catalog' referencing '/Pages' (ISO 32000-2 Sec 7.7.2)",
            "Page tree root must declare '/Type /Pages' and integer '/Count' (ISO 32000-2 Sec 7.7.3)",
            "Cross-reference table 'xref' or cross-reference stream must index indirect objects (ISO 32000-2 Sec 7.5.4)",
            "File trailer must end with '%%EOF' marker (ISO 32000-2 Sec 7.5.5)",
        ),
    ),
    "DOCX": DocumentStandardSpec(
        format_id="DOCX",
        name="Office Open XML WordprocessingML Document",
        mime_types=("application/vnd.openxmlformats-officedocument.wordprocessingml.document",),
        extensions=(".docx",),
        category="word_processing",
        creating_body="ECMA International TC45 & ISO/IEC JTC 1/SC 34",
        maintaining_body="ISO/IEC JTC 1/SC 34 / WG 4",
        standard_ids=(
            "ISO/IEC 29500-1:2016 (WordprocessingML)",
            "ISO/IEC 29500-2:2021 (Open Packaging Conventions)",
            "ECMA-376 (5th Edition)",
        ),
        spec_url="https://www.iso.org/standard/71691.html",
        container_type="ZIP Open Packaging Conventions (OPC)",
        structural_rules=(
            "Valid PKZIP archive container per ISO/IEC 29500-2 (OPC)",
            "Root '[Content_Types].xml' stream declaring content type overrides/defaults",
            "Package relationship stream '_rels/.rels' linking to main officeDocument part",
            "Well-formed W3C XML 1.0 'word/document.xml' with root namespace 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'",
        ),
    ),
    "XLSX": DocumentStandardSpec(
        format_id="XLSX",
        name="Office Open XML SpreadsheetML Workbook",
        mime_types=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
        extensions=(".xlsx",),
        category="spreadsheet",
        creating_body="ECMA International TC45 & ISO/IEC JTC 1/SC 34",
        maintaining_body="ISO/IEC JTC 1/SC 34 / WG 4",
        standard_ids=(
            "ISO/IEC 29500-1:2016 (SpreadsheetML)",
            "ISO/IEC 29500-2:2021 (Open Packaging Conventions)",
            "ECMA-376 (5th Edition)",
        ),
        spec_url="https://www.iso.org/standard/71691.html",
        container_type="ZIP Open Packaging Conventions (OPC)",
        structural_rules=(
            "Valid PKZIP archive container per ISO/IEC 29500-2 (OPC)",
            "Root '[Content_Types].xml' stream and '_rels/.rels' package relationships",
            "Well-formed 'xl/workbook.xml' declaring '<sheets>' collection",
            "At least one well-formed worksheet part 'xl/worksheets/sheet*.xml'",
        ),
    ),
    "PPTX": DocumentStandardSpec(
        format_id="PPTX",
        name="Office Open XML PresentationML Document",
        mime_types=("application/vnd.openxmlformats-officedocument.presentationml.presentation",),
        extensions=(".pptx",),
        category="presentation",
        creating_body="ECMA International TC45 & ISO/IEC JTC 1/SC 34",
        maintaining_body="ISO/IEC JTC 1/SC 34 / WG 4",
        standard_ids=(
            "ISO/IEC 29500-1:2016 (PresentationML)",
            "ISO/IEC 29500-2:2021 (Open Packaging Conventions)",
            "ECMA-376 (5th Edition)",
        ),
        spec_url="https://www.iso.org/standard/71691.html",
        container_type="ZIP Open Packaging Conventions (OPC)",
        structural_rules=(
            "Valid PKZIP archive container per ISO/IEC 29500-2 (OPC)",
            "Root '[Content_Types].xml' stream and '_rels/.rels' package relationships",
            "Well-formed 'ppt/presentation.xml' declaring slide list",
            "At least one well-formed slide part 'ppt/slides/slide*.xml'",
        ),
    ),
    "ODT": DocumentStandardSpec(
        format_id="ODT",
        name="OASIS OpenDocument Text (ODF 1.3)",
        mime_types=("application/vnd.oasis.opendocument.text",),
        extensions=(".odt",),
        category="word_processing",
        creating_body="OASIS OpenDocument Technical Committee",
        maintaining_body="OASIS & ISO/IEC JTC 1/SC 34 / WG 6",
        standard_ids=(
            "OASIS OpenDocument Format v1.3",
            "ISO/IEC 26300-1:2015 (ODF 1.2 Part 1)",
            "ISO/IEC 26300-3:2015 (ODF 1.2 Packages)",
        ),
        spec_url="https://docs.oasis-open.org/office/OpenDocument/v1.3/",
        container_type="ZIP ODF Package",
        structural_rules=(
            "Valid PKZIP container per ISO/IEC 26300-3",
            "'mimetype' entry equal to 'application/vnd.oasis.opendocument.text' (uncompressed first entry recommended)",
            "Well-formed 'META-INF/manifest.xml' listing package file entries",
            "Well-formed 'content.xml' containing '<office:document-content>' and '<office:text>'",
        ),
    ),
    "EPUB": DocumentStandardSpec(
        format_id="EPUB",
        name="W3C EPUB 3.3 Publication",
        mime_types=("application/epub+zip",),
        extensions=(".epub",),
        category="ebook_publication",
        creating_body="International Digital Publishing Forum (IDPF) & W3C",
        maintaining_body="W3C Publishing Working Group",
        standard_ids=(
            "W3C EPUB 3.3 Recommendation (2023)",
            "W3C EPUB Open Container Format (OCF) 3.3",
            "ISO/IEC 23736",
        ),
        spec_url="https://www.w3.org/TR/epub-33/",
        container_type="ZIP Open Container Format (OCF)",
        structural_rules=(
            "Valid PKZIP archive container per W3C EPUB OCF 3.3",
            "First ZIP entry MUST be uncompressed (ZIP_STORED) 'mimetype' equal to 'application/epub+zip'",
            "Well-formed 'META-INF/container.xml' pointing to package '.opf' rootfile",
            "Well-formed package '.opf' document with '<metadata>', '<manifest>', and '<spine>'",
        ),
    ),
    "MARKDOWN": DocumentStandardSpec(
        format_id="MARKDOWN",
        name="CommonMark / GitHub Flavored Markdown",
        mime_types=("text/markdown", "text/x-markdown"),
        extensions=(".md", ".markdown", ".mdown"),
        category="markup_text",
        creating_body="John Gruber, IETF & CommonMark Group",
        maintaining_body="IETF & CommonMark / GitHub",
        standard_ids=(
            "IETF RFC 7763 (The text/markdown Media Type)",
            "IETF RFC 7764 (Guidance on Markdown)",
            "CommonMark Specification 0.31.2",
            "GitHub Flavored Markdown (GFM) Spec",
        ),
        spec_url="https://datatracker.ietf.org/doc/html/rfc7763",
        container_type="UTF-8 Plain Text",
        structural_rules=(
            "Valid UTF-8 text encoding per IETF RFC 7763",
            "Monotonic heading hierarchy without skipping levels (e.g., H1 -> H3 without H2)",
            "All fenced code blocks (``` or ~~~) must be properly closed",
            "GFM pipe tables must have consistent column counts across header, delimiter, and body rows",
            "Relative file links must resolve when validating a file on disk",
        ),
    ),
}

_EXTENSION_TO_FORMAT: dict[str, str] = {}
for _fmt_id, _spec in DOCUMENT_STANDARDS_REGISTRY.items():
    for _ext in _spec.extensions:
        _EXTENSION_TO_FORMAT[_ext.lower()] = _fmt_id


def get_standard_spec(format_or_ext: str) -> DocumentStandardSpec | None:
    """Resolve a format ID (e.g. 'DOCX', 'PDF') or file extension (e.g. '.docx', 'md') to its spec."""
    key = format_or_ext.strip().upper()
    if key in DOCUMENT_STANDARDS_REGISTRY:
        return DOCUMENT_STANDARDS_REGISTRY[key]
    ext_key = "." + format_or_ext.strip().lstrip(".").lower()
    fmt_id = _EXTENSION_TO_FORMAT.get(ext_key)
    if fmt_id:
        return DOCUMENT_STANDARDS_REGISTRY[fmt_id]
    return None


def _read_bytes_and_path(source: str | Path | bytes) -> tuple[bytes, Path | None]:
    if isinstance(source, bytes):
        return source, None
    if isinstance(source, Path):
        return source.read_bytes(), source
    s = str(source)
    p = Path(s)
    if "\n" not in s and "\r" not in s and len(s) < 1024 and p.exists() and p.is_file():
        return p.read_bytes(), p
    # If string looks like a path with known extension that does not exist, raise FileNotFoundError
    if "\n" not in s and len(s) < 260 and p.suffix.lower() in _EXTENSION_TO_FORMAT and not s.lstrip().startswith(("#", "%PDF")):
        if not p.exists():
            raise FileNotFoundError(f"Document file not found: {s}")
    return s.encode("utf-8"), None


def detect_document_format(
    source: str | Path | bytes,
    filename_hint: str | None = None,
) -> tuple[str, str]:
    """Detect document format ID and detection method ('magic_signature', 'zip_inspection', or 'extension')."""
    data, path_obj = _read_bytes_and_path(source)
    ext = ""
    if path_obj is not None:
        ext = path_obj.suffix.lower()
    elif filename_hint:
        ext = Path(filename_hint).suffix.lower()

    if data[:1024].find(b"%PDF-") != -1:
        return "PDF", "magic_signature"

    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                names = set(zf.namelist())
                if "mimetype" in names:
                    mt = zf.read("mimetype").decode("utf-8", errors="replace").strip()
                    if mt == "application/epub+zip":
                        return "EPUB", "zip_inspection"
                    if mt == "application/vnd.oasis.opendocument.text":
                        return "ODT", "zip_inspection"
                if "META-INF/container.xml" in names:
                    return "EPUB", "zip_inspection"
                if "content.xml" in names and "META-INF/manifest.xml" in names:
                    return "ODT", "zip_inspection"
                if "word/document.xml" in names:
                    return "DOCX", "zip_inspection"
                if "xl/workbook.xml" in names:
                    return "XLSX", "zip_inspection"
                if "ppt/presentation.xml" in names:
                    return "PPTX", "zip_inspection"
        except zipfile.BadZipFile:
            pass

    if ext in _EXTENSION_TO_FORMAT:
        return _EXTENSION_TO_FORMAT[ext], "extension"

    return "MARKDOWN", "fallback_text"


def _validate_pdf_bytes(data: bytes) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    header_match = re.search(rb"%PDF-(\d+\.\d+)", data[:1024])
    pdf_version = header_match.group(1).decode("ascii") if header_match else None
    if not header_match:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PDF_MISSING_HEADER",
                clause="ISO 32000-2:2020 Sec 7.5.2",
                message="File does not begin with a valid '%PDF-1.x' or '%PDF-2.0' version header.",
            )
        )

    has_catalog = bool(re.search(rb"/Type\s*/Catalog\b", data))
    if not has_catalog:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PDF_MISSING_CATALOG",
                clause="ISO 32000-2:2020 Sec 7.7.2",
                message="Document catalog dictionary ('/Type /Catalog') not found.",
            )
        )

    has_pages = bool(re.search(rb"/Type\s*/Pages\b", data))
    if not has_pages:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PDF_MISSING_PAGES_ROOT",
                clause="ISO 32000-2:2020 Sec 7.7.3",
                message="Page tree root ('/Type /Pages') not found.",
            )
        )

    count_matches = re.findall(rb"/Count\s+(\d+)", data)
    page_count = int(count_matches[0]) if count_matches else 0
    if not count_matches:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PDF_MISSING_PAGE_COUNT",
                clause="ISO 32000-2:2020 Sec 7.7.3.2",
                message="Page tree root is missing required '/Count' entry.",
            )
        )

    has_xref = bool(re.search(rb"\bxref\b", data) or re.search(rb"/Type\s*/XRef\b", data))
    if not has_xref:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PDF_MISSING_XREF",
                clause="ISO 32000-2:2020 Sec 7.5.4",
                message="Cross-reference table ('xref') or cross-reference stream not found.",
            )
        )

    has_eof = b"%%EOF" in data[-1024:]
    if not has_eof:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PDF_MISSING_EOF",
                clause="ISO 32000-2:2020 Sec 7.5.5",
                message="File trailer is missing required '%%EOF' end-of-file marker.",
            )
        )

    is_pdfa = b"pdfaid:part" in data
    summary = {
        "pdf_version": pdf_version,
        "has_catalog": has_catalog,
        "has_pages_tree": has_pages,
        "declared_page_count": page_count,
        "has_xref": has_xref,
        "has_eof": has_eof,
        "pdf_a_metadata": is_pdfa,
    }
    return summary, findings


def _parse_xml_from_zip(
    zf: zipfile.ZipFile,
    entry_name: str,
    clause: str,
    findings: list[DocumentFinding],
) -> ET.Element | None:
    try:
        raw = zf.read(entry_name)
    except KeyError:
        findings.append(
            DocumentFinding(
                severity="error",
                code="OPC_MISSING_PART",
                clause=clause,
                message=f"Required package part '{entry_name}' is missing from ZIP archive.",
            )
        )
        return None
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        findings.append(
            DocumentFinding(
                severity="error",
                code="XML_NOT_WELL_FORMED",
                clause=f"{clause} / W3C XML 1.0",
                message=f"XML syntax error in '{entry_name}': {exc}",
            )
        )
        return None


def _validate_docx_bytes(data: bytes) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        findings.append(
            DocumentFinding(
                severity="error",
                code="DOCX_INVALID_ZIP",
                clause="ISO/IEC 29500-2 (OPC)",
                message="File is not a valid PKZIP Open Packaging Conventions archive.",
            )
        )
        return {"is_zip": False}, findings

    with zf:
        names = zf.namelist()
        _parse_xml_from_zip(zf, "[Content_Types].xml", "ISO/IEC 29500-2 Sec 10.1.2.1", findings)
        _parse_xml_from_zip(zf, "_rels/.rels", "ISO/IEC 29500-2 Sec 9.3", findings)
        doc_root = _parse_xml_from_zip(zf, "word/document.xml", "ISO/IEC 29500-1 Sec 11.3.10", findings)
        expected_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        strict_ns = "http://purl.oclc.org/ooxml/wordprocessingml/main"
        root_ns = ""
        paragraph_count = 0
        table_count = 0
        if doc_root is not None:
            if doc_root.tag.startswith("{"):
                root_ns = doc_root.tag.split("}", 1)[0][1:]
            if root_ns not in (expected_ns, strict_ns):
                findings.append(
                    DocumentFinding(
                        severity="error",
                        code="DOCX_INVALID_NAMESPACE",
                        clause="ISO/IEC 29500-1 Sec 11.3.10",
                        message=(
                            f"word/document.xml root namespace '{root_ns}' does not match "
                            f"WordprocessingML namespace '{expected_ns}'."
                        ),
                    )
                )
            for elem in doc_root.iter():
                local = elem.tag.split("}", 1)[-1] if "}" in elem.tag else elem.tag
                if local == "p":
                    paragraph_count += 1
                elif local == "tbl":
                    table_count += 1

        summary = {
            "is_zip": True,
            "entry_count": len(names),
            "root_namespace": root_ns,
            "paragraph_elements": paragraph_count,
            "table_elements": table_count,
        }
        return summary, findings


def _validate_xlsx_bytes(data: bytes) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        findings.append(
            DocumentFinding(
                severity="error",
                code="XLSX_INVALID_ZIP",
                clause="ISO/IEC 29500-2 (OPC)",
                message="File is not a valid PKZIP Open Packaging Conventions archive.",
            )
        )
        return {"is_zip": False}, findings

    with zf:
        names = zf.namelist()
        _parse_xml_from_zip(zf, "[Content_Types].xml", "ISO/IEC 29500-2 Sec 10.1.2.1", findings)
        _parse_xml_from_zip(zf, "_rels/.rels", "ISO/IEC 29500-2 Sec 9.3", findings)
        _parse_xml_from_zip(zf, "xl/workbook.xml", "ISO/IEC 29500-1 Sec 18.2.28", findings)

        sheet_entries = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        if not sheet_entries:
            findings.append(
                DocumentFinding(
                    severity="error",
                    code="XLSX_MISSING_WORKSHEETS",
                    clause="ISO/IEC 29500-1 Sec 18.3",
                    message="Workbook does not contain any 'xl/worksheets/sheet*.xml' parts.",
                )
            )
        else:
            for sh in sheet_entries:
                _parse_xml_from_zip(zf, sh, "ISO/IEC 29500-1 Sec 18.3.1.99", findings)

        return {
            "is_zip": True,
            "entry_count": len(names),
            "worksheet_parts": sheet_entries,
            "worksheet_count": len(sheet_entries),
        }, findings


def _validate_pptx_bytes(data: bytes) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        findings.append(
            DocumentFinding(
                severity="error",
                code="PPTX_INVALID_ZIP",
                clause="ISO/IEC 29500-2 (OPC)",
                message="File is not a valid PKZIP Open Packaging Conventions archive.",
            )
        )
        return {"is_zip": False}, findings

    with zf:
        names = zf.namelist()
        _parse_xml_from_zip(zf, "[Content_Types].xml", "ISO/IEC 29500-2 Sec 10.1.2.1", findings)
        _parse_xml_from_zip(zf, "_rels/.rels", "ISO/IEC 29500-2 Sec 9.3", findings)
        _parse_xml_from_zip(zf, "ppt/presentation.xml", "ISO/IEC 29500-1 Sec 19.2.1.26", findings)

        slide_entries = sorted(n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n))
        if not slide_entries:
            findings.append(
                DocumentFinding(
                    severity="error",
                    code="PPTX_MISSING_SLIDES",
                    clause="ISO/IEC 29500-1 Sec 19.3",
                    message="Presentation does not contain any 'ppt/slides/slide*.xml' parts.",
                )
            )
        else:
            for sl in slide_entries:
                _parse_xml_from_zip(zf, sl, "ISO/IEC 29500-1 Sec 19.3.1.38", findings)

        return {
            "is_zip": True,
            "entry_count": len(names),
            "slide_parts": slide_entries,
            "slide_count": len(slide_entries),
        }, findings


def _validate_odt_bytes(data: bytes) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        findings.append(
            DocumentFinding(
                severity="error",
                code="ODT_INVALID_ZIP",
                clause="ISO/IEC 26300-3 Sec 3.2",
                message="File is not a valid PKZIP OpenDocument package.",
            )
        )
        return {"is_zip": False}, findings

    with zf:
        names = zf.namelist()
        mimetype_val = ""
        if "mimetype" not in names:
            findings.append(
                DocumentFinding(
                    severity="error",
                    code="ODT_MISSING_MIMETYPE",
                    clause="ISO/IEC 26300-3 Sec 3.3",
                    message="ODF package is missing the required 'mimetype' stream.",
                )
            )
        else:
            mimetype_val = zf.read("mimetype").decode("utf-8", errors="replace").strip()
            if mimetype_val != "application/vnd.oasis.opendocument.text":
                findings.append(
                    DocumentFinding(
                        severity="error",
                        code="ODT_INVALID_MIMETYPE",
                        clause="ISO/IEC 26300-3 Sec 3.3",
                        message=(
                            f"ODT 'mimetype' entry was '{mimetype_val}', expected "
                            "'application/vnd.oasis.opendocument.text'."
                        ),
                    )
                )

        _parse_xml_from_zip(zf, "META-INF/manifest.xml", "ISO/IEC 26300-3 Sec 4.2", findings)
        _parse_xml_from_zip(zf, "content.xml", "ISO/IEC 26300-1 Sec 3.1.3.2", findings)

        return {
            "is_zip": True,
            "entry_count": len(names),
            "mimetype": mimetype_val,
        }, findings


def _validate_epub_bytes(data: bytes) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        findings.append(
            DocumentFinding(
                severity="error",
                code="EPUB_INVALID_ZIP",
                clause="W3C EPUB 3.3 OCF Sec 4.2",
                message="File is not a valid PKZIP EPUB Open Container Format archive.",
            )
        )
        return {"is_zip": False}, findings

    with zf:
        infolist = zf.infolist()
        names = [info.filename for info in infolist]
        mimetype_val = ""
        first_is_uncompressed_mimetype = False
        if not infolist or infolist[0].filename != "mimetype":
            findings.append(
                DocumentFinding(
                    severity="error",
                    code="EPUB_MIMETYPE_NOT_FIRST",
                    clause="W3C EPUB 3.3 OCF Sec 4.2.2",
                    message="First file in EPUB ZIP container MUST be 'mimetype'.",
                )
            )
        else:
            first_info = infolist[0]
            if first_info.compress_type != zipfile.ZIP_STORED:
                findings.append(
                    DocumentFinding(
                        severity="error",
                        code="EPUB_MIMETYPE_COMPRESSED",
                        clause="W3C EPUB 3.3 OCF Sec 4.2.2",
                        message="EPUB 'mimetype' entry MUST be stored uncompressed (ZIP_STORED).",
                    )
                )
            else:
                first_is_uncompressed_mimetype = True
            mimetype_val = zf.read("mimetype").decode("utf-8", errors="replace")
            if mimetype_val != "application/epub+zip":
                findings.append(
                    DocumentFinding(
                        severity="error",
                        code="EPUB_INVALID_MIMETYPE",
                        clause="W3C EPUB 3.3 OCF Sec 4.2.2",
                        message=f"EPUB 'mimetype' must equal 'application/epub+zip', got '{mimetype_val}'.",
                    )
                )

        container_root = _parse_xml_from_zip(
            zf,
            "META-INF/container.xml",
            "W3C EPUB 3.3 OCF Sec 4.2.5.3.1",
            findings,
        )
        opf_path: str | None = None
        if container_root is not None:
            for elem in container_root.iter():
                local = elem.tag.split("}", 1)[-1] if "}" in elem.tag else elem.tag
                if local == "rootfile" and elem.attrib.get("full-path"):
                    opf_path = elem.attrib["full-path"]
                    break
            if not opf_path:
                findings.append(
                    DocumentFinding(
                        severity="error",
                        code="EPUB_MISSING_ROOTFILE_ATTR",
                        clause="W3C EPUB 3.3 OCF Sec 4.2.5.3.1",
                        message="META-INF/container.xml does not specify a '<rootfile full-path=\"...\"/>' entry.",
                    )
                )
            else:
                _parse_xml_from_zip(zf, opf_path, "W3C EPUB 3.3 Sec 5 (Package Document)", findings)

        return {
            "is_zip": True,
            "entry_count": len(names),
            "mimetype": mimetype_val,
            "first_entry_uncompressed_mimetype": first_is_uncompressed_mimetype,
            "package_opf_path": opf_path,
        }, findings


def _validate_markdown_bytes(
    data: bytes,
    source_path: Path | None = None,
) -> tuple[dict[str, Any], list[DocumentFinding]]:
    findings: list[DocumentFinding] = []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        findings.append(
            DocumentFinding(
                severity="error",
                code="MD_INVALID_UTF8",
                clause="IETF RFC 7763 Sec 2",
                message=f"Markdown document is not valid UTF-8: {exc}",
            )
        )
        text = data.decode("utf-8", errors="replace")

    lines = text.splitlines()
    in_fence = False
    fence_marker = ""
    fence_open_line = 0

    prev_heading_level = 0
    heading_count = 0
    table_blocks: list[list[tuple[int, str]]] = []
    current_table: list[tuple[int, str]] = []
    link_count = 0

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker[0] * len(marker)
                fence_open_line = idx
            elif stripped.startswith(fence_marker[0] * len(fence_marker)):
                in_fence = False
                fence_marker = ""
            continue

        if in_fence:
            continue

        # Check ATX heading hierarchy
        h_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if h_match:
            level = len(h_match.group(1))
            heading_count += 1
            if prev_heading_level > 0 and level > prev_heading_level + 1:
                findings.append(
                    DocumentFinding(
                        severity="warning",
                        code="MD_HEADING_LEVEL_JUMP",
                        clause="CommonMark Sec 4.2 / W3C WCAG 1.3.1",
                        message=(
                            f"Line {idx}: Heading jumps from H{prev_heading_level} to H{level} "
                            f"('{h_match.group(2).strip()}')."
                        ),
                    )
                )
            prev_heading_level = level

        # Collect GFM table lines
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            current_table.append((idx, stripped))
        else:
            if current_table:
                table_blocks.append(current_table)
                current_table = []

        # Relative link check
        for m in re.finditer(r"\[([^\]]*)\]\(([^)]+)\)", line):
            target = m.group(2).strip().split()[0]
            link_count += 1
            if (
                not target.startswith(("http://", "https://", "mailto:", "#", "data:"))
                and source_path is not None
            ):
                rel_target = target.split("#", 1)[0]
                if rel_target:
                    resolved = (source_path.parent / rel_target).resolve()
                    if not resolved.exists():
                        findings.append(
                            DocumentFinding(
                                severity="error",
                                code="MD_BROKEN_RELATIVE_LINK",
                                clause="IETF RFC 7763 / CommonMark Sec 6.5",
                                message=f"Line {idx}: Broken relative link target '{target}'.",
                            )
                        )

    if current_table:
        table_blocks.append(current_table)

    if in_fence:
        findings.append(
            DocumentFinding(
                severity="error",
                code="MD_UNCLOSED_CODE_FENCE",
                clause="CommonMark Sec 4.5",
                message=f"Line {fence_open_line}: Fenced code block '{fence_marker}' is never closed.",
            )
        )

    for tbl in table_blocks:
        if len(tbl) >= 2:
            expected_cols = len([c for c in tbl[0][1].strip("|").split("|")])
            for line_no, raw_row in tbl[1:]:
                cols = len([c for c in raw_row.strip("|").split("|")])
                if cols != expected_cols:
                    findings.append(
                        DocumentFinding(
                            severity="error",
                            code="MD_TABLE_COLUMN_MISMATCH",
                            clause="GFM Tables Extension Sec 4.10",
                            message=(
                                f"Line {line_no}: Table row has {cols} columns, "
                                f"expected {expected_cols} to match header row."
                            ),
                        )
                    )

    summary = {
        "line_count": len(lines),
        "heading_count": heading_count,
        "table_count": len(table_blocks),
        "link_count": link_count,
        "unclosed_code_fence": in_fence,
    }
    return summary, findings


def validate_document_standard(
    source: str | Path | bytes,
    format_hint: str | None = None,
) -> DocumentValidationReport:
    """Validate a document file, path, or byte stream against its governing body's standard."""
    data, path_obj = _read_bytes_and_path(source)
    if format_hint:
        spec = get_standard_spec(format_hint)
        if spec is None:
            raise ValueError(f"Unknown document standard format hint: {format_hint!r}")
        fmt_id = spec.format_id
        detected_by = "explicit_hint"
    else:
        fmt_id, detected_by = detect_document_format(source)
        spec = DOCUMENT_STANDARDS_REGISTRY[fmt_id]

    if fmt_id == "PDF":
        summary, findings = _validate_pdf_bytes(data)
    elif fmt_id == "DOCX":
        summary, findings = _validate_docx_bytes(data)
    elif fmt_id == "XLSX":
        summary, findings = _validate_xlsx_bytes(data)
    elif fmt_id == "PPTX":
        summary, findings = _validate_pptx_bytes(data)
    elif fmt_id == "ODT":
        summary, findings = _validate_odt_bytes(data)
    elif fmt_id == "EPUB":
        summary, findings = _validate_epub_bytes(data)
    else:
        summary, findings = _validate_markdown_bytes(data, source_path=path_obj)

    has_errors = any(f.severity == "error" for f in findings)
    return DocumentValidationReport(
        format_id=fmt_id,
        standard_name=spec.name,
        maintaining_body=spec.maintaining_body,
        standard_ids=list(spec.standard_ids),
        valid=not has_errors,
        byte_length=len(data),
        detected_by=detected_by,
        structure_summary=summary,
        findings=findings,
    )


validate_against_standard = validate_document_standard
