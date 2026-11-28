"""Standards-governed image format registry and binary/structural compliance validator.

Maps every supported image format to the official organizing body that created and/or
maintains its specification (W3C, ISO/IEC, ITU-T, IETF, AOMedia, CIPA, ICC, Adobe,
CompuServe, Microsoft, Truevision, Netpbm) and enforces specification-level checks on
headers, chunks, markers, boxes, color modes, and metadata containers.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

# PNG Table 11.1 (W3C PNG Third Edition / ISO/IEC 15948): allowed bit depths per color type
PNG_ALLOWED_BIT_DEPTHS: dict[int, set[int]] = {
    0: {1, 2, 4, 8, 16},  # Grayscale
    2: {8, 16},           # Truecolor (RGB)
    3: {1, 2, 4, 8},      # Indexed-color (requires PLTE)
    4: {8, 16},           # Grayscale with alpha
    6: {8, 16},           # Truecolor with alpha (RGBA)
}

PNG_COLOR_TYPE_NAMES: dict[int, str] = {
    0: "Grayscale",
    2: "Truecolor (RGB)",
    3: "Indexed-color (Palette)",
    4: "Grayscale + Alpha",
    6: "Truecolor + Alpha (RGBA)",
}


@dataclass(frozen=True)
class FormatStandardSpec:
    """Authoritative specification metadata from the organizing/maintaining standards body."""

    format_id: str
    name: str
    mime_types: tuple[str, ...]
    extensions: tuple[str, ...]
    category: str  # "vector" | "raster" | "container" | "document" | "icon"
    creating_body: str
    maintaining_body: str
    standard_ids: tuple[str, ...]
    spec_url: str
    magic_description: str
    supported_color_modes: tuple[str, ...]
    supports_alpha: bool
    supports_animation: bool
    supports_icc_profile: bool
    metadata_standards: tuple[str, ...]
    structural_rules: tuple[str, ...] = field(default_factory=tuple)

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
            "magic_description": self.magic_description,
            "supported_color_modes": list(self.supported_color_modes),
            "supports_alpha": self.supports_alpha,
            "supports_animation": self.supports_animation,
            "supports_icc_profile": self.supports_icc_profile,
            "metadata_standards": list(self.metadata_standards),
            "structural_rules": list(self.structural_rules),
        }


class StandardFinding(BaseModel):
    """Single compliance finding referencing the governing standard clause."""

    severity: str = Field(description="error | warning | info")
    code: str
    clause: str
    message: str


class StandardValidationReport(BaseModel):
    """Result of validating an image file or byte buffer against its governing standard."""

    format_id: str
    standard_name: str
    maintaining_body: str
    standard_ids: list[str]
    valid: bool
    byte_length: int
    detected_by: str
    structure_summary: dict[str, Any] = Field(default_factory=dict)
    findings: list[StandardFinding] = Field(default_factory=list)


FORMAT_STANDARDS_REGISTRY: dict[str, FormatStandardSpec] = {
    "SVG": FormatStandardSpec(
        format_id="SVG",
        name="Scalable Vector Graphics (SVG)",
        mime_types=("image/svg+xml",),
        extensions=(".svg", ".svgz"),
        category="vector",
        creating_body="World Wide Web Consortium (W3C)",
        maintaining_body="W3C SVG Working Group",
        standard_ids=(
            "W3C SVG 1.1 (Second Edition, 2011)",
            "W3C SVG 2 (Candidate Recommendation)",
            "W3C SVG Tiny 1.2",
            "W3C XML 1.0 (Fifth Edition)",
            "W3C CSS Color Module Level 4",
        ),
        spec_url="https://www.w3.org/TR/SVG2/",
        magic_description="XML 1.0 document with root <svg xmlns='http://www.w3.org/2000/svg'> (or GZIP 1F 8B for .svgz)",
        supported_color_modes=("sRGB", "Display-P3", "ICC-Color", "currentColor"),
        supports_alpha=True,
        supports_animation=True,
        supports_icc_profile=True,
        metadata_standards=("W3C SVG <metadata> / RDF", "Dublin Core (ISO 15836)", "WAI-ARIA (<title>, <desc>)"),
        structural_rules=(
            "Well-formed XML 1.0 document with root <svg> element in namespace 'http://www.w3.org/2000/svg'.",
            "Valid viewBox='min-x min-y width height' with width > 0 and height > 0.",
            "All <path d='...'> attributes must conform to the W3C SVG Path Data BNF grammar.",
            "All internal url(#id) and href='#id' references must resolve to defined element IDs.",
            "All ID attributes must be unique across the XML document.",
        ),
    ),
    "PNG": FormatStandardSpec(
        format_id="PNG",
        name="Portable Network Graphics (PNG)",
        mime_types=("image/png", "image/apng"),
        extensions=(".png", ".apng"),
        category="raster",
        creating_body="PNG Development Group & W3C",
        maintaining_body="W3C PNG Working Group & ISO/IEC JTC 1/SC 24",
        standard_ids=(
            "W3C PNG Specification (Third Edition)",
            "ISO/IEC 15948:2004",
            "IETF RFC 2083",
        ),
        spec_url="https://www.w3.org/TR/png-3/",
        magic_description="8-byte signature: 89 50 4E 47 0D 0A 1A 0A (\\x89PNG\\r\\n\\x1a\\n)",
        supported_color_modes=("L", "LA", "P", "RGB", "RGBA", "I;16"),
        supports_alpha=True,
        supports_animation=True,
        supports_icc_profile=True,
        metadata_standards=(
            "PNG tEXt / zTXt / iTXt (UTF-8) chunks",
            "PNG eXIf chunk (CIPA DC-008 Exif)",
            "PNG iCCP chunk (ICC.1:2022 Profile)",
            "PNG cICP chunk (ITU-T H.273 HDR Coding-Independent Code Points)",
        ),
        structural_rules=(
            "Exact 8-byte header signature 89 50 4E 47 0D 0A 1A 0A.",
            "First chunk must be 13-byte IHDR with valid width > 0, height > 0, and Table 11.1 bit-depth/color-type pair.",
            "Color type 3 (Indexed) requires a PLTE chunk before the first IDAT chunk.",
            "Every chunk must pass IEEE 802.3 CRC-32 verification over [chunk_type + chunk_data].",
            "At least one IDAT chunk must exist and the stream must close with a 0-byte IEND chunk.",
        ),
    ),
    "JPEG": FormatStandardSpec(
        format_id="JPEG",
        name="JPEG / JFIF / Exif Still Image",
        mime_types=("image/jpeg",),
        extensions=(".jpg", ".jpeg", ".jpe", ".jfif"),
        category="raster",
        creating_body="Joint Photographic Experts Group (ISO/IEC JTC 1/SC 29 / WG 1 & ITU-T)",
        maintaining_body="ISO/IEC JTC 1/SC 29 / WG 1 (JPEG), ITU-T VCEG & CIPA",
        standard_ids=(
            "ISO/IEC 10918-1 | ITU-T Rec. T.81",
            "ISO/IEC 10918-5 (JFIF)",
            "CIPA DC-008 / JEITA CP-3451 (Exif 2.32 / 3.0)",
            "ICC.1:2022 (APP2 ICC_PROFILE)",
        ),
        spec_url="https://www.itu.int/rec/T-REC-T.81",
        magic_description="SOI marker FF D8 followed by marker segments (FF E0 JFIF / FF E1 Exif / FF DB / FF C0) ending with EOI FF D9",
        supported_color_modes=("L", "RGB", "CMYK", "YCbCr"),
        supports_alpha=False,
        supports_animation=False,
        supports_icc_profile=True,
        metadata_standards=(
            "Exif (APP1, CIPA DC-008)",
            "XMP (APP1, ISO 16684-1)",
            "ICC Profile (APP2, ISO 15076-1)",
            "IPTC IIM (APP13)",
        ),
        structural_rules=(
            "Starts with Start of Image (SOI) marker 0xFFD8.",
            "Contains a valid Start of Frame (SOFn, 0xFFC0..0xFFCF) and Start of Scan (SOS, 0xFFDA) marker.",
            "Terminates cleanly with End of Image (EOI) marker 0xFFD9.",
        ),
    ),
    "WEBP": FormatStandardSpec(
        format_id="WEBP",
        name="WebP Still & Animated Image Format",
        mime_types=("image/webp",),
        extensions=(".webp",),
        category="raster",
        creating_body="Google Inc.",
        maintaining_body="IETF & Google WebP Team",
        standard_ids=(
            "IETF RFC 9649 (WebP Image Format)",
            "RIFF Container Specification",
        ),
        spec_url="https://www.rfc-editor.org/rfc/rfc9649",
        magic_description="RIFF container header: 'RIFF' + <uint32LE size> + 'WEBP' + ('VP8 ' | 'VP8L' | 'VP8X')",
        supported_color_modes=("RGB", "RGBA"),
        supports_alpha=True,
        supports_animation=True,
        supports_icc_profile=True,
        metadata_standards=(
            "RIFF EXIF chunk (CIPA DC-008)",
            "RIFF XMP  chunk (ISO 16684-1)",
            "RIFF ICCP chunk (ICC.1:2022)",
        ),
        structural_rules=(
            "Bytes 0..4 equal 'RIFF' and bytes 8..12 equal 'WEBP' per RFC 9649 Section 2.",
            "uint32LE file size at bytes 4..8 matches container payload size.",
            "First subchunk is 'VP8 ' (lossy), 'VP8L' (lossless), or 'VP8X' (extended).",
        ),
    ),
    "AVIF": FormatStandardSpec(
        format_id="AVIF",
        name="AV1 Image File Format (AVIF)",
        mime_types=("image/avif",),
        extensions=(".avif",),
        category="container",
        creating_body="Alliance for Open Media (AOMedia)",
        maintaining_body="Alliance for Open Media (AOMedia) & ISO/IEC JTC 1/SC 29 (MPEG)",
        standard_ids=(
            "AOMedia AVIF Specification v1.1.0",
            "ISO/IEC 23008-12 (HEIF)",
            "ISO/IEC 14496-12 (ISOBMFF)",
        ),
        spec_url="https://aomediacodec.github.io/av1-avif/",
        magic_description="ISO Base Media File Format (ISOBMFF) starting with 'ftyp' box containing 'avif' or 'avis' brand",
        supported_color_modes=("RGB", "RGBA", "L"),
        supports_alpha=True,
        supports_animation=True,
        supports_icc_profile=True,
        metadata_standards=("ISOBMFF Exif item (CIPA DC-008)", "ISOBMFF XMP mime item (ISO 16684-1)", "colr nclx / prof box (ICC/CICP)"),
        structural_rules=(
            "Begins with a valid ISOBMFF 'ftyp' box announcing 'avif', 'avis', or 'mif1' brand.",
            "Contains a valid 'meta' box and primary image item payload.",
        ),
    ),
    "GIF": FormatStandardSpec(
        format_id="GIF",
        name="Graphics Interchange Format (GIF)",
        mime_types=("image/gif",),
        extensions=(".gif",),
        category="raster",
        creating_body="CompuServe Incorporated",
        maintaining_body="CompuServe GIF89a De-Facto Standard",
        standard_ids=("CompuServe GIF87a Specification (1987)", "CompuServe GIF89a Specification (1989)"),
        spec_url="https://www.w3.org/Graphics/GIF/spec-gif89a.txt",
        magic_description="6-byte ASCII header 'GIF87a' or 'GIF89a', Logical Screen Descriptor, and trailer 0x3B",
        supported_color_modes=("P", "L"),
        supports_alpha=True,
        supports_animation=True,
        supports_icc_profile=False,
        metadata_standards=("GIF89a Comment Extension (0xFE)", "GIF89a Application Extension (0xFF / XMP)"),
        structural_rules=(
            "6-byte signature 'GIF87a' or 'GIF89a'.",
            "7-byte Logical Screen Descriptor with positive canvas width and height.",
            "Terminates with GIF Trailer byte 0x3B (';').",
        ),
    ),
    "TIFF": FormatStandardSpec(
        format_id="TIFF",
        name="Tagged Image File Format (TIFF)",
        mime_types=("image/tiff",),
        extensions=(".tif", ".tiff"),
        category="raster",
        creating_body="Aldus Corporation & Adobe Systems",
        maintaining_body="Adobe Inc. & ISO TC 130 / TC 42",
        standard_ids=(
            "Adobe TIFF Revision 6.0 (1992)",
            "ISO 12639 (TIFF/IT)",
            "ISO 12234-2 (TIFF/EP)",
        ),
        spec_url="https://www.itu.int/itudoc/itu-t/com16/tiff-fx/docs/tiff6.pdf",
        magic_description="Byte-order 'II' (49 49, little-endian) or 'MM' (4D 4D, big-endian) + magic 42 (00 2A) + IFD0 offset",
        supported_color_modes=("1", "L", "LA", "P", "RGB", "RGBA", "CMYK", "I;16", "F"),
        supports_alpha=True,
        supports_animation=True,
        supports_icc_profile=True,
        metadata_standards=("TIFF Baseline & Exif IFD Tags", "TIFF Tag 34675 (ICC Profile)", "TIFF Tag 700 (XMP Packet, ISO 16684-1)"),
        structural_rules=(
            "Bytes 0..2 specify byte order 'II' (0x4949) or 'MM' (0x4D4D).",
            "Bytes 2..4 contain magic version 42 (Classic TIFF) or 43 (BigTIFF).",
            "Bytes 4..8 point to a valid in-bounds Image File Directory (IFD0) offset.",
        ),
    ),
    "BMP": FormatStandardSpec(
        format_id="BMP",
        name="Device-Independent Bitmap (BMP / DIB)",
        mime_types=("image/bmp", "image/x-ms-bmp"),
        extensions=(".bmp", ".dib"),
        category="raster",
        creating_body="Microsoft Corporation & IBM",
        maintaining_body="Microsoft Windows GDI / WIC Specification",
        standard_ids=("Microsoft Windows BITMAPFILEHEADER & BITMAPINFOHEADER / BITMAPV5HEADER Specification",),
        spec_url="https://learn.microsoft.com/en-us/windows/win32/gdi/bitmap-storage",
        magic_description="14-byte BITMAPFILEHEADER starting with 'BM' (42 4D) + uint32LE file size + pixel array offset + DIB header",
        supported_color_modes=("1", "P", "RGB", "RGBA"),
        supports_alpha=True,
        supports_animation=False,
        supports_icc_profile=True,
        metadata_standards=("BITMAPV4HEADER / BITMAPV5HEADER LCS Color Space & Embedded ICC Profile",),
        structural_rules=(
            "Starts with 'BM' (0x42, 0x4D) signature.",
            "14-byte BITMAPFILEHEADER followed by a valid DIB header (size >= 12 bytes, typically 40, 108, or 124).",
            "Pixel data offset is within the file length.",
        ),
    ),
    "ICO": FormatStandardSpec(
        format_id="ICO",
        name="Windows Icon & Cursor Container (ICO / CUR)",
        mime_types=("image/vnd.microsoft.icon", "image/x-icon"),
        extensions=(".ico", ".cur"),
        category="icon",
        creating_body="Microsoft Corporation",
        maintaining_body="Microsoft Windows Shell & GDI Specification",
        standard_ids=("Microsoft ICONDIR / ICONDIRENTRY Resource Format Specification",),
        spec_url="https://learn.microsoft.com/en-us/previous-versions/ms997538(v=msdn.10)",
        magic_description="6-byte ICONDIR: uint16LE reserved=0, uint16LE type=1 (ICO) or 2 (CUR), uint16LE count >= 1",
        supported_color_modes=("RGBA", "RGB", "P"),
        supports_alpha=True,
        supports_animation=False,
        supports_icc_profile=False,
        metadata_standards=("ICONDIRENTRY Multi-Resolution Directory Table (16x16 to 256x256 PNG/DIB frames)",),
        structural_rules=(
            "6-byte ICONDIR header with reserved == 0, type in {1, 2}, and image count >= 1.",
            "16-byte ICONDIRENTRY per image with in-bounds byte offset and byte size.",
        ),
    ),
    "PDF": FormatStandardSpec(
        format_id="PDF",
        name="Portable Document Format (PDF Vector/Image Container)",
        mime_types=("application/pdf",),
        extensions=(".pdf",),
        category="document",
        creating_body="Adobe Systems Incorporated",
        maintaining_body="ISO TC 171/SC 2 & PDF Association",
        standard_ids=("ISO 32000-1:2008 (PDF 1.7)", "ISO 32000-2:2020 (PDF 2.0)"),
        spec_url="https://www.iso.org/standard/75839.html",
        magic_description="Header '%PDF-1.x' or '%PDF-2.0' and trailer '%%EOF'",
        supported_color_modes=("RGB", "CMYK", "L"),
        supports_alpha=True,
        supports_animation=False,
        supports_icc_profile=True,
        metadata_standards=("XMP Metadata Stream (ISO 16684-1)", "PDF Document Information Dictionary"),
        structural_rules=(
            "Begins with '%PDF-' version header within the first 1024 bytes.",
            "Ends with '%%EOF' marker.",
        ),
    ),
    "PPM": FormatStandardSpec(
        format_id="PPM",
        name="Netpbm Portable Anymap (PBM / PGM / PPM)",
        mime_types=("image/x-portable-pixmap", "image/x-portable-graymap", "image/x-portable-bitmap"),
        extensions=(".ppm", ".pgm", ".pbm", ".pnm"),
        category="raster",
        creating_body="Jef Poskanzer (Pbmplus)",
        maintaining_body="Netpbm Project",
        standard_ids=("Netpbm P1-P6 Format Specification",),
        spec_url="https://netpbm.sourceforge.net/doc/ppm.html",
        magic_description="2-byte magic identifier 'P1'..'P6' followed by whitespace-delimited width, height, and maxval",
        supported_color_modes=("1", "L", "RGB"),
        supports_alpha=False,
        supports_animation=False,
        supports_icc_profile=False,
        metadata_standards=("Netpbm '#' Header Comment Lines",),
        structural_rules=(
            "Starts with magic token P1, P2, P3, P4, P5, or P6 followed by positive width and height.",
        ),
    ),
    "TGA": FormatStandardSpec(
        format_id="TGA",
        name="Truevision TGA (TARGA)",
        mime_types=("image/x-tga", "image/x-targa"),
        extensions=(".tga",),
        category="raster",
        creating_body="Truevision Inc.",
        maintaining_body="Truevision TGA File Format Specification v2.0",
        standard_ids=("Truevision TGA File Format Specification Version 2.0 (1991)",),
        spec_url="https://www.dca.fee.unicamp.br/~martino/disciplinas/ea978/tgaffs.pdf",
        magic_description="18-byte TGA Header (+ optional 26-byte TGA 2.0 Footer ending with 'TRUEVISION-XFILE.\\x00')",
        supported_color_modes=("L", "RGB", "RGBA", "P"),
        supports_alpha=True,
        supports_animation=False,
        supports_icc_profile=False,
        metadata_standards=("TGA Image ID & Extension Area (TGA v2.0)",),
        structural_rules=(
            "18-byte header with valid color map type (0 or 1), image type (1, 2, 3, 9, 10, 11), and positive width/height.",
        ),
    ),
}

EXTENSION_TO_FORMAT_ID: dict[str, str] = {
    ext: fmt_id
    for fmt_id, spec in FORMAT_STANDARDS_REGISTRY.items()
    for ext in spec.extensions
}


def get_standard_spec(format_or_ext: str) -> FormatStandardSpec | None:
    """Resolve a format ID ('PNG', 'SVG') or file extension ('.svg', 'webp') to its governing standard."""
    cleaned = format_or_ext.strip()
    if not cleaned:
        return None
    upper = cleaned.upper().lstrip(".")
    if upper == "JPG":
        upper = "JPEG"
    elif upper == "TIF":
        upper = "TIFF"
    elif upper in {"PGM", "PBM", "PNM"}:
        upper = "PPM"
    elif upper == "CUR":
        upper = "ICO"
    elif upper == "SVGZ":
        upper = "SVG"
    if upper in FORMAT_STANDARDS_REGISTRY:
        return FORMAT_STANDARDS_REGISTRY[upper]
    ext = "." + cleaned.lower().lstrip(".")
    fmt_id = EXTENSION_TO_FORMAT_ID.get(ext)
    return FORMAT_STANDARDS_REGISTRY.get(fmt_id) if fmt_id else None


def detect_format_from_bytes(data: bytes, filename_hint: str = "") -> tuple[str | None, str]:
    """Identify image format from magic bytes/container signatures per governing specs."""
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG", "magic_bytes:W3C-PNG-8byte-signature"
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "JPEG", "magic_bytes:ISO-10918-1-SOI"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP", "magic_bytes:RFC9649-RIFF-WEBP"
    if len(data) >= 6 and data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF", "magic_bytes:CompuServe-GIF87a/89a"
    if len(data) >= 4 and data[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "TIFF", "magic_bytes:Adobe-TIFF6-BOM"
    if len(data) >= 14 and data[:2] == b"BM":
        return "BMP", "magic_bytes:MS-BITMAPFILEHEADER"
    if len(data) >= 12 and data[4:8] == b"ftyp" and any(
        b in data[8:32] for b in (b"avif", b"avis", b"mif1", b"heic")
    ):
        return "AVIF", "magic_bytes:ISOBMFF-ftyp-avif"
    if len(data) >= 5 and data[:5] == b"%PDF-":
        return "PDF", "magic_bytes:ISO-32000-PDF-header"
    if len(data) >= 6:
        reserved, ico_type, count = struct.unpack("<HHH", data[:6])
        if reserved == 0 and ico_type in (1, 2) and 1 <= count <= 256 and len(data) >= 6 + count * 16:
            return "ICO", "magic_bytes:MS-ICONDIR"
    if len(data) >= 3 and data[:2] in (b"P1", b"P2", b"P3", b"P4", b"P5", b"P6") and data[2:3].isspace():
        return "PPM", "magic_bytes:Netpbm-P1..P6"

    # Check XML / SVG head (or GZIP-compressed SVGZ)
    head = data[:2048].lstrip()
    if head.startswith((b"<svg", b"<?xml", b"<!DOCTYPE svg", b"<!--")) and b"<svg" in data[:8192]:
        return "SVG", "xml_root:W3C-SVG-element"

    if filename_hint:
        spec = get_standard_spec(Path(filename_hint).suffix)
        if spec is not None:
            return spec.format_id, f"extension_hint:{Path(filename_hint).suffix}"
    return None, "unknown"


def validate_against_standard(
    source: str | Path | bytes,
    filename_hint: str = "",
) -> StandardValidationReport:
    """Validate an image file or byte buffer against its creating/maintaining organization's specification."""
    if isinstance(source, bytes):
        data = source
        hint = filename_hint
    else:
        path = Path(source)
        hint = filename_hint or path.name
        data = path.read_bytes()

    fmt_id, detected_by = detect_format_from_bytes(data, hint)
    if fmt_id is None or fmt_id not in FORMAT_STANDARDS_REGISTRY:
        return StandardValidationReport(
            format_id="UNKNOWN",
            standard_name="Unrecognized Format",
            maintaining_body="N/A",
            standard_ids=[],
            valid=False,
            byte_length=len(data),
            detected_by=detected_by,
            findings=[
                StandardFinding(
                    severity="error",
                    code="UNKNOWN_SIGNATURE",
                    clause="Magic Signature Detection",
                    message="File bytes do not match any registered W3C, ISO/IEC, IETF, CompuServe, Adobe, or Microsoft image signature.",
                )
            ],
        )

    spec = FORMAT_STANDARDS_REGISTRY[fmt_id]
    findings: list[StandardFinding] = []
    summary: dict[str, Any] = {}

    if fmt_id == "PNG":
        _validate_png_bytes(data, findings, summary)
    elif fmt_id == "JPEG":
        _validate_jpeg_bytes(data, findings, summary)
    elif fmt_id == "WEBP":
        _validate_webp_bytes(data, findings, summary)
    elif fmt_id == "GIF":
        _validate_gif_bytes(data, findings, summary)
    elif fmt_id == "TIFF":
        _validate_tiff_bytes(data, findings, summary)
    elif fmt_id == "BMP":
        _validate_bmp_bytes(data, findings, summary)
    elif fmt_id == "ICO":
        _validate_ico_bytes(data, findings, summary)
    elif fmt_id == "AVIF":
        _validate_avif_bytes(data, findings, summary)
    elif fmt_id == "PDF":
        _validate_pdf_bytes(data, findings, summary)
    elif fmt_id == "PPM":
        _validate_ppm_bytes(data, findings, summary)
    elif fmt_id == "SVG":
        _validate_svg_quick(data, findings, summary)

    has_errors = any(f.severity == "error" for f in findings)
    return StandardValidationReport(
        format_id=spec.format_id,
        standard_name=spec.name,
        maintaining_body=spec.maintaining_body,
        standard_ids=list(spec.standard_ids),
        valid=not has_errors,
        byte_length=len(data),
        detected_by=detected_by,
        structure_summary=summary,
        findings=findings,
    )


def _validate_png_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate PNG byte stream per W3C PNG Third Edition & ISO/IEC 15948."""
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        findings.append(
            StandardFinding(
                severity="error",
                code="PNG_BAD_SIGNATURE",
                clause="W3C PNG Sec 5.2 (PNG signature)",
                message="Missing mandatory 8-byte PNG signature (89 50 4E 47 0D 0A 1A 0A).",
            )
        )
        return

    offset = 8
    chunks: list[str] = []
    saw_ihdr = False
    saw_plte = False
    saw_idat = False
    saw_iend = False
    color_type: int | None = None
    crc_errors = 0

    while offset + 8 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type_bytes = data[offset + 4 : offset + 8]
        chunk_type = chunk_type_bytes.decode("latin1", errors="replace")
        data_start = offset + 8
        data_end = data_start + length
        crc_end = data_end + 4

        if crc_end > len(data):
            findings.append(
                StandardFinding(
                    severity="error",
                    code="PNG_TRUNCATED_CHUNK",
                    clause="W3C PNG Sec 5.3 (Chunk layout)",
                    message=f"Chunk '{chunk_type}' at offset {offset} declared length {length} exceeding file bounds.",
                )
            )
            break

        chunk_data = data[data_start:data_end]
        expected_crc = struct.unpack(">I", data[data_end:crc_end])[0]
        computed_crc = zlib.crc32(chunk_type_bytes + chunk_data) & 0xFFFFFFFF
        if expected_crc != computed_crc:
            crc_errors += 1
            findings.append(
                StandardFinding(
                    severity="error",
                    code="PNG_CRC_MISMATCH",
                    clause="W3C PNG Sec 5.5 (CRC algorithm)",
                    message=f"Chunk '{chunk_type}' CRC-32 mismatch (expected 0x{expected_crc:08X}, computed 0x{computed_crc:08X}).",
                )
            )

        if not chunks and chunk_type != "IHDR":
            findings.append(
                StandardFinding(
                    severity="error",
                    code="PNG_IHDR_NOT_FIRST",
                    clause="W3C PNG Sec 11.2.2 (IHDR Image header)",
                    message=f"First chunk must be IHDR, found '{chunk_type}'.",
                )
            )

        chunks.append(chunk_type)

        if chunk_type == "IHDR":
            saw_ihdr = True
            if length != 13:
                findings.append(
                    StandardFinding(
                        severity="error",
                        code="PNG_IHDR_LENGTH",
                        clause="W3C PNG Sec 11.2.2",
                        message=f"IHDR chunk must be 13 bytes, found {length}.",
                    )
                )
            else:
                w, h, bit_depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk_data)
                color_type = ctype
                summary.update(
                    {
                        "width": w,
                        "height": h,
                        "bit_depth": bit_depth,
                        "color_type": ctype,
                        "color_type_name": PNG_COLOR_TYPE_NAMES.get(ctype, f"Invalid({ctype})"),
                        "interlace": interlace,
                    }
                )
                if w == 0 or h == 0:
                    findings.append(
                        StandardFinding(
                            severity="error",
                            code="PNG_ZERO_DIMENSIONS",
                            clause="W3C PNG Sec 11.2.2",
                            message="Zero width or height is forbidden by W3C PNG IHDR specification.",
                        )
                    )
                allowed_depths = PNG_ALLOWED_BIT_DEPTHS.get(ctype)
                if allowed_depths is None or bit_depth not in allowed_depths:
                    findings.append(
                        StandardFinding(
                            severity="error",
                            code="PNG_INVALID_COLOR_BIT_DEPTH",
                            clause="W3C PNG Table 11.1",
                            message=f"Invalid (color_type={ctype}, bit_depth={bit_depth}) combination per W3C PNG Table 11.1.",
                        )
                    )
        elif chunk_type == "PLTE":
            saw_plte = True
            if length % 3 != 0 or not (3 <= length <= 768):
                findings.append(
                    StandardFinding(
                        severity="error",
                        code="PNG_INVALID_PLTE",
                        clause="W3C PNG Sec 11.2.3 (PLTE Palette)",
                        message=f"PLTE chunk length ({length}) must be divisible by 3 and between 3 and 768 bytes.",
                    )
                )
        elif chunk_type == "IDAT":
            saw_idat = True
            if color_type == 3 and not saw_plte:
                findings.append(
                    StandardFinding(
                        severity="error",
                        code="PNG_MISSING_PLTE",
                        clause="W3C PNG Sec 11.2.3",
                        message="Color type 3 (Indexed-color) requires a PLTE chunk before the first IDAT chunk.",
                    )
                )
        elif chunk_type == "IEND":
            saw_iend = True

        offset = crc_end
        if saw_iend:
            break

    summary["chunks"] = chunks
    summary["crc_errors"] = crc_errors
    if not saw_ihdr:
        findings.append(
            StandardFinding(
                severity="error",
                code="PNG_MISSING_IHDR",
                clause="W3C PNG Sec 11.2.2",
                message="Missing mandatory IHDR chunk.",
            )
        )
    if not saw_idat:
        findings.append(
            StandardFinding(
                severity="error",
                code="PNG_MISSING_IDAT",
                clause="W3C PNG Sec 11.2.4",
                message="Missing mandatory IDAT image data chunk.",
            )
        )
    if not saw_iend:
        findings.append(
            StandardFinding(
                severity="error",
                code="PNG_MISSING_IEND",
                clause="W3C PNG Sec 11.2.5",
                message="Missing mandatory IEND image trailer chunk.",
            )
        )


def _validate_jpeg_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate JPEG stream per ISO/IEC 10918-1 | ITU-T Rec. T.81 & CIPA DC-008."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        findings.append(
            StandardFinding(
                severity="error",
                code="JPEG_MISSING_SOI",
                clause="ISO/IEC 10918-1 Table B.1 (Marker assignments)",
                message="Missing Start of Image (SOI, 0xFFD8) marker.",
            )
        )
        return

    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        findings.append(
            StandardFinding(
                severity="warning",
                code="JPEG_MISSING_EOI",
                clause="ISO/IEC 10918-1 Sec B.2.1",
                message="Stream does not end cleanly with End of Image (EOI, 0xFFD9) marker.",
            )
        )

    offset = 2
    markers: list[str] = []
    saw_sof = False
    saw_sos = False
    has_jfif = False
    has_exif = False
    has_icc = False

    while offset + 2 <= len(data):
        if data[offset] != 0xFF:
            offset += 1
            continue
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            break
        marker = data[offset]
        offset += 1
        if marker in (0xD8, 0x00) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xD9:
            markers.append("EOI")
            break
        if offset + 2 > len(data):
            break
        seg_len = struct.unpack(">H", data[offset : offset + 2])[0]
        if seg_len < 2 or offset + seg_len > len(data):
            findings.append(
                StandardFinding(
                    severity="error",
                    code="JPEG_TRUNCATED_SEGMENT",
                    clause="ISO/IEC 10918-1 Sec B.1.1.4",
                    message=f"Marker 0xFF{marker:02X} declared segment length {seg_len} exceeding file bounds.",
                )
            )
            break

        payload = data[offset + 2 : offset + seg_len]
        if marker == 0xE0 and payload.startswith(b"JFIF\x00"):
            has_jfif = True
            markers.append("APP0:JFIF")
        elif marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
            has_exif = True
            markers.append("APP1:Exif")
        elif marker == 0xE2 and payload.startswith(b"ICC_PROFILE\x00"):
            has_icc = True
            markers.append("APP2:ICC")
        elif marker in (0xC0, 0xC1, 0xC2) and len(payload) >= 6:
            saw_sof = True
            precision, h, w, components = struct.unpack(">BHHB", payload[:6])
            markers.append(f"SOF{marker - 0xC0}")
            summary.update(
                {
                    "width": w,
                    "height": h,
                    "precision_bits": precision,
                    "components": components,
                    "progressive": marker == 0xC2,
                }
            )
        elif marker == 0xDA:
            saw_sos = True
            markers.append("SOS")
            break
        else:
            markers.append(f"0xFF{marker:02X}")

        offset += seg_len

    summary.update({"markers": markers, "has_jfif": has_jfif, "has_exif": has_exif, "has_icc": has_icc})
    if not saw_sof:
        findings.append(
            StandardFinding(
                severity="error",
                code="JPEG_MISSING_SOF",
                clause="ISO/IEC 10918-1 Sec B.2.2",
                message="Missing Start of Frame (SOFn) marker segment.",
            )
        )
    if not saw_sos:
        findings.append(
            StandardFinding(
                severity="error",
                code="JPEG_MISSING_SOS",
                clause="ISO/IEC 10918-1 Sec B.2.3",
                message="Missing Start of Scan (SOS) marker segment.",
            )
        )


def _validate_webp_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate WebP container per IETF RFC 9649."""
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        findings.append(
            StandardFinding(
                severity="error",
                code="WEBP_INVALID_RIFF",
                clause="IETF RFC 9649 Sec 2 (WebP file header)",
                message="Missing 'RIFF'....'WEBP' container header.",
            )
        )
        return

    riff_size = struct.unpack("<I", data[4:8])[0]
    first_chunk = data[12:16].decode("latin1", errors="replace")
    summary["riff_declared_size"] = riff_size
    summary["first_chunk"] = first_chunk

    if riff_size + 8 != len(data):
        findings.append(
            StandardFinding(
                severity="warning",
                code="WEBP_RIFF_SIZE_MISMATCH",
                clause="IETF RFC 9649 Sec 2",
                message=f"RIFF size field ({riff_size} + 8 = {riff_size + 8}) differs from actual byte length ({len(data)}).",
            )
        )
    if first_chunk not in ("VP8 ", "VP8L", "VP8X"):
        findings.append(
            StandardFinding(
                severity="error",
                code="WEBP_INVALID_PRIMARY_CHUNK",
                clause="IETF RFC 9649 Sec 3",
                message=f"Primary WebP chunk must be 'VP8 ', 'VP8L', or 'VP8X', found '{first_chunk}'.",
            )
        )


def _validate_gif_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate GIF stream per CompuServe GIF89a Specification."""
    if len(data) < 14 or data[:6] not in (b"GIF87a", b"GIF89a"):
        findings.append(
            StandardFinding(
                severity="error",
                code="GIF_INVALID_HEADER",
                clause="GIF89a Sec 17 (Header)",
                message="Missing 'GIF87a' or 'GIF89a' 6-byte signature.",
            )
        )
        return
    version = data[:6].decode("ascii")
    w, h, packed, bg_idx, aspect = struct.unpack("<HHBBB", data[6:13])
    summary.update(
        {
            "version": version,
            "width": w,
            "height": h,
            "has_global_color_table": bool(packed & 0x80),
            "background_color_index": bg_idx,
            "pixel_aspect_ratio": aspect,
        }
    )
    if w == 0 or h == 0:
        findings.append(
            StandardFinding(
                severity="error",
                code="GIF_ZERO_DIMENSIONS",
                clause="GIF89a Sec 18 (Logical Screen Descriptor)",
                message="Logical Screen width and height must be positive.",
            )
        )
    if data[-1] != 0x3B:
        findings.append(
            StandardFinding(
                severity="warning",
                code="GIF_MISSING_TRAILER",
                clause="GIF89a Sec 27 (Trailer)",
                message="File does not end with mandatory GIF Trailer byte 0x3B (';').",
            )
        )


def _validate_tiff_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate TIFF header & IFD0 offset per Adobe TIFF Revision 6.0."""
    if len(data) < 8 or data[:2] not in (b"II", b"MM"):
        findings.append(
            StandardFinding(
                severity="error",
                code="TIFF_INVALID_BOM",
                clause="Adobe TIFF 6.0 Sec 2 (Image File Header)",
                message="Missing 'II' (little-endian) or 'MM' (big-endian) byte-order indicator.",
            )
        )
        return
    endian = "<" if data[:2] == b"II" else ">"
    magic, ifd_offset = struct.unpack(f"{endian}HI", data[2:8])
    summary.update({"byte_order": "little_endian" if endian == "<" else "big_endian", "magic": magic, "ifd0_offset": ifd_offset})
    if magic not in (42, 43):
        findings.append(
            StandardFinding(
                severity="error",
                code="TIFF_INVALID_MAGIC",
                clause="Adobe TIFF 6.0 Sec 2",
                message=f"TIFF magic number must be 42 (Classic) or 43 (BigTIFF), found {magic}.",
            )
        )
    if ifd_offset < 8 or ifd_offset >= len(data):
        findings.append(
            StandardFinding(
                severity="error",
                code="TIFF_IFD0_OUT_OF_BOUNDS",
                clause="Adobe TIFF 6.0 Sec 2",
                message=f"First IFD offset ({ifd_offset}) points outside file length ({len(data)}).",
            )
        )


def _validate_bmp_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate BMP header per Microsoft BITMAPFILEHEADER & BITMAPINFOHEADER spec."""
    if len(data) < 26 or data[:2] != b"BM":
        findings.append(
            StandardFinding(
                severity="error",
                code="BMP_INVALID_HEADER",
                clause="MS GDI BITMAPFILEHEADER",
                message="Missing 'BM' signature or minimum 26-byte header.",
            )
        )
        return
    file_size, _res1, _res2, pixel_offset, dib_size = struct.unpack("<IHHI I", data[2:18])
    summary.update({"declared_file_size": file_size, "pixel_offset": pixel_offset, "dib_header_size": dib_size})
    if pixel_offset > len(data):
        findings.append(
            StandardFinding(
                severity="error",
                code="BMP_OFFSET_OUT_OF_BOUNDS",
                clause="MS GDI BITMAPFILEHEADER.bfOffBits",
                message=f"Pixel data offset ({pixel_offset}) exceeds file size ({len(data)}).",
            )
        )


def _validate_ico_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate ICO container per Microsoft ICONDIR & ICONDIRENTRY specification."""
    if len(data) < 6:
        findings.append(
            StandardFinding(
                severity="error",
                code="ICO_TOO_SHORT",
                clause="MS ICONDIR",
                message="File shorter than 6-byte ICONDIR header.",
            )
        )
        return
    reserved, ico_type, count = struct.unpack("<HHH", data[:6])
    summary.update({"type": "ICO" if ico_type == 1 else "CUR", "entry_count": count})
    if reserved != 0 or ico_type not in (1, 2) or count == 0:
        findings.append(
            StandardFinding(
                severity="error",
                code="ICO_INVALID_ICONDIR",
                clause="MS ICONDIR",
                message=f"Invalid ICONDIR header (reserved={reserved}, type={ico_type}, count={count}).",
            )
        )
        return
    entries: list[dict[str, int]] = []
    for idx in range(count):
        base = 6 + idx * 16
        if base + 16 > len(data):
            findings.append(
                StandardFinding(
                    severity="error",
                    code="ICO_TRUNCATED_DIR",
                    clause="MS ICONDIRENTRY",
                    message=f"ICONDIRENTRY #{idx} truncated.",
                )
            )
            break
        w, h, _colors, _res, _planes, bpp, size_bytes, offset = struct.unpack("<BBBBHHII", data[base : base + 16])
        entries.append(
            {
                "width": 256 if w == 0 else w,
                "height": 256 if h == 0 else h,
                "bpp": bpp,
                "bytes": size_bytes,
                "offset": offset,
            }
        )
        if offset + size_bytes > len(data):
            findings.append(
                StandardFinding(
                    severity="error",
                    code="ICO_PAYLOAD_OUT_OF_BOUNDS",
                    clause="MS ICONDIRENTRY.dwImageOffset",
                    message=f"Entry #{idx} payload ({offset}..{offset + size_bytes}) exceeds file size ({len(data)}).",
                )
            )
    summary["entries"] = entries


def _validate_avif_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate AVIF ISOBMFF ftyp box per AOMedia AVIF v1.1.0 & ISO/IEC 14496-12."""
    if len(data) < 16 or data[4:8] != b"ftyp":
        findings.append(
            StandardFinding(
                severity="error",
                code="AVIF_MISSING_FTYP",
                clause="ISO/IEC 14496-12 Sec 4.3 (File Type Box)",
                message="Missing ISOBMFF 'ftyp' box at offset 0.",
            )
        )
        return
    box_size = struct.unpack(">I", data[:4])[0]
    major_brand = data[8:12].decode("latin1", errors="replace")
    minor_version = struct.unpack(">I", data[12:16])[0]
    compat_brands = [
        data[i : i + 4].decode("latin1", errors="replace")
        for i in range(16, min(box_size, len(data)), 4)
        if i + 4 <= len(data)
    ]
    summary.update({"major_brand": major_brand, "minor_version": minor_version, "compatible_brands": compat_brands})


def _validate_pdf_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate PDF container header/trailer per ISO 32000-1/2."""
    first_line = data[:32].splitlines()[0].decode("latin1", errors="replace") if data else ""
    summary["header"] = first_line
    if not data.startswith(b"%PDF-"):
        findings.append(
            StandardFinding(
                severity="error",
                code="PDF_MISSING_HEADER",
                clause="ISO 32000-2 Sec 7.5.2 (File Header)",
                message="Missing '%PDF-' file header.",
            )
        )
    if b"%%EOF" not in data[-1024:]:
        findings.append(
            StandardFinding(
                severity="warning",
                code="PDF_MISSING_EOF",
                clause="ISO 32000-2 Sec 7.5.5 (File Trailer)",
                message="Missing '%%EOF' trailer marker in final 1024 bytes.",
            )
        )


def _validate_ppm_bytes(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate Netpbm P1..P6 header per Netpbm specification."""
    magic = data[:2].decode("ascii", errors="replace")
    summary["magic"] = magic
    if magic not in {"P1", "P2", "P3", "P4", "P5", "P6"}:
        findings.append(
            StandardFinding(
                severity="error",
                code="PPM_INVALID_MAGIC",
                clause="Netpbm Format Specification",
                message=f"Invalid Netpbm magic number '{magic}'.",
            )
        )


def _validate_svg_quick(data: bytes, findings: list[StandardFinding], summary: dict[str, Any]) -> None:
    """Validate XML 1.0 and W3C SVG root namespace compliance."""
    try:
        root = ET.fromstring(data.decode("utf-8"))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_XML_PARSE_ERROR",
                clause="W3C XML 1.0 (Fifth Edition) & W3C SVG 2 Sec 5",
                message=f"XML 1.0 well-formedness error: {exc}",
            )
        )
        return

    tag = root.tag
    ns = ""
    local = tag
    if tag.startswith("{") and "}" in tag:
        ns, local = tag[1:].split("}", 1)

    summary["root_local_name"] = local
    summary["xmlns"] = ns
    summary["viewBox"] = root.attrib.get("viewBox")
    summary["width"] = root.attrib.get("width")
    summary["height"] = root.attrib.get("height")

    if local != "svg":
        findings.append(
            StandardFinding(
                severity="error",
                code="SVG_INVALID_ROOT",
                clause="W3C SVG 2 Sec 5.1.2",
                message=f"Root element must be <svg>, found <{local}>.",
            )
        )
    if ns != "http://www.w3.org/2000/svg":
        findings.append(
            StandardFinding(
                severity="warning",
                code="SVG_MISSING_NAMESPACE",
                clause="W3C SVG 2 Sec 5.1.3 (SVG namespace)",
                message="Root <svg> should declare xmlns='http://www.w3.org/2000/svg'.",
            )
        )
    if not root.attrib.get("viewBox"):
        findings.append(
            StandardFinding(
                severity="warning",
                code="SVG_MISSING_VIEWBOX",
                clause="W3C SVG 2 Sec 8.2 (The viewBox attribute)",
                message="Root <svg> is missing a 'viewBox' attribute needed for scalable viewport mapping.",
            )
        )
