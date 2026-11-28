"""Standards-governed audio, acoustic, MIDI, and timed-text format registry and binary validator.

Maps every supported audio/MIDI/caption format to the official organizing body that created and/or
maintains its specification (Microsoft/IBM, EBU, IETF, Xiph.Org, Apple/EA, MIDI Manufacturers
Association, W3C, ITU-R) and enforces binary/structural compliance checks on headers, chunks,
magic signatures, stream parameters, and cue syntax.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AudioStandardSpec(BaseModel):
    """Authoritative specification metadata from the organizing/maintaining standards body."""

    model_config = ConfigDict(frozen=True)

    format_id: str
    name: str
    mime_types: tuple[str, ...]
    extensions: tuple[str, ...]
    category: str  # "uncompressed_pcm" | "lossless_codec" | "container_codec" | "symbolic_music" | "timed_text"
    creating_body: str
    maintaining_body: str
    standard_ids: tuple[str, ...]
    spec_url: str
    magic_description: str
    supported_encodings: tuple[str, ...]
    supports_multichannel: bool
    supports_lossless: bool
    metadata_standards: tuple[str, ...]
    structural_rules: tuple[str, ...] = Field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class AudioStandardFinding(BaseModel):
    """Single compliance finding referencing the governing audio/MIDI/caption standard clause."""

    severity: str = Field(description="error | warning | info")
    code: str
    clause: str
    message: str


class AudioValidationReport(BaseModel):
    """Result of validating an audio, MIDI, or WebVTT file/buffer against its governing standard."""

    format_id: str
    standard_name: str
    maintaining_body: str
    standard_ids: list[str]
    valid: bool
    byte_length: int
    detected_by: str
    structure_summary: dict[str, Any] = Field(default_factory=dict)
    findings: list[AudioStandardFinding] = Field(default_factory=list)


AUDIO_STANDARDS_REGISTRY: dict[str, AudioStandardSpec] = {
    "WAV": AudioStandardSpec(
        format_id="WAV",
        name="Waveform Audio File Format (RIFF WAVE / BWF)",
        mime_types=("audio/wav", "audio/x-wav", "audio/vnd.wave"),
        extensions=(".wav", ".wave", ".bwf"),
        category="uncompressed_pcm",
        creating_body="Microsoft Corporation & IBM Corporation",
        maintaining_body="Microsoft, IBM & European Broadcasting Union (EBU Tech 3285)",
        standard_ids=(
            "Microsoft/IBM Multimedia Programming Interface and Data Specifications 1.0 (1991)",
            "EBU Tech 3285 (Broadcast Wave Format - BWF)",
            "ITU-R BS.1352",
            "IETF RFC 2361 (WAVE and AVI Codec Registries)",
        ),
        spec_url="https://tech.ebu.ch/docs/tech/tech3285.pdf",
        magic_description="12-byte RIFF header: 'RIFF' + <uint32 LE file_size - 8> + 'WAVE'",
        supported_encodings=("LPCM (0x0001)", "IEEE Float (0x0003)", "WAVE_FORMAT_EXTENSIBLE (0xFFFE)"),
        supports_multichannel=True,
        supports_lossless=True,
        metadata_standards=("RIFF INFO List Chunk", "EBU Tech 3285 bext Chunk", "ID3v2 Chunk", "iXML Chunk"),
        structural_rules=(
            "12-byte RIFF container header starting with 'RIFF' (0x52494646) and form type 'WAVE' (0x57415645).",
            "Mandatory 'fmt ' chunk (minimum 16 bytes) appearing before the 'data' chunk.",
            "Valid audio format tag (0x0001 LPCM, 0x0003 IEEE Float, or 0xFFFE Extensible), channels >= 1, sample_rate > 0.",
            "BlockAlign must equal (NumChannels * BitsPerSample / 8) and ByteRate must equal (SampleRate * BlockAlign).",
            "Mandatory 'data' chunk whose declared payload length fits within the file buffer.",
        ),
    ),
    "FLAC": AudioStandardSpec(
        format_id="FLAC",
        name="Free Lossless Audio Codec (FLAC)",
        mime_types=("audio/flac", "audio/x-flac"),
        extensions=(".flac",),
        category="lossless_codec",
        creating_body="Josh Coalson & Xiph.Org Foundation",
        maintaining_body="IETF CELLAR Working Group & Xiph.Org Foundation",
        standard_ids=(
            "IETF RFC 9639 (Free Lossless Audio Codec - FLAC, 2024)",
            "Xiph.Org FLAC Format Specification",
        ),
        spec_url="https://www.rfc-editor.org/rfc/rfc9639",
        magic_description="4-byte magic 'fLaC' (0x664C6143) followed by STREAMINFO metadata block (type 0, length 34)",
        supported_encodings=("FLAC Linear Prediction / Rice-Golomb Lossless PCM (4-32 bps)",),
        supports_multichannel=True,
        supports_lossless=True,
        metadata_standards=("Vorbis Comment (Block Type 4)", "PICTURE (Block Type 6)", "CUESHEET (Block Type 5)"),
        structural_rules=(
            "Exact 4-byte stream marker 'fLaC' (0x66 0x4C 0x61 0x43) at byte offset 0.",
            "Mandatory STREAMINFO metadata block (block type 0, 34-byte payload) as the very first metadata block.",
            "Sample rate in STREAMINFO (20-bit field) must be non-zero and <= 655350 Hz (RFC 9639 Section 8.2).",
            "Channel count (3-bit field + 1) between 1 and 8; bits per sample (5-bit field + 1) between 4 and 32.",
            "16-byte unencoded audio MD5 signature field present at bytes 18..34 of STREAMINFO.",
        ),
    ),
    "OGG": AudioStandardSpec(
        format_id="OGG",
        name="Ogg Bitstream Container (Opus / Vorbis)",
        mime_types=("audio/ogg", "audio/opus", "application/ogg"),
        extensions=(".ogg", ".opus", ".oga"),
        category="container_codec",
        creating_body="Xiph.Org Foundation",
        maintaining_body="IETF & Xiph.Org Foundation",
        standard_ids=(
            "IETF RFC 3533 (The Ogg Encapsulation Format Version 0)",
            "IETF RFC 6716 (Definition of the Opus Audio Codec)",
            "IETF RFC 7845 (Ogg Encapsulation for the Opus Audio Codec)",
            "Xiph.Org Vorbis I Specification",
        ),
        spec_url="https://www.rfc-editor.org/rfc/rfc7845",
        magic_description="4-byte capture pattern 'OggS' (0x4F676753), version 0x00, BOS page with 'OpusHead' or '\\x01vorbis'",
        supported_encodings=("Opus (RFC 6716 / RFC 7845)", "Vorbis I", "Ogg FLAC"),
        supports_multichannel=True,
        supports_lossless=False,
        metadata_standards=("OpusTags / Vorbis Comment Header", "R128_TRACK_GAIN / R128_ALBUM_GAIN"),
        structural_rules=(
            "4-byte page capture pattern 'OggS' (0x4F 0x67 0x67 0x53) and stream_structure_version 0x00.",
            "First page must set the Beginning-of-Stream (BOS) header_type_flag bit (0x02).",
            "Segment table length and segment byte sizes must fit within the physical buffer.",
            "First BOS packet must carry a valid codec identification header ('OpusHead' or '\\x01vorbis').",
        ),
    ),
    "AIFF": AudioStandardSpec(
        format_id="AIFF",
        name="Audio Interchange File Format (AIFF / AIFF-C)",
        mime_types=("audio/aiff", "audio/x-aiff"),
        extensions=(".aiff", ".aif", ".aifc"),
        category="uncompressed_pcm",
        creating_body="Apple Inc. & Electronic Arts (EA IFF 85)",
        maintaining_body="Apple Inc.",
        standard_ids=(
            "Apple Audio Interchange File Format (AIFF) Specification v1.3",
            "Apple AIFF-C (Compressed Audio Interchange File Format) Specification",
            "Electronic Arts IFF 85 Standard for Interchange Format Files",
        ),
        spec_url="https://www-mmsp.ece.mcgill.ca/Documents/AudioFormats/AIFF/Docs/AIFF-1.3.pdf",
        magic_description="12-byte IFF header: 'FORM' + <uint32 BE size> + 'AIFF' or 'AIFC'",
        supported_encodings=("Big-Endian Linear PCM (NONE)", "Little-Endian PCM (sowt)", "IEEE Float (fl32/fl64)"),
        supports_multichannel=True,
        supports_lossless=True,
        metadata_standards=("IFF NAME / AUTH / (c) / ANNO chunks", "ID3v2 Chunk"),
        structural_rules=(
            "12-byte EA IFF 85 container header 'FORM' + 32-bit big-endian size + formType 'AIFF' or 'AIFC'.",
            "Mandatory 'COMM' (Common) chunk (minimum 18 bytes) specifying channels, sample frames, sample size, and 80-bit IEEE 754 extended sample rate.",
            "Mandatory 'SSND' (Sound Data) chunk when numSampleFrames > 0, containing offset and blockSize fields.",
        ),
    ),
    "MIDI": AudioStandardSpec(
        format_id="MIDI",
        name="Standard MIDI File (SMF 1.0 / MIDI 2.0)",
        mime_types=("audio/midi", "audio/x-midi"),
        extensions=(".mid", ".midi", ".smf"),
        category="symbolic_music",
        creating_body="MIDI Manufacturers Association (MMA) & AMEI",
        maintaining_body="The MIDI Association (MMA / AMEI)",
        standard_ids=(
            "MMA Complete MIDI 1.0 Detailed Specification (Standard MIDI Files 1.0)",
            "MMA MIDI 2.0 Specification (M2-100-U)",
            "IETF RFC 6295 (RTP Payload Format for MIDI)",
        ),
        spec_url="https://midi.org/specs",
        magic_description="14-byte header chunk: 'MThd' + 0x00000006 + <uint16 format> + <uint16 ntrks> + <uint16 division>",
        supported_encodings=("SMF Format 0 (Single Track)", "SMF Format 1 (Synchronous Multi-Track)", "SMF Format 2"),
        supports_multichannel=True,
        supports_lossless=True,
        metadata_standards=("SMF Meta-Events (Track Name 0x03, Set Tempo 0x51, Time Signature 0x58, End of Track 0x2F)",),
        structural_rules=(
            "Header chunk starting with 'MThd' (0x4D546864) and 32-bit big-endian header length >= 6.",
            "Format field must be 0, 1, or 2; Format 0 requires ntrks == 1.",
            "Non-zero division (ticks per quarter-note or SMPTE timecode).",
            "Followed by one or more 'MTrk' (0x4D54726B) track chunks with valid declared byte lengths.",
        ),
    ),
    "WEBVTT": AudioStandardSpec(
        format_id="WEBVTT",
        name="Web Video Text Tracks (WebVTT)",
        mime_types=("text/vtt",),
        extensions=(".vtt", ".webvtt"),
        category="timed_text",
        creating_body="World Wide Web Consortium (W3C) & WHATWG",
        maintaining_body="W3C Timed Text Working Group",
        standard_ids=(
            "W3C WebVTT: The Web Video Text Tracks Format (Candidate Recommendation)",
            "IETF RFC 8216 (HTTP Live Streaming Timed Text)",
        ),
        spec_url="https://www.w3.org/TR/webvtt1/",
        magic_description="UTF-8 text starting with 'WEBVTT' signature line followed by blank line and timestamp cues",
        supported_encodings=("UTF-8 Timed Cue Blocks (HH:MM:SS.mmm --> HH:MM:SS.mmm)",),
        supports_multichannel=False,
        supports_lossless=True,
        metadata_standards=("W3C WebVTT Header Metadata", "NOTE & STYLE blocks", "Voice spans <v Speaker>"),
        structural_rules=(
            "UTF-8 encoded text beginning with 'WEBVTT' (optionally preceded by UTF-8 BOM 0xEFBBBF).",
            "Character immediately following 'WEBVTT' must be a newline, space, or tab.",
            "Cue timings must follow '[HH:]MM:SS.mmm --> [HH:]MM:SS.mmm' with end_time > start_time.",
        ),
    ),
}

_EXTENSION_TO_FORMAT: dict[str, str] = {}
for _fmt_id, _spec in AUDIO_STANDARDS_REGISTRY.items():
    for _ext in _spec.extensions:
        _EXTENSION_TO_FORMAT[_ext.lower()] = _fmt_id
_EXTENSION_TO_FORMAT["opus"] = "OGG"
_EXTENSION_TO_FORMAT[".opus"] = "OGG"


def get_audio_standard_spec(format_id_or_ext: str) -> AudioStandardSpec | None:
    """Resolve a format ID (`WAV`, `FLAC`, `OGG`, `OPUS`, `AIFF`, `MIDI`, `WEBVTT`) or file extension to its spec."""
    key = format_id_or_ext.strip().upper()
    if key == "OPUS":
        return AUDIO_STANDARDS_REGISTRY["OGG"]
    if key == "AIFC":
        return AUDIO_STANDARDS_REGISTRY["AIFF"]
    if key == "VTT":
        return AUDIO_STANDARDS_REGISTRY["WEBVTT"]
    if key in AUDIO_STANDARDS_REGISTRY:
        return AUDIO_STANDARDS_REGISTRY[key]
    ext = format_id_or_ext.strip().lower()
    if not ext.startswith("."):
        ext = f".{ext}"
    fmt = _EXTENSION_TO_FORMAT.get(ext)
    return AUDIO_STANDARDS_REGISTRY.get(fmt) if fmt else None


def _read_extended_80bit_float(raw10: bytes) -> float:
    """Decode an 80-bit IEEE 754 extended precision float used in AIFF COMM chunks."""
    if len(raw10) != 10:
        return 0.0
    expon, hi_mant, lo_mant = struct.unpack(">HII", raw10)
    sign = -1.0 if (expon & 0x8000) else 1.0
    expon &= 0x7FFF
    if expon == 0 and hi_mant == 0 and lo_mant == 0:
        return 0.0
    if expon == 0x7FFF:
        return float("inf") * sign
    expon -= 16383
    value = hi_mant * (2.0 ** (expon - 31)) + lo_mant * (2.0 ** (expon - 63))
    return sign * value


def _detect_format(data: bytes, filename_hint: str = "") -> tuple[str | None, str]:
    """Detect audio/MIDI/caption format from magic bytes first, then filename extension hint."""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "WAV", "magic_bytes"
    if len(data) >= 4 and data[:4] == b"fLaC":
        return "FLAC", "magic_bytes"
    if len(data) >= 4 and data[:4] == b"OggS":
        return "OGG", "magic_bytes"
    if len(data) >= 12 and data[:4] == b"FORM" and data[8:12] in (b"AIFF", b"AIFC"):
        return "AIFF", "magic_bytes"
    if len(data) >= 4 and data[:4] == b"MThd":
        return "MIDI", "magic_bytes"

    stripped = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    if stripped.startswith(b"WEBVTT"):
        return "WEBVTT", "magic_bytes"

    if filename_hint:
        ext = Path(filename_hint).suffix.lower()
        if ext in _EXTENSION_TO_FORMAT:
            return _EXTENSION_TO_FORMAT[ext], "filename_extension"

    return None, "unknown"


def _validate_wav(data: bytes, findings: list[AudioStandardFinding]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WAV_INVALID_RIFF_HEADER",
                clause="Microsoft/IBM RIFF WAVE Section 2 & EBU Tech 3285",
                message="Missing or corrupted 12-byte 'RIFF....WAVE' container header.",
            )
        )
        return summary

    riff_chunk_size = struct.unpack("<I", data[4:8])[0]
    summary["riff_declared_size"] = riff_chunk_size
    if riff_chunk_size + 8 > len(data):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WAV_TRUNCATED_RIFF_CONTAINER",
                clause="RIFF Specification 1.0",
                message=f"Declared RIFF size ({riff_chunk_size + 8} bytes) exceeds actual file size ({len(data)} bytes).",
            )
        )

    offset = 12
    chunks_seen: list[str] = []
    fmt_found = False
    data_found = False

    while offset + 8 <= len(data):
        chunk_id_bytes = data[offset : offset + 4]
        chunk_id = chunk_id_bytes.decode("latin-1", errors="replace")
        chunk_size = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
        chunks_seen.append(chunk_id)
        payload_start = offset + 8
        payload_end = payload_start + chunk_size

        if payload_end > len(data):
            findings.append(
                AudioStandardFinding(
                    severity="error",
                    code="WAV_CHUNK_OUT_OF_BOUNDS",
                    clause="RIFF Chunk Framing",
                    message=f"Chunk '{chunk_id}' declares {chunk_size} bytes, exceeding buffer end ({len(data)} bytes).",
                )
            )
            break

        if chunk_id == "fmt ":
            fmt_found = True
            if chunk_size < 16:
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="WAV_FMT_TOO_SHORT",
                        clause="RIFF WAVE fmt Chunk",
                        message=f"'fmt ' chunk must be at least 16 bytes (got {chunk_size}).",
                    )
                )
            else:
                fmt_tag, channels, sample_rate, byte_rate, block_align, bits_per_sample = struct.unpack(
                    "<HHIIHH", data[payload_start : payload_start + 16]
                )
                summary.update(
                    {
                        "audio_format_tag": fmt_tag,
                        "channels": channels,
                        "sample_rate": sample_rate,
                        "byte_rate": byte_rate,
                        "block_align": block_align,
                        "bits_per_sample": bits_per_sample,
                    }
                )
                if fmt_tag not in (1, 3, 0xFFFE):
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="WAV_UNSUPPORTED_FORMAT_TAG",
                            clause="RFC 2361 WAVE Format Registry",
                            message=f"Unsupported or invalid WAVE wFormatTag=0x{fmt_tag:04X} (expected 0x0001 PCM, 0x0003 IEEE Float, or 0xFFFE Extensible).",
                        )
                    )
                if channels < 1:
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="WAV_INVALID_CHANNELS",
                            clause="RIFF WAVE fmt Chunk",
                            message=f"nChannels must be >= 1 (got {channels}).",
                        )
                    )
                if sample_rate <= 0:
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="WAV_INVALID_SAMPLE_RATE",
                            clause="RIFF WAVE fmt Chunk",
                            message=f"nSamplesPerSec must be > 0 (got {sample_rate}).",
                        )
                    )
                if bits_per_sample not in (8, 16, 24, 32, 64):
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="WAV_INVALID_BIT_DEPTH",
                            clause="RIFF WAVE fmt Chunk",
                            message=f"wBitsPerSample={bits_per_sample} is not a standard PCM/Float bit depth.",
                        )
                    )
                expected_align = channels * (bits_per_sample // 8) if bits_per_sample >= 8 else 0
                if expected_align and block_align != expected_align:
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="WAV_BLOCK_ALIGN_MISMATCH",
                            clause="RIFF WAVE fmt Chunk",
                            message=f"nBlockAlign={block_align} does not match channels * bits_per_sample / 8 ({expected_align}).",
                        )
                    )
                expected_byte_rate = sample_rate * expected_align
                if expected_byte_rate and byte_rate != expected_byte_rate:
                    findings.append(
                        AudioStandardFinding(
                            severity="warning",
                            code="WAV_BYTE_RATE_MISMATCH",
                            clause="RIFF WAVE fmt Chunk",
                            message=f"nAvgBytesPerSec={byte_rate} does not match sample_rate * block_align ({expected_byte_rate}).",
                        )
                    )
        elif chunk_id == "data":
            data_found = True
            summary["data_bytes"] = chunk_size
            if not fmt_found:
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="WAV_DATA_BEFORE_FMT",
                        clause="RIFF WAVE Ordering Rule",
                        message="'data' chunk appeared before mandatory 'fmt ' chunk.",
                    )
                )
        elif chunk_id == "bext":
            summary["has_bwf_bext"] = True

        # RIFF word-alignment padding byte
        offset = payload_end + (chunk_size % 2)

    summary["chunks"] = chunks_seen
    if not fmt_found:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WAV_MISSING_FMT_CHUNK",
                clause="RIFF WAVE Specification",
                message="Mandatory 'fmt ' chunk is missing.",
            )
        )
    if not data_found:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WAV_MISSING_DATA_CHUNK",
                clause="RIFF WAVE Specification",
                message="Mandatory 'data' chunk is missing.",
            )
        )
    return summary


def _validate_flac(data: bytes, findings: list[AudioStandardFinding]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if len(data) < 4 or data[:4] != b"fLaC":
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="FLAC_INVALID_MAGIC",
                clause="IETF RFC 9639 Section 6",
                message="Missing 4-byte 'fLaC' (0x664C6143) stream marker.",
            )
        )
        return summary

    if len(data) < 42:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="FLAC_TRUNCATED_STREAMINFO",
                clause="IETF RFC 9639 Section 8.2",
                message=f"FLAC stream is shorter than mandatory 42-byte header + STREAMINFO block (got {len(data)} bytes).",
            )
        )
        return summary

    block_header = data[4]
    is_last = bool(block_header & 0x80)
    block_type = block_header & 0x7F
    block_len = (data[5] << 16) | (data[6] << 8) | data[7]

    if block_type != 0:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="FLAC_FIRST_BLOCK_NOT_STREAMINFO",
                clause="IETF RFC 9639 Section 8.1",
                message=f"First metadata block must be STREAMINFO (type 0), got type {block_type}.",
            )
        )
        return summary

    if block_len != 34:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="FLAC_INVALID_STREAMINFO_LENGTH",
                clause="IETF RFC 9639 Section 8.2",
                message=f"STREAMINFO block length must be 34 bytes (got {block_len}).",
            )
        )
        return summary

    si = data[8:42]
    min_block_size, max_block_size = struct.unpack(">HH", si[0:4])
    min_frame_size = (si[4] << 16) | (si[5] << 8) | si[6]
    max_frame_size = (si[7] << 16) | (si[8] << 8) | si[9]
    packed_64 = struct.unpack(">Q", si[10:18])[0]
    sample_rate = (packed_64 >> 44) & 0xFFFFF
    channels = ((packed_64 >> 41) & 0x07) + 1
    bits_per_sample = ((packed_64 >> 36) & 0x1F) + 1
    total_samples = packed_64 & 0xFFFFFFFFF
    md5_hex = si[18:34].hex()

    summary.update(
        {
            "min_block_size": min_block_size,
            "max_block_size": max_block_size,
            "min_frame_size": min_frame_size,
            "max_frame_size": max_frame_size,
            "sample_rate": sample_rate,
            "channels": channels,
            "bits_per_sample": bits_per_sample,
            "total_samples": total_samples,
            "md5_signature": md5_hex,
            "is_last_metadata_block": is_last,
        }
    )

    if sample_rate == 0 or sample_rate > 655350:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="FLAC_INVALID_SAMPLE_RATE",
                clause="IETF RFC 9639 Section 8.2",
                message=f"Invalid STREAMINFO sample rate {sample_rate} Hz (must be 1..655350 Hz).",
            )
        )
    if min_block_size < 16 or max_block_size < min_block_size:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="FLAC_INVALID_BLOCK_SIZE",
                clause="IETF RFC 9639 Section 8.2",
                message=f"Invalid block size bounds: min={min_block_size}, max={max_block_size} (RFC 9639 requires min >= 16).",
            )
        )
    return summary


def _validate_ogg(data: bytes, findings: list[AudioStandardFinding]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if len(data) < 27 or data[:4] != b"OggS":
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="OGG_INVALID_CAPTURE_PATTERN",
                clause="IETF RFC 3533 Section 6",
                message="Missing 4-byte 'OggS' capture pattern or truncated Ogg page header.",
            )
        )
        return summary

    version = data[4]
    header_type = data[5]
    granule_pos = struct.unpack("<Q", data[6:14])[0]
    serial_no, page_seq, crc32_val, page_segments = struct.unpack("<IIIB", data[14:27])

    summary.update(
        {
            "stream_structure_version": version,
            "header_type_flag": header_type,
            "is_bos": bool(header_type & 0x02),
            "granule_position": granule_pos,
            "bitstream_serial_number": serial_no,
            "page_sequence_number": page_seq,
            "crc32": f"0x{crc32_val:08X}",
            "page_segments": page_segments,
        }
    )

    if version != 0:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="OGG_UNSUPPORTED_VERSION",
                clause="IETF RFC 3533 Section 6",
                message=f"stream_structure_version must be 0 (got {version}).",
            )
        )
    if not (header_type & 0x02):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="OGG_MISSING_BOS_FLAG",
                clause="IETF RFC 3533 Section 6",
                message="First Ogg page does not have the Beginning-of-Stream (BOS, 0x02) flag set.",
            )
        )

    seg_table_end = 27 + page_segments
    if len(data) < seg_table_end:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="OGG_TRUNCATED_SEGMENT_TABLE",
                clause="IETF RFC 3533 Section 6",
                message="Ogg page truncated inside segment table.",
            )
        )
        return summary

    payload_size = sum(data[27:seg_table_end])
    payload_end = seg_table_end + payload_size
    if len(data) < payload_end:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="OGG_TRUNCATED_PAGE_PAYLOAD",
                clause="IETF RFC 3533 Section 6",
                message=f"Ogg page declares {payload_size} payload bytes, but buffer ends early.",
            )
        )
        return summary

    packet = data[seg_table_end:payload_end]
    if packet.startswith(b"OpusHead"):
        summary["codec"] = "Opus"
        if len(packet) < 19:
            findings.append(
                AudioStandardFinding(
                    severity="error",
                    code="OPUS_HEAD_TOO_SHORT",
                    clause="IETF RFC 7845 Section 5.1",
                    message=f"OpusHead identification header must be at least 19 bytes (got {len(packet)}).",
                )
            )
        else:
            opus_ver = packet[8]
            channels = packet[9]
            pre_skip, input_sr, output_gain, mapping_family = struct.unpack("<HIhB", packet[10:19])
            summary.update(
                {
                    "opus_version": opus_ver,
                    "channels": channels,
                    "pre_skip": pre_skip,
                    "input_sample_rate": input_sr,
                    "output_gain_db": round(output_gain / 256.0, 2),
                    "channel_mapping_family": mapping_family,
                }
            )
            if channels == 0:
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="OPUS_INVALID_CHANNELS",
                        clause="IETF RFC 7845 Section 5.1",
                        message="OpusHead channel count cannot be 0.",
                    )
                )
    elif packet.startswith(b"\x01vorbis"):
        summary["codec"] = "Vorbis"
        if len(packet) < 30:
            findings.append(
                AudioStandardFinding(
                    severity="error",
                    code="VORBIS_ID_HEADER_TOO_SHORT",
                    clause="Xiph.Org Vorbis I Section 4.2.2",
                    message=f"Vorbis identification header must be 30 bytes (got {len(packet)}).",
                )
            )
        else:
            vorbis_ver, channels, sample_rate = struct.unpack("<IBI", packet[7:16])
            summary.update(
                {
                    "vorbis_version": vorbis_ver,
                    "channels": channels,
                    "sample_rate": sample_rate,
                }
            )
            if vorbis_ver != 0 or channels == 0 or sample_rate == 0:
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="VORBIS_INVALID_ID_PARAMS",
                        clause="Xiph.Org Vorbis I Section 4.2.2",
                        message="Invalid Vorbis version, channel count, or sample rate in identification header.",
                    )
                )
    else:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="OGG_UNRECOGNIZED_CODEC_HEADER",
                clause="IETF RFC 7845 / Vorbis I",
                message="First Ogg BOS packet does not contain a valid 'OpusHead' or '\\x01vorbis' identification header.",
            )
        )
    return summary


def _validate_aiff(data: bytes, findings: list[AudioStandardFinding]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if len(data) < 12 or data[:4] != b"FORM" or data[8:12] not in (b"AIFF", b"AIFC"):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="AIFF_INVALID_FORM_HEADER",
                clause="Apple AIFF v1.3 / EA IFF 85",
                message="Missing 12-byte 'FORM....AIFF' or 'FORM....AIFC' container header.",
            )
        )
        return summary

    form_size = struct.unpack(">I", data[4:8])[0]
    form_type = data[8:12].decode("ascii")
    summary["form_type"] = form_type
    summary["form_declared_size"] = form_size

    if form_size + 8 > len(data):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="AIFF_TRUNCATED_FORM_CONTAINER",
                clause="EA IFF 85 Section 2",
                message=f"Declared FORM size ({form_size + 8}) exceeds file byte length ({len(data)}).",
            )
        )

    offset = 12
    chunks_seen: list[str] = []
    comm_found = False
    ssnd_found = False
    num_sample_frames = 0

    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4].decode("latin-1", errors="replace")
        chunk_size = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        chunks_seen.append(chunk_id)
        payload_start = offset + 8
        payload_end = payload_start + chunk_size

        if payload_end > len(data):
            findings.append(
                AudioStandardFinding(
                    severity="error",
                    code="AIFF_CHUNK_OUT_OF_BOUNDS",
                    clause="Apple AIFF v1.3",
                    message=f"Chunk '{chunk_id}' declares {chunk_size} bytes, exceeding buffer length ({len(data)}).",
                )
            )
            break

        if chunk_id == "COMM":
            comm_found = True
            if chunk_size < 18:
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="AIFF_COMM_TOO_SHORT",
                        clause="Apple AIFF v1.3 Section 8",
                        message=f"'COMM' chunk must be at least 18 bytes (got {chunk_size}).",
                    )
                )
            else:
                channels, num_sample_frames, sample_size = struct.unpack(
                    ">hIh", data[payload_start : payload_start + 8]
                )
                sample_rate = _read_extended_80bit_float(data[payload_start + 8 : payload_start + 18])
                summary.update(
                    {
                        "channels": channels,
                        "num_sample_frames": num_sample_frames,
                        "sample_size": sample_size,
                        "sample_rate": round(sample_rate, 2),
                    }
                )
                if channels < 1 or sample_size < 1 or sample_rate <= 0:
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="AIFF_INVALID_COMM_PARAMS",
                            clause="Apple AIFF v1.3 Section 8",
                            message=f"Invalid COMM parameters (channels={channels}, sample_size={sample_size}, sample_rate={sample_rate}).",
                        )
                    )
        elif chunk_id == "SSND":
            ssnd_found = True
            if chunk_size < 8:
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="AIFF_SSND_TOO_SHORT",
                        clause="Apple AIFF v1.3 Section 9",
                        message="'SSND' chunk must contain at least 8 bytes (offset + blockSize).",
                    )
                )
            else:
                ssnd_offset, ssnd_block_size = struct.unpack(">II", data[payload_start : payload_start + 8])
                summary["ssnd_offset"] = ssnd_offset
                summary["ssnd_block_size"] = ssnd_block_size
                summary["sound_data_bytes"] = chunk_size - 8

        offset = payload_end + (chunk_size % 2)

    summary["chunks"] = chunks_seen
    if not comm_found:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="AIFF_MISSING_COMM_CHUNK",
                clause="Apple AIFF v1.3 Section 8",
                message="Mandatory 'COMM' chunk is missing.",
            )
        )
    if num_sample_frames > 0 and not ssnd_found:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="AIFF_MISSING_SSND_CHUNK",
                clause="Apple AIFF v1.3 Section 9",
                message="Mandatory 'SSND' chunk is missing when numSampleFrames > 0.",
            )
        )
    return summary


def _validate_midi(data: bytes, findings: list[AudioStandardFinding]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if len(data) < 14 or data[:4] != b"MThd":
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="MIDI_INVALID_MTHD_HEADER",
                clause="MMA SMF 1.0 Specification",
                message="Missing 14-byte 'MThd' Standard MIDI File header chunk.",
            )
        )
        return summary

    header_len = struct.unpack(">I", data[4:8])[0]
    if header_len < 6 or 8 + header_len > len(data):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="MIDI_INVALID_HEADER_LENGTH",
                clause="MMA SMF 1.0 Header Chunk",
                message=f"Invalid MThd header length {header_len} (must be >= 6 and fit in file).",
            )
        )
        return summary

    fmt, ntrks, division = struct.unpack(">HHH", data[8:14])
    summary.update(
        {
            "header_length": header_len,
            "format": fmt,
            "declared_tracks": ntrks,
            "division": division,
        }
    )

    if fmt not in (0, 1, 2):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="MIDI_INVALID_FORMAT",
                clause="MMA SMF 1.0 Header Chunk",
                message=f"SMF format must be 0, 1, or 2 (got {fmt}).",
            )
        )
    if fmt == 0 and ntrks != 1:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="MIDI_FORMAT0_TRACK_COUNT",
                clause="MMA SMF 1.0 Header Chunk",
                message=f"SMF Format 0 requires exactly 1 track (got {ntrks}).",
            )
        )
    if division == 0:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="MIDI_ZERO_DIVISION",
                clause="MMA SMF 1.0 Header Chunk",
                message="MIDI time division cannot be 0.",
            )
        )

    offset = 8 + header_len
    actual_tracks = 0
    while offset < len(data):
        if offset + 8 > len(data):
            findings.append(
                AudioStandardFinding(
                    severity="error",
                    code="MIDI_TRUNCATED_CHUNK_HEADER",
                    clause="MMA SMF 1.0 Track Chunk",
                    message="Truncated chunk header at end of MIDI file.",
                )
            )
            break
        chunk_type = data[offset : offset + 4]
        chunk_len = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        if offset + 8 + chunk_len > len(data):
            findings.append(
                AudioStandardFinding(
                    severity="error",
                    code="MIDI_TRACK_OUT_OF_BOUNDS",
                    clause="MMA SMF 1.0 Track Chunk",
                    message=f"MTrk chunk declares {chunk_len} bytes, exceeding buffer length ({len(data)}).",
                )
            )
            break
        if chunk_type == b"MTrk":
            actual_tracks += 1
        offset += 8 + chunk_len

    summary["actual_tracks"] = actual_tracks
    if actual_tracks == 0 or actual_tracks != ntrks:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="MIDI_TRACK_COUNT_MISMATCH",
                clause="MMA SMF 1.0 Specification",
                message=f"MThd declared {ntrks} tracks, but parsed {actual_tracks} MTrk chunks.",
            )
        )
    return summary


_VTT_CUE_RE = re.compile(
    r"^\s*(?:(\d{2,}):)?([0-5]\d):([0-5]\d\.\d{3})\s+-->\s+(?:(\d{2,}):)?([0-5]\d):([0-5]\d\.\d{3})(?:\s+.*)?$"
)


def _vtt_ts_to_sec(hours: str | None, minutes: str, seconds: str) -> float:
    h = int(hours) if hours else 0
    return h * 3600.0 + int(minutes) * 60.0 + float(seconds)


def _validate_webvtt(data: bytes, findings: list[AudioStandardFinding]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WEBVTT_INVALID_UTF8",
                clause="W3C WebVTT Section 4.1",
                message="WebVTT stream is not valid UTF-8.",
            )
        )
        return summary

    lines = text.splitlines()
    if not lines or not lines[0].startswith("WEBVTT"):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WEBVTT_MISSING_SIGNATURE",
                clause="W3C WebVTT Section 4.1",
                message="First line must start with 'WEBVTT'.",
            )
        )
        return summary

    first_line = lines[0]
    if len(first_line) > 6 and first_line[6] not in (" ", "\t"):
        findings.append(
            AudioStandardFinding(
                severity="error",
                code="WEBVTT_INVALID_SIGNATURE_CHAR",
                clause="W3C WebVTT Section 4.1",
                message="Character immediately following 'WEBVTT' must be a space, tab, or line break.",
            )
        )

    cue_count = 0
    invalid_cues = 0
    for idx, line in enumerate(lines[1:], start=2):
        if "-->" in line:
            m = _VTT_CUE_RE.match(line)
            if not m:
                invalid_cues += 1
                findings.append(
                    AudioStandardFinding(
                        severity="error",
                        code="WEBVTT_MALFORMED_TIMING_LINE",
                        clause="W3C WebVTT Section 4.3",
                        message=f"Line {idx}: malformed cue timestamp syntax '{line.strip()}'.",
                    )
                )
            else:
                start_s = _vtt_ts_to_sec(m.group(1), m.group(2), m.group(3))
                end_s = _vtt_ts_to_sec(m.group(4), m.group(5), m.group(6))
                if end_s <= start_s:
                    invalid_cues += 1
                    findings.append(
                        AudioStandardFinding(
                            severity="error",
                            code="WEBVTT_NON_INCREASING_CUE_TIME",
                            clause="W3C WebVTT Section 4.3",
                            message=f"Line {idx}: cue end timestamp ({end_s:.3f}s) must be greater than start ({start_s:.3f}s).",
                        )
                    )
                else:
                    cue_count += 1

    summary["cue_count"] = cue_count
    summary["invalid_cues"] = invalid_cues
    if cue_count == 0 and invalid_cues == 0:
        findings.append(
            AudioStandardFinding(
                severity="warning",
                code="WEBVTT_NO_CUES",
                clause="W3C WebVTT Section 4.1",
                message="WebVTT file contains no timed cues.",
            )
        )
    return summary


def validate_audio_standard(
    source: str | Path | bytes,
    filename_hint: str = "",
) -> AudioValidationReport:
    """Validate an audio, MIDI, or WebVTT file or byte buffer against its governing specification."""
    if isinstance(source, bytes):
        data = source
        hint = filename_hint
    else:
        path = Path(source)
        hint = filename_hint or path.name
        data = path.read_bytes()

    fmt_id, detected_by = _detect_format(data, hint)
    if fmt_id is None or fmt_id not in AUDIO_STANDARDS_REGISTRY:
        return AudioValidationReport(
            format_id="UNKNOWN",
            standard_name="Unrecognized Audio/Timed-Text Format",
            maintaining_body="Unknown",
            standard_ids=[],
            valid=False,
            byte_length=len(data),
            detected_by=detected_by,
            structure_summary={},
            findings=[
                AudioStandardFinding(
                    severity="error",
                    code="AUDIO_UNRECOGNIZED_FORMAT",
                    clause="Sonic Synthesis Format Detection",
                    message="Could not identify a valid WAV, FLAC, OGG/OPUS, AIFF, MIDI, or WEBVTT header.",
                )
            ],
        )

    spec = AUDIO_STANDARDS_REGISTRY[fmt_id]
    findings: list[AudioStandardFinding] = []
    if fmt_id == "WAV":
        summary = _validate_wav(data, findings)
    elif fmt_id == "FLAC":
        summary = _validate_flac(data, findings)
    elif fmt_id == "OGG":
        summary = _validate_ogg(data, findings)
    elif fmt_id == "AIFF":
        summary = _validate_aiff(data, findings)
    elif fmt_id == "MIDI":
        summary = _validate_midi(data, findings)
    elif fmt_id == "WEBVTT":
        summary = _validate_webvtt(data, findings)
    else:
        summary = {}

    has_errors = any(f.severity == "error" for f in findings)
    return AudioValidationReport(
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
