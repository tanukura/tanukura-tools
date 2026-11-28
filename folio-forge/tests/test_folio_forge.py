"""Comprehensive test suite for Folio Forge."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from typer.testing import CliRunner

from folio_forge.cli import app
from folio_forge.code_puppy_plugin import (
    TOOL_NAMES,
    folio_convert,
    folio_create,
    folio_inspect,
    folio_redline_diff,
    folio_render_contact_sheet,
    folio_standards_info,
    folio_validate,
    get_toolset,
    handle_folio_command,
    install_into_code_puppy,
)
from folio_forge.engine import (
    DocumentInspectionReport,
    DocumentPageModel,
    RedlineDiffReport,
    convert_document,
    create_document,
    inspect_document,
    redline_diff,
)
from folio_forge.standards import (
    DOCUMENT_STANDARDS_REGISTRY,
    DocumentFinding,
    DocumentStandardSpec,
    DocumentValidationReport,
    get_standard_spec,
    validate_document_standard,
)
from folio_forge.visual_feedback import render_document_contact_sheet

runner = CliRunner()


def _sample_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "Executive Overview",
            "level": 1,
            "paragraphs": [
                "Tanukura Folio Forge provides standards-governed document synthesis and verification.",
                "Every package is validated against ISO, ECMA, OASIS, W3C, and IETF rules.",
            ],
            "table": [
                ["Standard", "Body", "Status"],
                ["ISO 32000-2", "ISO TC 171", "Verified"],
                ["ECMA-376", "ISO/IEC JTC 1", "Verified"],
            ],
            "page_break_before": False,
        },
        {
            "heading": "Architecture Details",
            "level": 2,
            "paragraphs": [
                "Zero daemons and zero ports keep agentic execution deterministic and fast.",
            ],
            "table": None,
            "page_break_before": True,
        },
    ]


def test_standards_registry_covers_all_seven_formats() -> None:
    expected = {"PDF", "DOCX", "XLSX", "PPTX", "ODT", "EPUB", "MARKDOWN"}
    assert set(DOCUMENT_STANDARDS_REGISTRY.keys()) == expected
    for fmt_id in expected:
        spec = get_standard_spec(fmt_id)
        assert isinstance(spec, DocumentStandardSpec)
        assert spec.format_id == fmt_id
        assert len(spec.standard_ids) >= 1
        assert len(spec.structural_rules) >= 3
        dumped = spec.to_dict()
        assert dumped["format_id"] == fmt_id


@pytest.mark.parametrize(
    ("ext", "expected_format"),
    [
        (".pdf", "PDF"),
        (".docx", "DOCX"),
        (".xlsx", "XLSX"),
        (".pptx", "PPTX"),
        (".odt", "ODT"),
        (".epub", "EPUB"),
        (".md", "MARKDOWN"),
    ],
)
def test_create_validate_and_inspect_all_formats(
    tmp_path: Path,
    ext: str,
    expected_format: str,
) -> None:
    out_file = tmp_path / f"sample{ext}"
    res = create_document(
        out_file,
        title="Tanukura Master Specification",
        author="Tanukura",
        sections=_sample_sections(),
    )
    assert res["format_id"] == expected_format
    assert res["valid"] is True
    assert out_file.exists()
    assert res["byte_length"] > 50

    val_report = validate_document_standard(out_file)
    assert isinstance(val_report, DocumentValidationReport)
    assert val_report.format_id == expected_format
    assert val_report.valid is True
    assert not [f for f in val_report.findings if f.severity == "error"]

    insp = inspect_document(out_file)
    assert isinstance(insp, DocumentInspectionReport)
    assert insp.format_id == expected_format
    assert insp.valid is True
    assert insp.word_count > 10
    assert insp.page_count >= 1
    assert len(insp.headings) >= 1
    assert all(isinstance(p, DocumentPageModel) for p in insp.pages)


def test_negative_standard_validations(tmp_path: Path) -> None:
    # 1. Invalid PDF missing xref and %%EOF
    bad_pdf = tmp_path / "broken.pdf"
    bad_pdf.write_bytes(b"%PDF-2.0\n1 0 obj\n<< /Type /Catalog >>\nendobj\n")
    rep_pdf = validate_document_standard(bad_pdf)
    assert rep_pdf.format_id == "PDF"
    assert rep_pdf.valid is False
    codes_pdf = {f.code for f in rep_pdf.findings}
    assert "PDF_MISSING_PAGES_ROOT" in codes_pdf
    assert "PDF_MISSING_XREF" in codes_pdf
    assert "PDF_MISSING_EOF" in codes_pdf

    # 2. Invalid DOCX wrong namespace
    bad_docx = tmp_path / "broken.docx"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>")
        zf.writestr("_rels/.rels", "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'/>")
        zf.writestr("word/document.xml", "<document xmlns='http://example.com/wrong'><body/></document>")
    bad_docx.write_bytes(buf.getvalue())
    rep_docx = validate_document_standard(bad_docx, format_hint="DOCX")
    assert rep_docx.valid is False
    assert any(f.code == "DOCX_INVALID_NAMESPACE" for f in rep_docx.findings)

    # 3. Invalid EPUB with compressed mimetype
    bad_epub = tmp_path / "broken.epub"
    ebuf = io.BytesIO()
    with zipfile.ZipFile(ebuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
    bad_epub.write_bytes(ebuf.getvalue())
    rep_epub = validate_document_standard(bad_epub, format_hint="EPUB")
    assert rep_epub.valid is False
    assert any(f.code == "EPUB_MIMETYPE_COMPRESSED" for f in rep_epub.findings)

    # 4. Invalid Markdown with heading jump, unclosed fence, broken table columns, and broken relative link
    bad_md = tmp_path / "broken.md"
    bad_md.write_text(
        "# Top Heading\n\n"
        "### Skipped H2\n\n"
        "See [missing](does_not_exist.md).\n\n"
        "| ColA | ColB |\n"
        "| --- | --- |\n"
        "| OnlyOneCol |\n\n"
        "```python\n"
        "def unclosed():\n",
        encoding="utf-8",
    )
    rep_md = validate_document_standard(bad_md)
    assert rep_md.format_id == "MARKDOWN"
    assert rep_md.valid is False
    md_codes = {f.code for f in rep_md.findings}
    assert "MD_HEADING_LEVEL_JUMP" in md_codes
    assert "MD_BROKEN_RELATIVE_LINK" in md_codes
    assert "MD_TABLE_COLUMN_MISMATCH" in md_codes
    assert "MD_UNCLOSED_CODE_FENCE" in md_codes


def test_multi_hop_conversion_chain_md_docx_pdf_odt(tmp_path: Path) -> None:
    md_path = tmp_path / "chain.md"
    docx_path = tmp_path / "chain.docx"
    pdf_path = tmp_path / "chain.pdf"
    odt_path = tmp_path / "chain.odt"

    create_document(
        md_path,
        title="Multi-Hop Chain Document",
        author="Tanukura",
        sections=_sample_sections(),
    )

    c1 = convert_document(md_path, docx_path)
    assert c1["source_format"] == "MARKDOWN"
    assert c1["target_format"] == "DOCX"
    assert c1["valid"] is True

    c2 = convert_document(docx_path, pdf_path)
    assert c2["source_format"] == "DOCX"
    assert c2["target_format"] == "PDF"
    assert c2["valid"] is True

    c3 = convert_document(pdf_path, odt_path)
    assert c3["source_format"] == "PDF"
    assert c3["target_format"] == "ODT"
    assert c3["valid"] is True

    final_insp = inspect_document(odt_path)
    assert final_insp.valid is True
    heading_texts = [h["text"] for h in final_insp.headings]
    assert "Executive Overview" in heading_texts
    assert "Architecture Details" in heading_texts
    assert len(final_insp.tables) == 1
    assert final_insp.tables[0][0] == ["Standard", "Body", "Status"]


def test_cross_format_redline_diff(tmp_path: Path) -> None:
    doc_a = tmp_path / "v1.md"
    doc_b = tmp_path / "v2.docx"

    sections_v1 = [
        {
            "heading": "Service Level Agreement",
            "level": 1,
            "paragraphs": [
                "Availability target is 99.9% across all production zones.",
                "Legacy batch window closes at midnight.",
            ],
            "table": [["Tier", "SLA"], ["Gold", "99.9%"]],
        }
    ]
    sections_v2 = [
        {
            "heading": "Service Level Agreement",
            "level": 1,
            "paragraphs": [
                "Availability target is 99.99% across all production zones.",
                "Real-time streaming pipeline operates 24/7 with zero downtime.",
            ],
            "table": [["Tier", "SLA"], ["Gold", "99.99%"]],
        },
        {
            "heading": "Security Controls",
            "level": 2,
            "paragraphs": ["All packages are verified against ISO standards."],
        },
    ]

    create_document(doc_a, title="SLA v1", sections=sections_v1)
    create_document(doc_b, title="SLA v2", sections=sections_v2)

    diff = redline_diff(doc_a, doc_b)
    assert isinstance(diff, RedlineDiffReport)
    assert diff.doc_a_format == "MARKDOWN"
    assert diff.doc_b_format == "DOCX"
    assert 0.1 < diff.similarity_score < 0.95
    assert len(diff.added_clauses) >= 1
    assert len(diff.modified_clauses) >= 1
    assert "99.99%" in diff.unified_redline_markup
    assert diff.summary["added_count"] >= 1
    assert diff.summary["modified_count"] >= 1


def test_visual_contact_sheet_overflow_and_orphan_detection(tmp_path: Path) -> None:
    doc_path = tmp_path / "layout_stress.docx"
    # Create a document with:
    # 1. A wide 8-column table that triggers right-margin overflow
    # 2. Enough paragraphs (22 lines) + heading (2 lines) + table (5 lines) = 29 lines on Page 1
    #    so the next section's heading (2 lines -> 31 <= 32) lands at the bottom of Page 1 while its
    #    following paragraph wraps onto Page 2 (orphan heading!).
    filler_paragraphs = [
        f"Line {i}: Standard compliance verification text on page one."
        for i in range(11)
    ]
    sections = [
        {
            "heading": "Section 1: Wide Table & Filler",
            "level": 1,
            "paragraphs": filler_paragraphs,
            "table": [
                ["Col1_Identifier", "Col2_Standard", "Col3_OrganizingBody", "Col4_Clause", "Col5_Status", "Col6_Region", "Col7_Owner", "Col8_Notes"],
                ["ISO-32000-2", "PDF 2.0", "ISO TC 171/SC 2", "Sec 7.5.2", "Active", "Global", "Tanukura", "Exceeds standard page width"],
            ],
        },
        {
            "heading": "Orphaned Heading At Bottom Of Page",
            "level": 2,
            "paragraphs": [
                "This long paragraph immediately after the heading requires multiple lines and wraps onto the next page, leaving the heading stranded at the page boundary. "
                * 2
            ],
        },
    ]
    create_document(doc_path, title="Layout Stress Test", sections=sections)

    preview_png = tmp_path / "contact_sheet.png"
    sheet = render_document_contact_sheet(
        doc_path,
        max_pages=4,
        page_width=420,
        page_height=594,
        save_preview_path=preview_png,
    )
    assert preview_png.exists()
    assert isinstance(sheet["png_bytes"], bytes)
    assert len(sheet["png_bytes"]) > 1000
    assert sheet["page_count"] >= 2
    assert len(sheet["overflow_warnings"]) >= 1
    assert len(sheet["orphan_headings"]) >= 1

    with Image.open(io.BytesIO(sheet["png_bytes"])) as img:
        assert img.format == "PNG"
        assert img.width == sheet["contact_sheet_width"]
        assert img.height == sheet["contact_sheet_height"]


def test_code_puppy_plugin_and_uc_installer(tmp_path: Path) -> None:
    assert len(TOOL_NAMES) == 7
    toolset = get_toolset()
    assert toolset.id == "folio_forge"

    std_all = folio_standards_info()
    assert std_all["count"] == 7
    std_pdf = folio_standards_info("PDF")
    assert std_pdf["found"] is True
    assert std_pdf["standard"]["format_id"] == "PDF"

    doc_path = tmp_path / "plugin_doc.docx"
    folio_create(
        str(doc_path),
        title="Plugin Created Doc",
        sections=_sample_sections(),
        include_contact_sheet=True,
    )
    assert doc_path.exists()

    val = folio_validate(str(doc_path))
    assert val["valid"] is True

    insp = folio_inspect(str(doc_path))
    assert insp["format_id"] == "DOCX"

    md_out = tmp_path / "plugin_converted.md"
    conv = folio_convert(str(doc_path), str(md_out))
    assert conv["target_format"] == "MARKDOWN"

    diff = folio_redline_diff(str(doc_path), str(md_out))
    assert diff["similarity_score"] == 1.0

    sheet_out = tmp_path / "plugin_sheet.png"
    folio_render_contact_sheet(str(doc_path), save_preview_path=str(sheet_out))
    assert sheet_out.exists()

    # Test UC installer into custom tmp_path
    uc_dir = tmp_path / "uc_bento"
    install_res = install_into_code_puppy(target_dir=uc_dir)
    assert install_res["installed"] is True
    uc_file = uc_dir / "folio_forge.py"
    assert uc_file.exists()
    uc_code = uc_file.read_text(encoding="utf-8")
    assert '"name": "folio_forge"' in uc_code
    assert '"namespace": "bento"' in uc_code

    # Execute generated UC tool module dynamically
    ns: dict[str, Any] = {}
    exec(compile(uc_code, str(uc_file), "exec"), ns)
    uc_fn = ns["folio_forge"]
    assert uc_fn(action="standards", format_id="EPUB")["standard"]["format_id"] == "EPUB"
    assert uc_fn(action="validate", source_path=str(doc_path))["valid"] is True

    # Slash command handler
    help_txt = handle_folio_command([])
    assert "/folio validate" in help_txt


def test_cli_commands(tmp_path: Path) -> None:
    res_std = runner.invoke(app, ["standards", "--json"])
    assert res_std.exit_code == 0

    out_epub = tmp_path / "cli_book.epub"
    res_create = runner.invoke(
        app,
        ["create", str(out_epub), "--title", "CLI EPUB 3.3 Book"],
    )
    assert res_create.exit_code == 0
    assert out_epub.exists()

    res_val = runner.invoke(app, ["validate", str(out_epub)])
    assert res_val.exit_code == 0

    res_sheet = runner.invoke(app, ["contact-sheet", str(out_epub)])
    assert res_sheet.exit_code == 0

    # Extra check: DocumentFinding is a Pydantic v2 BaseModel
    finding = DocumentFinding(
        severity="info",
        code="TEST_OK",
        clause="ISO 32000-2",
        message="All checks passed.",
    )
    assert finding.model_dump()["code"] == "TEST_OK"
