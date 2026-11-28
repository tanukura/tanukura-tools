"""Comprehensive test suite for Sonic Synthesis (`sonic-synthesis`)."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from sonic_synthesis import (
    AUDIO_STANDARDS_REGISTRY,
    analyze_audio,
    audio_analyze,
    audio_edit,
    audio_midi_create,
    audio_render_feedback,
    audio_standards_info,
    audio_synthesize,
    audio_validate,
    edit_audio,
    generate_midi,
    get_audio_standard_spec,
    get_toolset,
    install_into_code_puppy,
    render_audio_visual_feedback,
    render_midi_to_wav,
    synthesize_audio,
    validate_audio_standard,
)
from sonic_synthesis.cli import app

runner = CliRunner()


# ---------------------------------------------------------------------------
# 1. Standards Registry & Binary Compliance Tests (All 6 Standards)
# ---------------------------------------------------------------------------


def test_standards_registry_covers_all_six_formats() -> None:
    expected = {"WAV", "FLAC", "OGG", "AIFF", "MIDI", "WEBVTT"}
    assert set(AUDIO_STANDARDS_REGISTRY.keys()) == expected
    for fmt_id, spec in AUDIO_STANDARDS_REGISTRY.items():
        assert spec.format_id == fmt_id
        assert len(spec.standard_ids) >= 1
        assert len(spec.structural_rules) >= 3
        dumped = spec.to_dict()
        assert dumped["format_id"] == fmt_id

    # Check extension and alias resolution (including OPUS -> OGG)
    assert get_audio_standard_spec("OPUS") == AUDIO_STANDARDS_REGISTRY["OGG"]
    assert get_audio_standard_spec(".opus") == AUDIO_STANDARDS_REGISTRY["OGG"]
    assert get_audio_standard_spec(".wav") == AUDIO_STANDARDS_REGISTRY["WAV"]
    assert get_audio_standard_spec(".flac") == AUDIO_STANDARDS_REGISTRY["FLAC"]
    assert get_audio_standard_spec(".aiff") == AUDIO_STANDARDS_REGISTRY["AIFF"]
    assert get_audio_standard_spec(".mid") == AUDIO_STANDARDS_REGISTRY["MIDI"]
    assert get_audio_standard_spec(".vtt") == AUDIO_STANDARDS_REGISTRY["WEBVTT"]
    assert get_audio_standard_spec("NONEXISTENT") is None


def test_validate_wav_valid_and_corrupted(tmp_path: Path) -> None:
    wav_path = tmp_path / "valid.wav"
    synthesize_audio(wav_path, waveform="sine", frequency_hz=440.0, duration_sec=0.25)
    rep = validate_audio_standard(wav_path)
    assert rep.valid is True
    assert rep.format_id == "WAV"
    assert rep.structure_summary["sample_rate"] == 44100
    assert rep.structure_summary["channels"] == 1
    assert rep.structure_summary["bits_per_sample"] == 16

    # Corrupted WAV: bad block_align and truncated RIFF size
    bad_wav = bytearray(wav_path.read_bytes())
    struct.pack_into("<H", bad_wav, 32, 99)  # corrupt block_align in fmt chunk
    bad_rep = validate_audio_standard(bytes(bad_wav), filename_hint="corrupt.wav")
    assert bad_rep.valid is False
    assert any(f.code == "WAV_BLOCK_ALIGN_MISMATCH" for f in bad_rep.findings)


def test_validate_flac_valid_and_corrupted() -> None:
    # Build a standards-compliant 42-byte RFC 9639 FLAC header + STREAMINFO block
    # sample_rate=48000, channels=2 (stored as 1), bps=24 (stored as 23), total_samples=96000
    packed_64 = (48000 << 44) | ((2 - 1) << 41) | ((24 - 1) << 36) | 96000
    md5_bytes = bytes(range(16))
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + b"\x00\x00\x10\x00\x10\x00"
        + struct.pack(">Q", packed_64)
        + md5_bytes
    )
    flac_bytes = b"fLaC" + bytes([0x80, 0x00, 0x00, 34]) + streaminfo
    rep = validate_audio_standard(flac_bytes, filename_hint="sample.flac")
    assert rep.valid is True
    assert rep.format_id == "FLAC"
    assert rep.structure_summary["sample_rate"] == 48000
    assert rep.structure_summary["channels"] == 2
    assert rep.structure_summary["bits_per_sample"] == 24
    assert rep.structure_summary["total_samples"] == 96000
    assert rep.structure_summary["md5_signature"] == md5_bytes.hex()

    # Corrupted FLAC: first block not STREAMINFO (type 4 instead of 0)
    corrupt_flac = b"fLaC" + bytes([0x84, 0x00, 0x00, 34]) + streaminfo
    bad_rep = validate_audio_standard(corrupt_flac, filename_hint="bad.flac")
    assert bad_rep.valid is False
    assert any(f.code == "FLAC_FIRST_BLOCK_NOT_STREAMINFO" for f in bad_rep.findings)


def test_validate_ogg_opus_and_vorbis_valid_and_corrupted() -> None:
    # Valid Ogg Opus BOS page (RFC 3533 + RFC 7845)
    opus_head = b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0)
    ogg_header = (
        b"OggS"
        + bytes([0, 0x02])  # version 0, BOS flag 0x02
        + struct.pack("<QIIIB", 0, 12345, 0, 0xABCDEF01, 1)
        + bytes([len(opus_head)])
    )
    ogg_opus = ogg_header + opus_head
    rep = validate_audio_standard(ogg_opus, filename_hint="track.opus")
    assert rep.valid is True
    assert rep.format_id == "OGG"
    assert rep.structure_summary["codec"] == "Opus"
    assert rep.structure_summary["channels"] == 2
    assert rep.structure_summary["input_sample_rate"] == 48000

    # Valid Ogg Vorbis BOS page
    vorbis_id = b"\x01vorbis" + struct.pack("<IBIiiiBB", 0, 2, 44100, 0, 128000, 0, 0x88, 1)
    ogg_vorbis = (
        b"OggS"
        + bytes([0, 0x02])
        + struct.pack("<QIIIB", 0, 54321, 0, 0x11223344, 1)
        + bytes([len(vorbis_id)])
        + vorbis_id
    )
    v_rep = validate_audio_standard(ogg_vorbis, filename_hint="track.ogg")
    assert v_rep.valid is True
    assert v_rep.structure_summary["codec"] == "Vorbis"
    assert v_rep.structure_summary["sample_rate"] == 44100

    # Corrupted Ogg: missing BOS flag and unknown codec packet
    bad_ogg = (
        b"OggS"
        + bytes([0, 0x00])  # missing BOS flag
        + struct.pack("<QIIIB", 0, 1, 0, 0, 1)
        + bytes([8])
        + b"BADCODEC"
    )
    bad_rep = validate_audio_standard(bad_ogg, filename_hint="bad.ogg")
    assert bad_rep.valid is False
    codes = {f.code for f in bad_rep.findings}
    assert "OGG_MISSING_BOS_FLAG" in codes
    assert "OGG_UNRECOGNIZED_CODEC_HEADER" in codes


def test_validate_aiff_valid_and_corrupted(tmp_path: Path) -> None:
    aiff_path = tmp_path / "tone.aiff"
    synthesize_audio(aiff_path, waveform="triangle", frequency_hz=523.25, duration_sec=0.2, sample_rate=44100)
    rep = validate_audio_standard(aiff_path)
    assert rep.valid is True
    assert rep.format_id == "AIFF"
    assert rep.structure_summary["sample_rate"] == 44100.0
    assert rep.structure_summary["channels"] == 1
    assert rep.structure_summary["sample_size"] == 16

    # Corrupted AIFF: missing COMM chunk
    bad_aiff = b"FORM" + struct.pack(">I", 4) + b"AIFF"
    bad_rep = validate_audio_standard(bad_aiff, filename_hint="corrupt.aiff")
    assert bad_rep.valid is False
    assert any(f.code == "AIFF_MISSING_COMM_CHUNK" for f in bad_rep.findings)


def test_validate_midi_valid_and_corrupted(tmp_path: Path) -> None:
    mid_path = tmp_path / "song.mid"
    generate_midi(mid_path, tempo_bpm=128)
    rep = validate_audio_standard(mid_path)
    assert rep.valid is True
    assert rep.format_id == "MIDI"
    assert rep.structure_summary["format"] == 0
    assert rep.structure_summary["actual_tracks"] == 1

    # Corrupted MIDI: Format 0 claiming 3 tracks with only 0 actual tracks
    bad_mid = b"MThd" + struct.pack(">IHHH", 6, 0, 3, 480)
    bad_rep = validate_audio_standard(bad_mid, filename_hint="bad.mid")
    assert bad_rep.valid is False
    codes = {f.code for f in bad_rep.findings}
    assert "MIDI_FORMAT0_TRACK_COUNT" in codes
    assert "MIDI_TRACK_COUNT_MISMATCH" in codes


def test_validate_webvtt_valid_and_corrupted() -> None:
    valid_vtt = (
        b"WEBVTT - Tanukura Captions\n\n"
        b"00:00:00.500 --> 00:00:02.000\n"
        b"Hello from Sonic Synthesis!\n\n"
        b"00:00:02.500 --> 00:00:04.250\n"
        b"Standards-governed timed text.\n"
    )
    rep = validate_audio_standard(valid_vtt, filename_hint="captions.vtt")
    assert rep.valid is True
    assert rep.format_id == "WEBVTT"
    assert rep.structure_summary["cue_count"] == 2

    # Corrupted WebVTT: non-increasing cue timestamps
    bad_vtt = (
        b"WEBVTT\n\n"
        b"00:00:05.000 --> 00:00:02.000\n"
        b"Backwards time cue\n"
    )
    bad_rep = validate_audio_standard(bad_vtt, filename_hint="bad.vtt")
    assert bad_rep.valid is False
    assert any(f.code == "WEBVTT_NON_INCREASING_CUE_TIME" for f in bad_rep.findings)


# ---------------------------------------------------------------------------
# 2. Waveform Synthesis & Acoustic Analysis Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "waveform",
    ["sine", "square", "sawtooth", "triangle", "white_noise", "chirp", "chord"],
)
def test_synthesize_all_waveforms(tmp_path: Path, waveform: str) -> None:
    out_wav = tmp_path / f"synth_{waveform}.wav"
    res = synthesize_audio(
        out_wav,
        waveform=waveform,
        frequency_hz=440.0,
        end_frequency_hz=880.0,
        duration_sec=0.3,
        sample_rate=22050,
        channels=1,
        bit_depth=16,
        amplitude=0.75,
    )
    assert out_wav.exists()
    assert res.format_id == "WAV"
    assert res.waveform == waveform
    assert res.analysis.valid_standard is True
    assert math.isclose(res.duration_sec, 0.3, rel_tol=0.02)
    assert res.peak_dbfs > -6.0
    assert res.rms_dbfs > -20.0
    assert res.integrated_lufs > -30.0
    if waveform == "sine":
        assert abs(res.analysis.dominant_frequency_hz - 440.0) <= 5.0


# ---------------------------------------------------------------------------
# 3. Deterministic DSP Editing Tests
# ---------------------------------------------------------------------------


def test_dsp_editing_pipeline(tmp_path: Path) -> None:
    src_wav = tmp_path / "source.wav"
    synthesize_audio(
        src_wav,
        waveform="sine",
        frequency_hz=440.0,
        duration_sec=0.6,
        sample_rate=22050,
        amplitude=0.4,
        envelope_adsr=None,
    )

    overlay_wav = tmp_path / "overlay.wav"
    synthesize_audio(
        overlay_wav,
        waveform="sine",
        frequency_hz=660.0,
        duration_sec=0.6,
        sample_rate=22050,
        amplitude=0.2,
        envelope_adsr=None,
    )

    edited_wav = tmp_path / "edited.wav"
    edit_res = edit_audio(
        src_wav,
        edited_wav,
        operations=[
            {"op": "remove_dc_offset"},
            {"op": "trim", "start_sec": 0.1, "end_sec": 0.5},
            {"op": "fade", "fade_in_sec": 0.05, "fade_out_sec": 0.05},
            {"op": "mix", "overlay_path": str(overlay_wav), "gain_db": -6.0},
            {"op": "gain", "db": 1.5},
            {"op": "normalize", "target_dbfs": -1.0},
            {"op": "reverse"},
            {"op": "silence_pad", "pre_sec": 0.08, "post_sec": 0.08},
            {"op": "resample", "sample_rate": 16000, "channels": 2, "bit_depth": 16},
        ],
    )
    assert edited_wav.exists()
    assert len(edit_res.operations_applied) == 9
    after = edit_res.after_analysis
    assert after.valid_standard is True
    assert after.sample_rate == 16000
    assert after.channels == 2
    assert math.isclose(after.duration_sec, 0.56, abs_tol=0.02)
    assert math.isclose(after.peak_dbfs, -1.0, abs_tol=0.2)
    assert abs(after.dc_offset) < 0.01
    assert len(after.silence_intervals) >= 2


# ---------------------------------------------------------------------------
# 4. MIDI Generation & MIDI-to-WAV Rendering Tests
# ---------------------------------------------------------------------------


def test_midi_generation_and_wav_rendering(tmp_path: Path) -> None:
    mid_path = tmp_path / "triad.mid"
    wav_path = tmp_path / "triad.wav"
    notes = [
        {"pitch": 60, "start_beat": 0.0, "duration_beats": 0.5, "velocity": 100},
        {"pitch": 64, "start_beat": 0.5, "duration_beats": 0.5, "velocity": 105},
        {"pitch": 67, "start_beat": 1.0, "duration_beats": 0.5, "velocity": 110},
    ]
    res = generate_midi(
        mid_path,
        tempo_bpm=150,
        notes=notes,
        render_wav_path=wav_path,
        sample_rate=22050,
    )
    assert mid_path.exists()
    assert wav_path.exists()
    assert res.validation.valid is True
    assert res.note_count == 3
    assert res.wav_analysis is not None
    assert res.wav_analysis.valid_standard is True
    assert res.wav_analysis.peak_dbfs > -12.0

    # Also test standalone render_midi_to_wav and analyze_audio on MIDI
    mid_analysis = analyze_audio(mid_path)
    assert mid_analysis.format_id == "MIDI"
    assert mid_analysis.metadata["note_count"] == 3

    second_wav = tmp_path / "triad2.wav"
    wav_rep = render_midi_to_wav(mid_path, second_wav, sample_rate=22050)
    assert wav_rep.valid_standard is True


# ---------------------------------------------------------------------------
# 5. 3-Panel Visual Feedback Sheet PNG Tests
# ---------------------------------------------------------------------------


def test_render_audio_visual_feedback_png(tmp_path: Path) -> None:
    wav_path = tmp_path / "feedback_test.wav"
    synthesize_audio(wav_path, waveform="chord", frequency_hz=440.0, duration_sec=0.4, sample_rate=22050)
    preview_png = tmp_path / "feedback_test.png"

    fb = render_audio_visual_feedback(
        wav_path,
        width=900,
        height=480,
        save_preview_path=preview_png,
    )
    assert preview_png.exists()
    assert isinstance(fb["png_bytes"], bytes)
    assert fb["png_bytes"].startswith(b"\x89PNG\r\n\x1a\n")
    assert len(fb["panels"]) == 3
    assert "Peak dBFS" in fb["badge"]
    assert "LUFS" in fb["badge"]

    with Image.open(preview_png) as img:
        assert img.size == (900, 480)
        assert img.mode == "RGB"


# ---------------------------------------------------------------------------
# 6. Code Puppy Plugin & Typer CLI Tests
# ---------------------------------------------------------------------------


def test_code_puppy_plugin_tools_and_installer(tmp_path: Path) -> None:
    info = audio_standards_info("WAV")
    assert info["found"] is True
    all_info = audio_standards_info()
    assert all_info["count"] == 6

    wav_path = tmp_path / "plugin_tone.wav"
    synth_out = audio_synthesize(str(wav_path), waveform="sine", frequency_hz=500.0, duration_sec=0.25)
    assert wav_path.exists()
    assert synth_out is not None

    val_out = audio_validate(str(wav_path))
    assert val_out["valid"] is True

    ana_out = audio_analyze(str(wav_path))
    assert abs(ana_out["dominant_frequency_hz"] - 500.0) <= 6.0

    edit_out = audio_edit(
        str(wav_path),
        operations=[{"op": "normalize", "target_dbfs": -2.0}],
    )
    assert edit_out is not None

    fb_out = audio_render_feedback(str(wav_path))
    assert fb_out is not None

    mid_path = tmp_path / "plugin.mid"
    mid_out = audio_midi_create(str(mid_path), tempo_bpm=120)
    assert mid_out["validation"]["valid"] is True

    toolset = get_toolset()
    assert toolset is not None

    install_res = install_into_code_puppy(tmp_path / "bento_tools")
    assert install_res["installed"] is True
    uc_file = Path(install_res["uc_tool_path"])
    assert uc_file.exists()
    uc_text = uc_file.read_text(encoding="utf-8")
    assert '"name": "sonic_synthesis"' in uc_text
    assert '"namespace": "bento"' in uc_text


def test_typer_cli_commands(tmp_path: Path) -> None:
    r_std = runner.invoke(app, ["standards", "--json"])
    assert r_std.exit_code == 0
    assert "WAV" in json.loads(r_std.stdout)

    wav_file = tmp_path / "cli.wav"
    r_syn = runner.invoke(app, ["synthesize", str(wav_file), "--waveform", "sine", "--duration", "0.2"])
    assert r_syn.exit_code == 0
    assert wav_file.exists()

    r_val = runner.invoke(app, ["validate", str(wav_file)])
    assert r_val.exit_code == 0

    r_ins = runner.invoke(app, ["inspect", str(wav_file)])
    assert r_ins.exit_code == 0

    png_file = tmp_path / "cli_feedback.png"
    r_ren = runner.invoke(app, ["render", str(wav_file), "-o", str(png_file)])
    assert r_ren.exit_code == 0
    assert png_file.exists()
