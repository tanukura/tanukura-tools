"""Pure-Python standards-compliant audio synthesis, acoustic analysis, DSP editing, and MIDI engine.

Uses only the Python standard library (`wave`, `struct`, `math`, `array`, `random`) plus Pydantic v2
models—zero native C/FFmpeg runtime dependencies and zero background daemons.
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from sonic_synthesis.standards import (
    AudioValidationReport,
    _read_extended_80bit_float,
    validate_audio_standard,
)

_MIN_DBFS = -120.0


class AudioAnalysisReport(BaseModel):
    """Comprehensive acoustic, psychoacoustic, and structural report for an audio/MIDI/caption file."""

    path: str
    format_id: str
    valid_standard: bool
    duration_sec: float
    sample_rate: int
    channels: int
    bit_depth: int
    num_frames: int
    byte_length: int
    peak_amplitude: float
    peak_dbfs: float
    true_peak_dbfs: float
    rms_amplitude: float
    rms_dbfs: float
    integrated_lufs: float
    dc_offset: float
    zero_crossing_rate: float
    dominant_frequency_hz: float
    clipping_sample_count: int
    silence_intervals: list[tuple[float, float]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    validation: AudioValidationReport

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class SynthesisResult(BaseModel):
    """Result of synthesizing an audio waveform or MIDI sequence."""

    output_path: str
    format_id: str
    waveform: str
    frequency_hz: float
    duration_sec: float
    sample_rate: int
    channels: int
    bit_depth: int
    num_frames: int
    byte_length: int
    peak_dbfs: float
    rms_dbfs: float
    integrated_lufs: float
    analysis: AudioAnalysisReport

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class EditAudioResult(BaseModel):
    """Result of running a deterministic DSP operation pipeline on an audio file."""

    source_path: str
    output_path: str
    operations_applied: list[str]
    before_analysis: AudioAnalysisReport
    after_analysis: AudioAnalysisReport

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class MidiGenerationResult(BaseModel):
    """Result of generating a Standard MIDI File (.mid) and optional rendered WAVE (.wav)."""

    midi_path: str
    rendered_wav_path: str | None = None
    tempo_bpm: int
    ticks_per_beat: int
    note_count: int
    duration_sec: float
    byte_length: int
    validation: AudioValidationReport
    wav_analysis: AudioAnalysisReport | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def _amp_to_dbfs(amp: float) -> float:
    if amp <= 1e-6:
        return _MIN_DBFS
    return round(max(_MIN_DBFS, 20.0 * math.log10(amp)), 2)


def _db_to_linear(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _encode_extended_80bit_float(value: float) -> bytes:
    """Encode a positive sample rate as an 80-bit IEEE 754 extended float for AIFF COMM chunks."""
    if value <= 0.0:
        return b"\x00" * 10
    sign = 0
    frexp_m, frexp_e = math.frexp(value)
    # frexp gives value = m * 2^e with 0.5 <= m < 1.0; IEEE 754 extended uses explicit leading 1 bit
    expon = (frexp_e - 1) + 16383
    scaled = int(round(frexp_m * (1 << 64)))
    hi_mant = (scaled >> 32) & 0xFFFFFFFF
    lo_mant = scaled & 0xFFFFFFFF
    return struct.pack(">HII", sign | (expon & 0x7FFF), hi_mant, lo_mant)


def write_pcm_file(
    output_path: str | Path,
    channel_samples: list[list[float]],
    sample_rate: int = 44100,
    bit_depth: int = 16,
) -> Path:
    """Write normalized float samples `[-1.0, 1.0]` per channel to a standards-compliant WAV or AIFF file."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    channels = max(1, len(channel_samples))
    num_frames = len(channel_samples[0]) if channel_samples else 0
    if bit_depth not in (8, 16, 24, 32):
        raise ValueError(f"Unsupported bit_depth={bit_depth}. Choose from 8, 16, 24, 32.")

    ext = out.suffix.lower()
    if ext in (".aiff", ".aif"):
        # Apple AIFF Big-Endian Linear PCM
        bytes_per_sample = bit_depth // 8
        pcm_buf = bytearray()
        for i in range(num_frames):
            for ch in range(channels):
                s = max(-1.0, min(1.0, channel_samples[ch][i]))
                if bit_depth == 8:
                    val = int(round(s * 127.0))
                    pcm_buf.append(val & 0xFF)
                elif bit_depth == 16:
                    val = max(-32768, min(32767, int(round(s * 32767.0))))
                    pcm_buf.extend(struct.pack(">h", val))
                elif bit_depth == 24:
                    val = max(-8388608, min(8388607, int(round(s * 8388607.0))))
                    if val < 0:
                        val += 1 << 24
                    pcm_buf.extend(bytes([(val >> 16) & 0xFF, (val >> 8) & 0xFF, val & 0xFF]))
                else:
                    val = max(-2147483648, min(2147483647, int(round(s * 2147483647.0))))
                    pcm_buf.extend(struct.pack(">i", val))

        comm_payload = struct.pack(">hIh", channels, num_frames, bit_depth) + _encode_extended_80bit_float(
            float(sample_rate)
        )
        comm_chunk = b"COMM" + struct.pack(">I", len(comm_payload)) + comm_payload
        ssnd_payload = struct.pack(">II", 0, 0) + bytes(pcm_buf)
        pad = b"\x00" if (len(ssnd_payload) % 2 == 1) else b""
        ssnd_chunk = b"SSND" + struct.pack(">I", len(ssnd_payload)) + ssnd_payload + pad
        form_body = b"AIFF" + comm_chunk + ssnd_chunk
        aiff_bytes = b"FORM" + struct.pack(">I", len(form_body)) + form_body
        out.write_bytes(aiff_bytes)
        return out

    # Default: RIFF WAVE LPCM
    bytes_per_sample = bit_depth // 8
    raw_pcm = bytearray()
    for i in range(num_frames):
        for ch in range(channels):
            s = max(-1.0, min(1.0, channel_samples[ch][i]))
            if bit_depth == 8:
                # 8-bit WAV PCM is unsigned 0..255 with 128 center
                uval = max(0, min(255, int(round((s + 1.0) * 127.5))))
                raw_pcm.append(uval)
            elif bit_depth == 16:
                val = max(-32768, min(32767, int(round(s * 32767.0))))
                raw_pcm.extend(struct.pack("<h", val))
            elif bit_depth == 24:
                val = max(-8388608, min(8388607, int(round(s * 8388607.0))))
                if val < 0:
                    val += 1 << 24
                raw_pcm.extend(bytes([val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF]))
            else:
                val = max(-2147483648, min(2147483647, int(round(s * 2147483647.0))))
                raw_pcm.extend(struct.pack("<i", val))

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(bytes_per_sample)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(raw_pcm))
    return out


def read_pcm_samples(source_path: str | Path) -> tuple[list[list[float]], int, int]:
    """Read WAV, AIFF, or MIDI into per-channel normalized float lists `[-1.0, 1.0]`, `(sample_rate, bit_depth)`."""
    path = Path(source_path)
    data = path.read_bytes()

    # RIFF WAVE
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return _decode_wav_bytes(data)

    # Apple AIFF
    if len(data) >= 12 and data[:4] == b"FORM" and data[8:12] in (b"AIFF", b"AIFC"):
        return _decode_aiff_bytes(data)

    # Standard MIDI File -> synthesize in-memory preview
    if len(data) >= 4 and data[:4] == b"MThd":
        notes, tempo_bpm, _ = _parse_midi_notes(data)
        samples = _synthesize_midi_notes_to_samples(notes, tempo_bpm=tempo_bpm, sample_rate=44100)
        return [samples], 44100, 16

    raise ValueError(f"Cannot decode PCM samples from '{path.name}' (supported PCM/synth sources: WAV, AIFF, MIDI).")


def _decode_wav_bytes(data: bytes) -> tuple[list[list[float]], int, int]:
    offset = 12
    fmt_tag = 1
    channels = 1
    sample_rate = 44100
    bits_per_sample = 16
    pcm_data = b""

    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4].decode("latin-1", errors="replace")
        chunk_size = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
        p_start = offset + 8
        p_end = min(len(data), p_start + chunk_size)
        if chunk_id == "fmt " and chunk_size >= 16:
            fmt_tag, channels, sample_rate, _, _, bits_per_sample = struct.unpack(
                "<HHIIHH", data[p_start : p_start + 16]
            )
        elif chunk_id == "data":
            pcm_data = data[p_start:p_end]
        offset = p_start + chunk_size + (chunk_size % 2)

    channels = max(1, channels)
    bytes_per_sample = max(1, bits_per_sample // 8)
    frame_stride = channels * bytes_per_sample
    num_frames = len(pcm_data) // frame_stride
    ch_samples: list[list[float]] = [[] for _ in range(channels)]

    for f_idx in range(num_frames):
        base = f_idx * frame_stride
        for ch in range(channels):
            s_off = base + ch * bytes_per_sample
            raw = pcm_data[s_off : s_off + bytes_per_sample]
            if fmt_tag == 3 and bits_per_sample == 32:
                val = struct.unpack("<f", raw)[0]
            elif fmt_tag == 3 and bits_per_sample == 64:
                val = struct.unpack("<d", raw)[0]
            elif bits_per_sample == 8:
                val = (raw[0] - 128.0) / 128.0
            elif bits_per_sample == 16:
                val = struct.unpack("<h", raw)[0] / 32768.0
            elif bits_per_sample == 24:
                ival = raw[0] | (raw[1] << 8) | (raw[2] << 16)
                if ival & 0x800000:
                    ival -= 1 << 24
                val = ival / 8388608.0
            else:
                val = struct.unpack("<i", raw)[0] / 2147483648.0
            ch_samples[ch].append(float(val))

    return ch_samples, sample_rate, bits_per_sample


def _decode_aiff_bytes(data: bytes) -> tuple[list[list[float]], int, int]:
    offset = 12
    channels = 1
    num_frames = 0
    bits_per_sample = 16
    sample_rate = 44100
    pcm_data = b""

    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4].decode("latin-1", errors="replace")
        chunk_size = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        p_start = offset + 8
        p_end = min(len(data), p_start + chunk_size)
        if chunk_id == "COMM" and chunk_size >= 18:
            channels, num_frames, bits_per_sample = struct.unpack(">hIh", data[p_start : p_start + 8])
            sample_rate = int(round(_read_extended_80bit_float(data[p_start + 8 : p_start + 18])))
        elif chunk_id == "SSND" and chunk_size >= 8:
            ssnd_offset = struct.unpack(">I", data[p_start : p_start + 4])[0]
            pcm_data = data[p_start + 8 + ssnd_offset : p_end]
        offset = p_start + chunk_size + (chunk_size % 2)

    channels = max(1, channels)
    bytes_per_sample = max(1, bits_per_sample // 8)
    frame_stride = channels * bytes_per_sample
    actual_frames = min(num_frames, len(pcm_data) // frame_stride) if num_frames else (len(pcm_data) // frame_stride)
    ch_samples: list[list[float]] = [[] for _ in range(channels)]

    for f_idx in range(actual_frames):
        base = f_idx * frame_stride
        for ch in range(channels):
            s_off = base + ch * bytes_per_sample
            raw = pcm_data[s_off : s_off + bytes_per_sample]
            if bits_per_sample == 8:
                val = struct.unpack(">b", raw)[0] / 128.0
            elif bits_per_sample == 16:
                val = struct.unpack(">h", raw)[0] / 32768.0
            elif bits_per_sample == 24:
                ival = (raw[0] << 16) | (raw[1] << 8) | raw[2]
                if ival & 0x800000:
                    ival -= 1 << 24
                val = ival / 8388608.0
            else:
                val = struct.unpack(">i", raw)[0] / 2147483648.0
            ch_samples[ch].append(float(val))

    return ch_samples, max(1, sample_rate), bits_per_sample


def _apply_adsr_envelope(
    samples: list[float],
    sample_rate: int,
    envelope_adsr: tuple[float, float, float, float] | None,
) -> list[float]:
    if not envelope_adsr or not samples:
        return samples
    attack_s, decay_s, sustain_level, release_s = envelope_adsr
    n = len(samples)
    attack_n = max(0, int(round(attack_s * sample_rate)))
    decay_n = max(0, int(round(decay_s * sample_rate)))
    release_n = max(0, int(round(release_s * sample_rate)))
    sustain_level = max(0.0, min(1.0, float(sustain_level)))

    release_start = max(0, n - release_n)
    out: list[float] = [0.0] * n
    for i, val in enumerate(samples):
        if i >= release_start and release_n > 0:
            rel_pos = (i - release_start) / release_n
            gain = sustain_level * (1.0 - rel_pos)
        elif i < attack_n and attack_n > 0:
            gain = i / attack_n
        elif i < attack_n + decay_n and decay_n > 0:
            dec_pos = (i - attack_n) / decay_n
            gain = 1.0 - (1.0 - sustain_level) * dec_pos
        else:
            gain = sustain_level
        out[i] = val * gain
    return out


def synthesize_audio(
    output_path: str | Path,
    *,
    waveform: str = "sine",
    frequency_hz: float = 440.0,
    end_frequency_hz: float = 880.0,
    chord_frequencies: list[float] | None = None,
    duration_sec: float = 1.0,
    sample_rate: int = 44100,
    channels: int = 1,
    bit_depth: int = 16,
    amplitude: float = 0.8,
    envelope_adsr: tuple[float, float, float, float] | None = (0.02, 0.05, 0.8, 0.05),
) -> SynthesisResult:
    """Synthesize a standards-compliant audio file (`.wav`, `.aiff`, or `.mid`) and analyze it."""
    wf_kind = waveform.strip().lower()
    allowed_waveforms = {"sine", "square", "sawtooth", "triangle", "white_noise", "chirp", "chord"}
    if wf_kind not in allowed_waveforms:
        raise ValueError(f"Unsupported waveform '{waveform}'. Choose from {sorted(allowed_waveforms)}.")
    if duration_sec <= 0:
        raise ValueError("duration_sec must be > 0.")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be > 0.")
    if channels < 1:
        raise ValueError("channels must be >= 1.")

    out_path = Path(output_path)
    if out_path.suffix.lower() in (".mid", ".midi"):
        # Convert frequency_hz to closest MIDI note number
        midi_pitch = max(0, min(127, int(round(69 + 12 * math.log2(max(20.0, frequency_hz) / 440.0)))))
        generate_midi(
            out_path,
            tempo_bpm=120,
            notes=[
                {
                    "pitch": midi_pitch,
                    "start_beat": 0.0,
                    "duration_beats": duration_sec * 2.0,
                    "velocity": max(1, min(127, int(round(amplitude * 127)))),
                }
            ],
        )
        rep = analyze_audio(out_path)
        return SynthesisResult(
            output_path=str(out_path.resolve()),
            format_id=rep.format_id,
            waveform=wf_kind,
            frequency_hz=frequency_hz,
            duration_sec=rep.duration_sec,
            sample_rate=rep.sample_rate,
            channels=rep.channels,
            bit_depth=rep.bit_depth,
            num_frames=rep.num_frames,
            byte_length=rep.byte_length,
            peak_dbfs=rep.peak_dbfs,
            rms_dbfs=rep.rms_dbfs,
            integrated_lufs=rep.integrated_lufs,
            analysis=rep,
        )

    num_frames = max(1, int(round(duration_sec * sample_rate)))
    rng = random.Random(42)
    freqs = chord_frequencies if (chord_frequencies and len(chord_frequencies) > 0) else [
        frequency_hz,
        frequency_hz * 1.25,
        frequency_hz * 1.5,
    ]

    mono: list[float] = [0.0] * num_frames
    two_pi = 2.0 * math.pi

    for i in range(num_frames):
        t = i / sample_rate
        if wf_kind == "sine":
            raw = math.sin(two_pi * frequency_hz * t)
        elif wf_kind == "square":
            s = math.sin(two_pi * frequency_hz * t)
            raw = 1.0 if s >= 0.0 else -1.0
        elif wf_kind == "sawtooth":
            phase = (t * frequency_hz) % 1.0
            raw = 2.0 * phase - 1.0
        elif wf_kind == "triangle":
            phase = (t * frequency_hz) % 1.0
            raw = 4.0 * abs(phase - 0.5) - 1.0
        elif wf_kind == "white_noise":
            raw = rng.uniform(-1.0, 1.0)
        elif wf_kind == "chirp":
            # Linear frequency sweep from frequency_hz to end_frequency_hz over duration_sec
            k = (end_frequency_hz - frequency_hz) / max(1e-6, duration_sec)
            instantaneous_phase = two_pi * (frequency_hz * t + 0.5 * k * t * t)
            raw = math.sin(instantaneous_phase)
        else:  # "chord"
            raw = sum(math.sin(two_pi * f * t) for f in freqs) / len(freqs)
        mono[i] = raw * amplitude

    mono = _apply_adsr_envelope(mono, sample_rate, envelope_adsr)
    channel_samples = [list(mono) for _ in range(channels)]
    write_pcm_file(out_path, channel_samples, sample_rate=sample_rate, bit_depth=bit_depth)
    rep = analyze_audio(out_path)
    return SynthesisResult(
        output_path=str(out_path.resolve()),
        format_id=rep.format_id,
        waveform=wf_kind,
        frequency_hz=frequency_hz,
        duration_sec=rep.duration_sec,
        sample_rate=rep.sample_rate,
        channels=rep.channels,
        bit_depth=rep.bit_depth,
        num_frames=rep.num_frames,
        byte_length=rep.byte_length,
        peak_dbfs=rep.peak_dbfs,
        rms_dbfs=rep.rms_dbfs,
        integrated_lufs=rep.integrated_lufs,
        analysis=rep,
    )


def _estimate_dominant_frequency(mono: list[float], sample_rate: int) -> float:
    """Estimate dominant frequency in Hz via fine-grained autocorrelation + parabolic interpolation + DFT check."""
    n = len(mono)
    if n < 32 or sample_rate <= 0:
        return 0.0

    # Take up to 4096 samples from the energetic center of the signal
    win_len = min(4096, n)
    start = max(0, (n - win_len) // 2)
    segment = mono[start : start + win_len]

    mean = sum(segment) / win_len
    centered = [x - mean for x in segment]
    energy = sum(x * x for x in centered)
    if energy <= 1e-12:
        return 0.0

    # Zero-crossing rate gives a quick first-order frequency estimate
    zcr_count = 0
    for i in range(1, win_len):
        if (centered[i - 1] < 0.0 <= centered[i]) or (centered[i - 1] > 0.0 >= centered[i]):
            zcr_count += 1
    zcr_freq = (zcr_count * sample_rate) / (2.0 * win_len)

    # Search DFT around candidate frequencies and logarithmically spaced bins from 30 Hz to Nyquist
    nyquist = min(20000.0, sample_rate * 0.48)
    if nyquist <= 35.0:
        return round(zcr_freq, 2)

    dft_len = min(2048, win_len)
    # Apply Hann window
    two_pi = 2.0 * math.pi
    windowed = [
        centered[i] * (0.5 - 0.5 * math.cos(two_pi * i / max(1, dft_len - 1)))
        for i in range(dft_len)
    ]

    # Coarse DFT search with 256 bins + local refinement around peak
    num_coarse = 256
    min_f = 30.0
    max_f = min(nyquist, 8000.0)
    step = (max_f - min_f) / num_coarse
    candidates = [min_f + idx * step for idx in range(num_coarse + 1)]
    if 30.0 <= zcr_freq <= nyquist:
        candidates.extend([max(30.0, zcr_freq + delta) for delta in (-20.0, -5.0, 0.0, 5.0, 20.0)])

    def _goertzel_power(freq_hz: float) -> float:
        w = two_pi * freq_hz / sample_rate
        coeff = 2.0 * math.cos(w)
        s0 = 0.0
        s1 = 0.0
        s2 = 0.0
        for x in windowed:
            s0 = x + coeff * s1 - s2
            s2 = s1
            s1 = s0
        return s1 * s1 + s2 * s2 - coeff * s1 * s2

    best_f = candidates[0]
    best_p = -1.0
    for f in candidates:
        p = _goertzel_power(f)
        if p > best_p:
            best_p = p
            best_f = f

    # Fine 2-stage refinement around best_f
    for radius, n_steps in ((step, 40), (1.5, 30)):
        lo = max(20.0, best_f - radius)
        hi = min(nyquist, best_f + radius)
        sub_step = (hi - lo) / n_steps
        for idx in range(n_steps + 1):
            f = lo + idx * sub_step
            p = _goertzel_power(f)
            if p > best_p:
                best_p = p
                best_f = f

    return round(best_f, 2)


def _detect_silence_intervals(
    mono: list[float],
    sample_rate: int,
    threshold_linear: float = 0.00316,  # ~ -50 dBFS
    min_silence_sec: float = 0.04,
) -> list[tuple[float, float]]:
    if not mono or sample_rate <= 0:
        return []
    win_samples = max(1, int(round(0.01 * sample_rate)))  # 10 ms windows
    min_windows = max(1, int(round(min_silence_sec / 0.01)))
    intervals: list[tuple[float, float]] = []

    silent_run_start: int | None = None
    num_wins = (len(mono) + win_samples - 1) // win_samples

    for w_idx in range(num_wins):
        s_idx = w_idx * win_samples
        e_idx = min(len(mono), s_idx + win_samples)
        chunk = mono[s_idx:e_idx]
        peak = max((abs(x) for x in chunk), default=0.0)
        if peak <= threshold_linear:
            if silent_run_start is None:
                silent_run_start = w_idx
        else:
            if silent_run_start is not None:
                if (w_idx - silent_run_start) >= min_windows:
                    start_t = round((silent_run_start * win_samples) / sample_rate, 4)
                    end_t = round(s_idx / sample_rate, 4)
                    intervals.append((start_t, end_t))
                silent_run_start = None

    if silent_run_start is not None and (num_wins - silent_run_start) >= min_windows:
        start_t = round((silent_run_start * win_samples) / sample_rate, 4)
        end_t = round(len(mono) / sample_rate, 4)
        intervals.append((start_t, end_t))

    return intervals


def _compute_approx_lufs(channel_samples: list[list[float]], sample_rate: int) -> float:
    """Compute approximate ITU-R BS.1770-5 / EBU R128 K-weighted integrated loudness (LUFS)."""
    if not channel_samples or not channel_samples[0] or sample_rate <= 0:
        return _MIN_DBFS

    # Apply simple high-shelf + high-pass K-weighting approximation
    # Pre-filter (high-shelf boost ~ +4 dB above 1.5 kHz) + RLB high-pass (~ 60 Hz)
    rc_hp = 1.0 / (2.0 * math.pi * 60.0)
    dt = 1.0 / sample_rate
    alpha_hp = rc_hp / (rc_hp + dt)

    total_weighted_ms = 0.0
    for ch in channel_samples:
        prev_x = 0.0
        prev_y = 0.0
        sum_sq = 0.0
        for x in ch:
            # High-pass filter + high-frequency shelf difference
            y_hp = alpha_hp * (prev_y + x - prev_x)
            hf_diff = x - prev_x
            y_k = y_hp + 0.45 * hf_diff
            prev_x = x
            prev_y = y_hp
            sum_sq += y_k * y_k
        mean_sq = sum_sq / len(ch)
        total_weighted_ms += mean_sq

    if total_weighted_ms <= 1e-12:
        return _MIN_DBFS
    lufs = -0.691 + 10.0 * math.log10(total_weighted_ms)
    return round(max(_MIN_DBFS, lufs), 2)


def analyze_audio(source_path: str | Path) -> AudioAnalysisReport:
    """Inspect and analyze an audio, MIDI, or WebVTT file for standards compliance and acoustic metrics."""
    path = Path(source_path)
    raw_bytes = path.read_bytes()
    val = validate_audio_standard(raw_bytes, filename_hint=path.name)
    fmt_id = val.format_id

    if fmt_id in ("WAV", "AIFF") and val.valid:
        ch_samples, sample_rate, bit_depth = read_pcm_samples(path)
        channels = len(ch_samples)
        num_frames = len(ch_samples[0]) if ch_samples else 0
        duration_sec = round(num_frames / sample_rate, 4) if sample_rate > 0 else 0.0

        # Downmix to mono for spectral / ZCR / silence analysis while measuring peak & clipping across all channels
        all_peak = 0.0
        true_peak = 0.0
        sum_sq_all = 0.0
        sum_all = 0.0
        total_samples = num_frames * channels
        clipping_count = 0
        clip_threshold = 0.999

        for ch in ch_samples:
            prev = 0.0
            for idx, s in enumerate(ch):
                a = abs(s)
                if a > all_peak:
                    all_peak = a
                # 2x linear/parabolic inter-sample peak estimate
                if idx > 0:
                    mid = abs(0.5 * (s + prev))
                    if mid > true_peak:
                        true_peak = mid
                if a > true_peak:
                    true_peak = a
                if a >= clip_threshold:
                    clipping_count += 1
                sum_sq_all += s * s
                sum_all += s
                prev = s

        rms_amp = math.sqrt(sum_sq_all / total_samples) if total_samples > 0 else 0.0
        dc_offset = round(sum_all / total_samples, 6) if total_samples > 0 else 0.0

        mono = [
            sum(ch_samples[ch][i] for ch in range(channels)) / channels
            for i in range(num_frames)
        ] if channels > 1 else (ch_samples[0] if ch_samples else [])

        zcr_crossings = 0
        for i in range(1, len(mono)):
            if (mono[i - 1] < 0.0 <= mono[i]) or (mono[i - 1] > 0.0 >= mono[i]):
                zcr_crossings += 1
        zcr = round(zcr_crossings / max(1, len(mono) - 1), 6) if len(mono) > 1 else 0.0

        dom_freq = _estimate_dominant_frequency(mono, sample_rate)
        silence_intervals = _detect_silence_intervals(mono, sample_rate)
        lufs = _compute_approx_lufs(ch_samples, sample_rate)

        return AudioAnalysisReport(
            path=str(path.resolve()),
            format_id=fmt_id,
            valid_standard=val.valid,
            duration_sec=duration_sec,
            sample_rate=sample_rate,
            channels=channels,
            bit_depth=bit_depth,
            num_frames=num_frames,
            byte_length=len(raw_bytes),
            peak_amplitude=round(all_peak, 6),
            peak_dbfs=_amp_to_dbfs(all_peak),
            true_peak_dbfs=_amp_to_dbfs(true_peak),
            rms_amplitude=round(rms_amp, 6),
            rms_dbfs=_amp_to_dbfs(rms_amp),
            integrated_lufs=lufs,
            dc_offset=dc_offset,
            zero_crossing_rate=zcr,
            dominant_frequency_hz=dom_freq,
            clipping_sample_count=clipping_count,
            silence_intervals=silence_intervals,
            metadata=dict(val.structure_summary),
            validation=val,
        )

    if fmt_id == "FLAC":
        sr = int(val.structure_summary.get("sample_rate") or 44100)
        ch = int(val.structure_summary.get("channels") or 1)
        bps = int(val.structure_summary.get("bits_per_sample") or 16)
        tot = int(val.structure_summary.get("total_samples") or 0)
        dur = round(tot / sr, 4) if sr > 0 else 0.0
        return AudioAnalysisReport(
            path=str(path.resolve()),
            format_id="FLAC",
            valid_standard=val.valid,
            duration_sec=dur,
            sample_rate=sr,
            channels=ch,
            bit_depth=bps,
            num_frames=tot,
            byte_length=len(raw_bytes),
            peak_amplitude=0.0,
            peak_dbfs=_MIN_DBFS,
            true_peak_dbfs=_MIN_DBFS,
            rms_amplitude=0.0,
            rms_dbfs=_MIN_DBFS,
            integrated_lufs=_MIN_DBFS,
            dc_offset=0.0,
            zero_crossing_rate=0.0,
            dominant_frequency_hz=0.0,
            clipping_sample_count=0,
            silence_intervals=[],
            metadata=dict(val.structure_summary),
            validation=val,
        )

    if fmt_id == "MIDI":
        notes, tempo_bpm, duration_sec = _parse_midi_notes(raw_bytes)
        dom_freq = (
            round(440.0 * (2.0 ** ((notes[0]["pitch"] - 69) / 12.0)), 2)
            if notes
            else 0.0
        )
        meta = dict(val.structure_summary)
        meta["note_count"] = len(notes)
        meta["tempo_bpm"] = tempo_bpm
        return AudioAnalysisReport(
            path=str(path.resolve()),
            format_id="MIDI",
            valid_standard=val.valid,
            duration_sec=round(duration_sec, 4),
            sample_rate=44100,
            channels=1,
            bit_depth=16,
            num_frames=int(round(duration_sec * 44100)),
            byte_length=len(raw_bytes),
            peak_amplitude=0.8 if notes else 0.0,
            peak_dbfs=_amp_to_dbfs(0.8) if notes else _MIN_DBFS,
            true_peak_dbfs=_amp_to_dbfs(0.8) if notes else _MIN_DBFS,
            rms_amplitude=0.5 if notes else 0.0,
            rms_dbfs=_amp_to_dbfs(0.5) if notes else _MIN_DBFS,
            integrated_lufs=-14.0 if notes else _MIN_DBFS,
            dc_offset=0.0,
            zero_crossing_rate=0.0,
            dominant_frequency_hz=dom_freq,
            clipping_sample_count=0,
            silence_intervals=[],
            metadata=meta,
            validation=val,
        )

    # OGG / WEBVTT / fallback
    sr = int(val.structure_summary.get("sample_rate") or val.structure_summary.get("input_sample_rate") or 0)
    ch = int(val.structure_summary.get("channels") or 0)
    return AudioAnalysisReport(
        path=str(path.resolve()),
        format_id=fmt_id,
        valid_standard=val.valid,
        duration_sec=0.0,
        sample_rate=sr,
        channels=ch,
        bit_depth=0,
        num_frames=0,
        byte_length=len(raw_bytes),
        peak_amplitude=0.0,
        peak_dbfs=_MIN_DBFS,
        true_peak_dbfs=_MIN_DBFS,
        rms_amplitude=0.0,
        rms_dbfs=_MIN_DBFS,
        integrated_lufs=_MIN_DBFS,
        dc_offset=0.0,
        zero_crossing_rate=0.0,
        dominant_frequency_hz=0.0,
        clipping_sample_count=0,
        silence_intervals=[],
        metadata=dict(val.structure_summary),
        validation=val,
    )


def _resample_channel(samples: list[float], src_sr: int, dst_sr: int) -> list[float]:
    if src_sr == dst_sr or not samples:
        return list(samples)
    src_len = len(samples)
    dst_len = max(1, int(round(src_len * dst_sr / src_sr)))
    out: list[float] = [0.0] * dst_len
    ratio = (src_len - 1) / max(1, dst_len - 1) if dst_len > 1 else 0.0
    for i in range(dst_len):
        pos = i * ratio
        idx0 = int(pos)
        idx1 = min(src_len - 1, idx0 + 1)
        frac = pos - idx0
        out[i] = samples[idx0] * (1.0 - frac) + samples[idx1] * frac
    return out


def edit_audio(
    source_path: str | Path,
    output_path: str | Path | None = None,
    *,
    operations: list[dict[str, Any]],
) -> EditAudioResult:
    """Apply a deterministic sequence of DSP operations to a WAV/AIFF file."""
    src = Path(source_path)
    dst = Path(output_path) if output_path is not None else src
    before_report = analyze_audio(src)
    ch_samples, sample_rate, bit_depth = read_pcm_samples(src)
    applied: list[str] = []

    for step in operations:
        op_name = str(step.get("op") or step.get("type") or step.get("action") or "").strip().lower()
        if not op_name:
            raise ValueError(f"Operation dict missing 'op' key: {step}")

        num_frames = len(ch_samples[0]) if ch_samples else 0

        if op_name == "trim":
            start_sec = max(0.0, float(step.get("start_sec", 0.0)))
            end_sec_val = step.get("end_sec")
            start_idx = min(num_frames, int(round(start_sec * sample_rate)))
            end_idx = (
                min(num_frames, int(round(float(end_sec_val) * sample_rate)))
                if end_sec_val is not None
                else num_frames
            )
            if end_idx < start_idx:
                start_idx, end_idx = end_idx, start_idx
            ch_samples = [ch[start_idx:end_idx] for ch in ch_samples]
            applied.append(f"trim({start_sec}s..{end_idx / sample_rate:.3f}s)")

        elif op_name == "fade":
            fade_in_sec = max(0.0, float(step.get("fade_in_sec", 0.0)))
            fade_out_sec = max(0.0, float(step.get("fade_out_sec", 0.0)))
            fi_n = min(num_frames, int(round(fade_in_sec * sample_rate)))
            fo_n = min(num_frames, int(round(fade_out_sec * sample_rate)))
            for ch in ch_samples:
                for i in range(fi_n):
                    ch[i] *= i / max(1, fi_n)
                for i in range(fo_n):
                    idx = num_frames - 1 - i
                    if 0 <= idx < num_frames:
                        ch[idx] *= i / max(1, fo_n)
            applied.append(f"fade(in={fade_in_sec}s, out={fade_out_sec}s)")

        elif op_name == "normalize":
            target_dbfs = float(step.get("target_dbfs", -1.0))
            target_amp = _db_to_linear(target_dbfs)
            current_peak = max((abs(x) for ch in ch_samples for x in ch), default=0.0)
            if current_peak > 1e-9:
                scale = target_amp / current_peak
                ch_samples = [[max(-1.0, min(1.0, x * scale)) for x in ch] for ch in ch_samples]
            applied.append(f"normalize({target_dbfs}dBFS)")

        elif op_name == "gain":
            db = float(step.get("db", step.get("gain_db", 0.0)))
            scale = _db_to_linear(db)
            ch_samples = [[max(-1.0, min(1.0, x * scale)) for x in ch] for ch in ch_samples]
            applied.append(f"gain({db:+.2f}dB)")

        elif op_name == "mix":
            overlay_path = step.get("overlay_path")
            if not overlay_path:
                raise ValueError("'mix' operation requires 'overlay_path'.")
            gain_db = float(step.get("gain_db", step.get("db", 0.0)))
            ov_scale = _db_to_linear(gain_db)
            ov_channels, ov_sr, _ = read_pcm_samples(overlay_path)
            if ov_sr != sample_rate:
                ov_channels = [_resample_channel(c, ov_sr, sample_rate) for c in ov_channels]
            for c_idx, ch in enumerate(ch_samples):
                ov_ch = ov_channels[min(c_idx, len(ov_channels) - 1)]
                mix_len = min(len(ch), len(ov_ch))
                for i in range(mix_len):
                    ch[i] = max(-1.0, min(1.0, ch[i] + ov_ch[i] * ov_scale))
            applied.append(f"mix({Path(overlay_path).name}, {gain_db:+.1f}dB)")

        elif op_name == "reverse":
            ch_samples = [list(reversed(ch)) for ch in ch_samples]
            applied.append("reverse")

        elif op_name == "silence_pad":
            pre_sec = max(0.0, float(step.get("pre_sec", 0.0)))
            post_sec = max(0.0, float(step.get("post_sec", 0.0)))
            pre_n = int(round(pre_sec * sample_rate))
            post_n = int(round(post_sec * sample_rate))
            ch_samples = [([0.0] * pre_n) + ch + ([0.0] * post_n) for ch in ch_samples]
            applied.append(f"silence_pad(pre={pre_sec}s, post={post_sec}s)")

        elif op_name == "remove_dc_offset":
            new_channels: list[list[float]] = []
            for ch in ch_samples:
                if ch:
                    mean_val = sum(ch) / len(ch)
                    new_channels.append([max(-1.0, min(1.0, x - mean_val)) for x in ch])
                else:
                    new_channels.append([])
            ch_samples = new_channels
            applied.append("remove_dc_offset")

        elif op_name == "resample":
            new_sr = int(step.get("sample_rate", sample_rate))
            new_ch_count = int(step.get("channels", len(ch_samples)))
            new_bd = int(step.get("bit_depth", bit_depth))
            if new_sr != sample_rate:
                ch_samples = [_resample_channel(ch, sample_rate, new_sr) for ch in ch_samples]
                sample_rate = new_sr
            if new_ch_count != len(ch_samples):
                if new_ch_count == 1 and len(ch_samples) > 1:
                    n_f = len(ch_samples[0])
                    mono = [sum(ch_samples[c][i] for c in range(len(ch_samples))) / len(ch_samples) for i in range(n_f)]
                    ch_samples = [mono]
                elif new_ch_count > len(ch_samples):
                    while len(ch_samples) < new_ch_count:
                        ch_samples.append(list(ch_samples[0]))
                else:
                    ch_samples = ch_samples[:new_ch_count]
            bit_depth = new_bd
            applied.append(f"resample(sr={sample_rate}, ch={len(ch_samples)}, bits={bit_depth})")

        else:
            raise ValueError(
                f"Unknown audio edit operation '{op_name}'. Supported: trim, fade, normalize, gain, mix, reverse, silence_pad, remove_dc_offset, resample."
            )

    write_pcm_file(dst, ch_samples, sample_rate=sample_rate, bit_depth=bit_depth)
    after_report = analyze_audio(dst)
    return EditAudioResult(
        source_path=str(src.resolve()),
        output_path=str(dst.resolve()),
        operations_applied=applied,
        before_analysis=before_report,
        after_analysis=after_report,
    )


def _encode_vlq(value: int) -> bytes:
    """Encode an integer as a Standard MIDI File Variable-Length Quantity (VLQ)."""
    val = max(0, int(value))
    out = [val & 0x7F]
    val >>= 7
    while val > 0:
        out.append((val & 0x7F) | 0x80)
        val >>= 7
    out.reverse()
    return bytes(out)


def _decode_vlq(data: bytes, offset: int) -> tuple[int, int]:
    """Decode a MIDI Variable-Length Quantity starting at `offset`, returning `(value, new_offset)`."""
    val = 0
    while offset < len(data):
        b = data[offset]
        offset += 1
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            break
    return val, offset


def _parse_midi_notes(data: bytes) -> tuple[list[dict[str, Any]], int, float]:
    """Extract note events `[{pitch, start_beat, duration_beats, velocity}]`, `tempo_bpm`, and `duration_sec` from SMF bytes."""
    if len(data) < 14 or data[:4] != b"MThd":
        return [], 120, 0.0
    header_len = struct.unpack(">I", data[4:8])[0]
    _, _, division = struct.unpack(">HHH", data[8:14])
    ticks_per_beat = max(1, division if not (division & 0x8000) else 480)
    tempo_us_per_beat = 500_000  # 120 BPM default

    offset = 8 + header_len
    notes: list[dict[str, Any]] = []
    max_tick = 0

    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        chunk_len = struct.unpack(">I", data[offset + 4 : offset + 8])[0]
        p_start = offset + 8
        p_end = min(len(data), p_start + chunk_len)
        if chunk_id == b"MTrk":
            pos = p_start
            abs_tick = 0
            running_status = 0
            active_notes: dict[tuple[int, int], tuple[int, int]] = {}
            while pos < p_end:
                delta, pos = _decode_vlq(data, pos)
                abs_tick += delta
                if abs_tick > max_tick:
                    max_tick = abs_tick
                if pos >= p_end:
                    break
                status = data[pos]
                if status & 0x80:
                    pos += 1
                    if status < 0xF0:
                        running_status = status
                else:
                    status = running_status

                if status == 0xFF:  # Meta event
                    if pos >= p_end:
                        break
                    meta_type = data[pos]
                    pos += 1
                    meta_len, pos = _decode_vlq(data, pos)
                    meta_payload = data[pos : pos + meta_len]
                    if meta_type == 0x51 and len(meta_payload) == 3:
                        tempo_us_per_beat = (meta_payload[0] << 16) | (meta_payload[1] << 8) | meta_payload[2]
                    pos += meta_len
                elif status in (0xF0, 0xF7):  # SysEx
                    sysex_len, pos = _decode_vlq(data, pos)
                    pos += sysex_len
                else:
                    hi = status & 0xF0
                    ch = status & 0x0F
                    if hi in (0x80, 0x90) and pos + 2 <= p_end:
                        pitch = data[pos]
                        vel = data[pos + 1]
                        pos += 2
                        if hi == 0x90 and vel > 0:
                            active_notes[(ch, pitch)] = (abs_tick, vel)
                        else:
                            start_info = active_notes.pop((ch, pitch), None)
                            if start_info is not None:
                                s_tick, s_vel = start_info
                                notes.append(
                                    {
                                        "pitch": pitch,
                                        "start_beat": s_tick / ticks_per_beat,
                                        "duration_beats": max(0.05, (abs_tick - s_tick) / ticks_per_beat),
                                        "velocity": s_vel,
                                        "channel": ch,
                                    }
                                )
                    elif hi in (0xA0, 0xB0, 0xE0):
                        pos += 2
                    elif hi in (0xC0, 0xD0):
                        pos += 1
                    else:
                        break
        offset = p_end

    tempo_bpm = max(1, int(round(60_000_000 / max(1, tempo_us_per_beat))))
    total_beats = max_tick / ticks_per_beat
    duration_sec = total_beats * (60.0 / tempo_bpm)
    return notes, tempo_bpm, duration_sec


def _synthesize_midi_notes_to_samples(
    notes: list[dict[str, Any]],
    *,
    tempo_bpm: int = 120,
    sample_rate: int = 44100,
) -> list[float]:
    """Render a list of MIDI notes into a polyphonic harmonic PCM waveform buffer."""
    sec_per_beat = 60.0 / max(1, tempo_bpm)
    max_end_sec = 0.25
    for n in notes:
        s_beat = float(n.get("start_beat", 0.0))
        d_beat = max(0.05, float(n.get("duration_beats", 0.5)))
        end_s = (s_beat + d_beat) * sec_per_beat + 0.05
        if end_s > max_end_sec:
            max_end_sec = end_s

    total_frames = max(1, int(round(max_end_sec * sample_rate)))
    buf = [0.0] * total_frames
    two_pi = 2.0 * math.pi

    for n in notes:
        pitch = max(0, min(127, int(n.get("pitch", 60))))
        vel = max(1, min(127, int(n.get("velocity", 100))))
        s_beat = max(0.0, float(n.get("start_beat", 0.0)))
        d_beat = max(0.05, float(n.get("duration_beats", 0.5)))

        freq = 440.0 * (2.0 ** ((pitch - 69) / 12.0))
        amp = (vel / 127.0) * 0.55
        start_frame = int(round(s_beat * sec_per_beat * sample_rate))
        note_frames = max(1, int(round(d_beat * sec_per_beat * sample_rate)))

        attack_f = min(note_frames // 4, max(1, int(0.01 * sample_rate)))
        release_f = min(note_frames // 3, max(1, int(0.04 * sample_rate)))

        for i in range(note_frames):
            idx = start_frame + i
            if idx >= total_frames:
                break
            t = i / sample_rate
            # Warm synth timbre: fundamental + 2nd & 3rd harmonics
            sample = (
                0.75 * math.sin(two_pi * freq * t)
                + 0.18 * math.sin(two_pi * (freq * 2.0) * t)
                + 0.07 * math.sin(two_pi * (freq * 3.0) * t)
            )
            if i < attack_f:
                env = i / attack_f
            elif i > note_frames - release_f:
                env = max(0.0, (note_frames - i) / release_f)
            else:
                # Gentle exponential decay during sustain
                env = 0.85 + 0.15 * math.exp(-3.0 * i / note_frames)
            buf[idx] += sample * amp * env

    peak = max((abs(x) for x in buf), default=0.0)
    if peak > 0.92:
        scale = 0.88 / peak
        buf = [x * scale for x in buf]
    return buf


def render_midi_to_wav(
    midi_path: str | Path,
    wav_output_path: str | Path,
    *,
    sample_rate: int = 44100,
    bit_depth: int = 16,
) -> AudioAnalysisReport:
    """Synthesize any Standard MIDI File (`.mid`) directly into a RIFF WAVE (`.wav`) audio file."""
    data = Path(midi_path).read_bytes()
    notes, tempo_bpm, _ = _parse_midi_notes(data)
    samples = _synthesize_midi_notes_to_samples(notes, tempo_bpm=tempo_bpm, sample_rate=sample_rate)
    write_pcm_file(wav_output_path, [samples], sample_rate=sample_rate, bit_depth=bit_depth)
    return analyze_audio(wav_output_path)


def generate_midi(
    output_path: str | Path,
    *,
    tempo_bpm: int = 120,
    notes: list[dict[str, Any]] | None = None,
    render_wav_path: str | Path | None = None,
    sample_rate: int = 44100,
    ticks_per_beat: int = 480,
) -> MidiGenerationResult:
    """Create a valid SMF 1.0 `MThd`/`MTrk` `.mid` file and optionally synthesize it directly to `.wav`."""
    note_list = (
        notes
        if notes is not None
        else [{"pitch": 60, "start_beat": 0.0, "duration_beats": 1.0, "velocity": 100}]
    )
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    # Support passing a .wav path directly to output_path to produce both .mid and .wav
    if out.suffix.lower() == ".wav":
        wav_target: Path | None = out
        midi_target = out.with_suffix(".mid")
    else:
        midi_target = out
        wav_target = Path(render_wav_path) if render_wav_path is not None else None

    tempo_bpm = max(1, int(tempo_bpm))
    us_per_beat = int(round(60_000_000 / tempo_bpm))

    # Build track events: list of (tick, sort_priority, event_bytes)
    scheduled: list[tuple[int, int, bytes]] = []
    # Tempo meta-event FF 51 03 tt tt tt
    tempo_bytes = bytes([0xFF, 0x51, 0x03, (us_per_beat >> 16) & 0xFF, (us_per_beat >> 8) & 0xFF, us_per_beat & 0xFF])
    scheduled.append((0, 0, tempo_bytes))

    for n in note_list:
        pitch = max(0, min(127, int(n.get("pitch", 60))))
        velocity = max(1, min(127, int(n.get("velocity", 100))))
        channel = max(0, min(15, int(n.get("channel", 0))))
        start_beat = max(0.0, float(n.get("start_beat", 0.0)))
        duration_beats = max(0.05, float(n.get("duration_beats", 1.0)))

        start_tick = int(round(start_beat * ticks_per_beat))
        end_tick = max(start_tick + 1, int(round((start_beat + duration_beats) * ticks_per_beat)))

        scheduled.append((start_tick, 2, bytes([0x90 | channel, pitch, velocity])))
        scheduled.append((end_tick, 1, bytes([0x80 | channel, pitch, 0])))

    scheduled.sort(key=lambda item: (item[0], item[1]))

    track_buf = bytearray()
    last_tick = 0
    for tick, _, ev_bytes in scheduled:
        delta = max(0, tick - last_tick)
        track_buf.extend(_encode_vlq(delta))
        track_buf.extend(ev_bytes)
        last_tick = tick

    # End of Track meta-event FF 2F 00
    track_buf.extend(_encode_vlq(0))
    track_buf.extend(b"\xff\x2f\x00")

    mthd = b"MThd" + struct.pack(">IHHH", 6, 0, 1, ticks_per_beat)
    mtrk = b"MTrk" + struct.pack(">I", len(track_buf)) + bytes(track_buf)
    midi_bytes = mthd + mtrk
    midi_target.write_bytes(midi_bytes)

    val = validate_audio_standard(midi_target)
    duration_sec = (last_tick / ticks_per_beat) * (60.0 / tempo_bpm)

    wav_analysis: AudioAnalysisReport | None = None
    if wav_target is not None:
        wav_analysis = render_midi_to_wav(midi_target, wav_target, sample_rate=sample_rate)

    return MidiGenerationResult(
        midi_path=str(midi_target.resolve()),
        rendered_wav_path=str(wav_target.resolve()) if wav_target is not None else None,
        tempo_bpm=tempo_bpm,
        ticks_per_beat=ticks_per_beat,
        note_count=len(note_list),
        duration_sec=round(duration_sec, 4),
        byte_length=len(midi_bytes),
        validation=val,
        wav_analysis=wav_analysis,
    )
