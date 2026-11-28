"""3-Panel Dark-Mode Audio Visual Feedback Sheet Renderer for Vision & Coding Agents.

Renders any audio or MIDI file into a high-contrast 3-panel diagnostic PNG sheet using Pillow:
1. Top Panel: Time-domain Waveform (L/R or mono envelope, red clipping markers, silence-gap shading,
   and millisecond/second time ruler grid).
2. Middle Panel: Frequency Spectrum / Spectrogram heatmap (short-time Goertzel/DFT energy across
   logarithmically spaced frequency bands from 50 Hz to Nyquist with Hz labels).
3. Bottom Panel: ITU-R BS.1770 / EBU R128 Short-Term Loudness & Peak dBFS timeline + metadata
   readout badge (Peak dBFS, RMS dBFS, LUFS, Clipped Samples, Dominant Hz).
"""

from __future__ import annotations

import io
import math
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from sonic_synthesis.engine import analyze_audio, read_pcm_samples


def _heat_color(norm_val: float) -> tuple[int, int, int]:
    """Map normalized energy `[0.0, 1.0]` to a dark-mode plasma/cyan-violet-amber-white color ramp."""
    v = max(0.0, min(1.0, norm_val))
    if v < 0.25:
        t = v / 0.25
        return (int(12 + 20 * t), int(14 + 30 * t), int(24 + 85 * t))
    if v < 0.55:
        t = (v - 0.25) / 0.30
        return (int(32 + 115 * t), int(44 + 70 * t), int(109 + 115 * t))
    if v < 0.82:
        t = (v - 0.55) / 0.27
        return (int(147 + 98 * t), int(114 + 55 * t), int(224 - 140 * t))
    t = (v - 0.82) / 0.18
    return (int(245 + 10 * t), int(169 + 80 * t), int(84 + 160 * t))


def _compute_stft_grid(
    mono: list[float],
    sample_rate: int,
    time_cols: int,
    freq_rows: int,
) -> tuple[list[list[float]], list[float]]:
    """Compute a `(freq_rows x time_cols)` normalized energy matrix from 50 Hz to Nyquist."""
    nyquist = max(100.0, min(16000.0, sample_rate * 0.45))
    min_hz = 50.0
    if nyquist <= min_hz * 1.2:
        freqs = [min_hz + (nyquist - min_hz) * (r / max(1, freq_rows - 1)) for r in range(freq_rows)]
    else:
        log_min = math.log10(min_hz)
        log_max = math.log10(nyquist)
        freqs = [
            10.0 ** (log_min + (log_max - log_min) * (r / max(1, freq_rows - 1)))
            for r in range(freq_rows)
        ]

    if not mono or sample_rate <= 0:
        return [[0.0] * time_cols for _ in range(freq_rows)], freqs

    n = len(mono)
    win_size = min(256, max(32, n // max(1, time_cols // 2)))
    two_pi = 2.0 * math.pi
    coeffs = [2.0 * math.cos(two_pi * f / sample_rate) for f in freqs]

    raw_grid = [[0.0] * time_cols for _ in range(freq_rows)]
    max_db = -80.0
    min_db = -72.0

    for c in range(time_cols):
        center = int((c + 0.5) * n / time_cols)
        start = max(0, min(n - win_size, center - win_size // 2))
        seg = mono[start : start + win_size]
        if not seg:
            continue
        for r, coeff in enumerate(coeffs):
            s1 = 0.0
            s2 = 0.0
            for idx, x in enumerate(seg):
                # Hann window weight
                w = 0.5 - 0.5 * math.cos(two_pi * idx / max(1, len(seg) - 1))
                s0 = (x * w) + coeff * s1 - s2
                s2 = s1
                s1 = s0
            power = max(1e-12, (s1 * s1 + s2 * s2 - coeff * s1 * s2) / max(1, len(seg)))
            db = 10.0 * math.log10(power)
            raw_grid[r][c] = db
            if db > max_db:
                max_db = db

    span = max(12.0, max_db - min_db)
    norm_grid = [
        [max(0.0, min(1.0, (raw_grid[r][c] - (max_db - span)) / span)) for c in range(time_cols)]
        for r in range(freq_rows)
    ]
    return norm_grid, freqs


def render_audio_visual_feedback(
    source_path: str | Path,
    *,
    width: int = 900,
    height: int = 480,
    save_preview_path: str | Path | None = None,
) -> dict[str, Any]:
    """Render a 3-panel dark-mode Audio Visual Feedback Sheet PNG and return `png_bytes` + analysis dict."""
    t0 = time.perf_counter()
    path = Path(source_path)
    analysis = analyze_audio(path)

    try:
        ch_samples, sample_rate, _ = read_pcm_samples(path)
    except ValueError:
        ch_samples = [[]]
        sample_rate = analysis.sample_rate or 44100

    width = max(480, int(width))
    height = max(320, int(height))

    img = Image.new("RGB", (width, height), (9, 9, 11))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    # Header bar
    draw.rectangle([0, 0, width - 1, 30], fill=(24, 24, 27), outline=(39, 39, 42))
    header_title = (
        f"SONIC SYNTHESIS · {path.name} ({analysis.format_id}) · "
        f"{analysis.sample_rate} Hz · {analysis.channels}ch · {analysis.bit_depth}-bit · "
        f"{analysis.duration_sec:.3f}s"
    )
    draw.text((12, 8), header_title, fill=(244, 244, 245), font=font)

    margin_x = 54
    right_x = width - 14
    plot_w = max(100, right_x - margin_x)

    # Panel vertical layout
    avail_h = height - 42
    p1_top = 36
    p1_bot = p1_top + int(avail_h * 0.35)
    p2_top = p1_bot + 8
    p2_bot = p2_top + int(avail_h * 0.34)
    p3_top = p2_bot + 8
    p3_bot = height - 8

    num_frames = len(ch_samples[0]) if ch_samples and ch_samples[0] else 0
    mono = (
        [
            sum(ch_samples[c][i] for c in range(len(ch_samples))) / len(ch_samples)
            for i in range(num_frames)
        ]
        if num_frames > 0
        else []
    )
    dur = max(0.001, analysis.duration_sec if analysis.duration_sec > 0 else (num_frames / max(1, sample_rate)))

    # -----------------------------------------------------------------------
    # PANEL 1: Time-Domain Waveform + Silence Shading + Clipping Markers + Grid
    # -----------------------------------------------------------------------
    draw.rectangle([margin_x, p1_top, right_x, p1_bot], fill=(15, 15, 20), outline=(45, 45, 52))
    p1_mid = (p1_top + p1_bot) // 2
    p1_half = max(10, (p1_bot - p1_top) // 2 - 6)

    # Shade detected silence intervals
    for s_start, s_end in analysis.silence_intervals:
        sx0 = margin_x + int(max(0.0, min(1.0, s_start / dur)) * plot_w)
        sx1 = margin_x + int(max(0.0, min(1.0, s_end / dur)) * plot_w)
        if sx1 > sx0:
            draw.rectangle([sx0, p1_top + 1, sx1, p1_bot - 1], fill=(28, 22, 38))

    # Time ruler grid lines
    grid_divisions = 8
    for g in range(grid_divisions + 1):
        gx = margin_x + int(g * plot_w / grid_divisions)
        draw.line([(gx, p1_top), (gx, p1_bot)], fill=(32, 32, 40), width=1)
        t_val = (g / grid_divisions) * dur
        t_label = f"{t_val * 1000:.0f}ms" if dur < 1.0 else f"{t_val:.2f}s"
        draw.text((max(margin_x, min(right_x - 36, gx - 12)), p1_bot - 13), t_label, fill=(140, 140, 155), font=font)

    # Center zero line & dB labels
    draw.line([(margin_x, p1_mid), (right_x, p1_mid)], fill=(55, 55, 68), width=1)
    draw.text((6, p1_top + 2), "+1.0", fill=(161, 161, 170), font=font)
    draw.text((6, p1_mid - 5), " 0.0", fill=(161, 161, 170), font=font)
    draw.text((6, p1_bot - 12), "-1.0", fill=(161, 161, 170), font=font)

    if num_frames > 0:
        for px in range(plot_w):
            i0 = int(px * num_frames / plot_w)
            i1 = max(i0 + 1, int((px + 1) * num_frames / plot_w))
            seg_l = ch_samples[0][i0:i1]
            min_l = min(seg_l, default=0.0)
            max_l = max(seg_l, default=0.0)
            x_coord = margin_x + px
            y_top = p1_mid - int(max(-1.0, min(1.0, max_l)) * p1_half)
            y_bot = p1_mid - int(max(-1.0, min(1.0, min_l)) * p1_half)
            draw.line([(x_coord, y_top), (x_coord, y_bot)], fill=(34, 211, 238), width=1)

            if len(ch_samples) > 1:
                seg_r = ch_samples[1][i0:i1]
                min_r = min(seg_r, default=0.0)
                max_r = max(seg_r, default=0.0)
                yr_top = p1_mid - int(max(-1.0, min(1.0, max_r)) * p1_half)
                yr_bot = p1_mid - int(max(-1.0, min(1.0, min_r)) * p1_half)
                draw.line([(x_coord, yr_top), (x_coord, yr_bot)], fill=(167, 139, 250), width=1)

            # Red clipping markers
            peak_col = max(abs(min_l), abs(max_l))
            if peak_col >= 0.999:
                draw.line([(x_coord, p1_top + 1), (x_coord, p1_top + 7)], fill=(239, 68, 68), width=2)
                draw.line([(x_coord, p1_bot - 7), (x_coord, p1_bot - 1)], fill=(239, 68, 68), width=2)

    draw.text(
        (margin_x + 6, p1_top + 4),
        f"1. TIME-DOMAIN WAVEFORM (Silence Gaps: {len(analysis.silence_intervals)} | Clipped: {analysis.clipping_sample_count})",
        fill=(228, 228, 231),
        font=font,
    )

    # -----------------------------------------------------------------------
    # PANEL 2: Frequency Spectrum / Spectrogram Heatmap (50 Hz .. Nyquist)
    # -----------------------------------------------------------------------
    draw.rectangle([margin_x, p2_top, right_x, p2_bot], fill=(15, 15, 20), outline=(45, 45, 52))
    p2_h = max(20, p2_bot - p2_top - 2)
    time_cols = min(120, max(32, plot_w // 6))
    freq_rows = min(32, max(12, p2_h // 4))
    spec_grid, freqs = _compute_stft_grid(mono, sample_rate, time_cols=time_cols, freq_rows=freq_rows)

    cell_w = plot_w / time_cols
    cell_h = p2_h / freq_rows
    for r in range(freq_rows):
        # Row 0 at bottom (low freq), row freq_rows-1 at top (high freq)
        inv_r = freq_rows - 1 - r
        y0 = int(p2_top + 1 + inv_r * cell_h)
        y1 = int(p2_top + 1 + (inv_r + 1) * cell_h) + 1
        row_vals = spec_grid[r]
        for c in range(time_cols):
            x0 = int(margin_x + 1 + c * cell_w)
            x1 = int(margin_x + 1 + (c + 1) * cell_w) + 1
            color = _heat_color(row_vals[c])
            draw.rectangle([x0, y0, min(right_x - 1, x1), min(p2_bot - 1, y1)], fill=color)

    # Frequency axis labels
    for frac, row_idx in ((0.0, freq_rows - 1), (0.5, freq_rows // 2), (1.0, 0)):
        f_val = freqs[row_idx]
        lbl = f"{f_val / 1000:.1f}k" if f_val >= 1000 else f"{f_val:.0f}Hz"
        ly = int(p2_top + 2 + frac * (p2_h - 12))
        draw.text((6, ly), lbl, fill=(161, 161, 170), font=font)

    draw.text(
        (margin_x + 6, p2_top + 4),
        f"2. FREQUENCY SPECTRUM / SPECTROGRAM (Dominant: {analysis.dominant_frequency_hz:.1f} Hz)",
        fill=(244, 244, 245),
        font=font,
    )

    # -----------------------------------------------------------------------
    # PANEL 3: ITU-R BS.1770 / EBU R128 Loudness & Peak dBFS Timeline + Badge
    # -----------------------------------------------------------------------
    draw.rectangle([margin_x, p3_top, right_x, p3_bot], fill=(15, 15, 20), outline=(45, 45, 52))
    badge_h = 26
    timeline_bot = p3_bot - badge_h - 2
    timeline_h = max(16, timeline_bot - p3_top - 4)

    draw.text((6, p3_top + 2), " 0dB", fill=(161, 161, 170), font=font)
    draw.text((6, p3_top + timeline_h // 2), "-30dB", fill=(161, 161, 170), font=font)
    draw.text((6, timeline_bot - 12), "-60dB", fill=(161, 161, 170), font=font)

    if num_frames > 0:
        n_bins = min(plot_w, 180)
        peak_pts: list[tuple[int, int]] = []
        rms_pts: list[tuple[int, int]] = []
        for b in range(n_bins):
            i0 = int(b * num_frames / n_bins)
            i1 = max(i0 + 1, int((b + 1) * num_frames / n_bins))
            chunk = mono[i0:i1]
            pk = max((abs(x) for x in chunk), default=0.0)
            rm = math.sqrt(sum(x * x for x in chunk) / len(chunk)) if chunk else 0.0
            pk_db = max(-60.0, min(0.0, 20.0 * math.log10(pk) if pk > 1e-5 else -60.0))
            rm_db = max(-60.0, min(0.0, 20.0 * math.log10(rm) if rm > 1e-5 else -60.0))
            bx = margin_x + int(b * plot_w / max(1, n_bins - 1))
            py = p3_top + 4 + int((-pk_db / 60.0) * (timeline_h - 6))
            ry = p3_top + 4 + int((-rm_db / 60.0) * (timeline_h - 6))
            peak_pts.append((bx, py))
            rms_pts.append((bx, ry))

        if len(peak_pts) >= 2:
            draw.line(peak_pts, fill=(251, 191, 36), width=1)
        if len(rms_pts) >= 2:
            draw.line(rms_pts, fill=(16, 185, 129), width=2)

    draw.text(
        (margin_x + 6, p3_top + 4),
        "3. ITU-R BS.1770 / EBU R128 SHORT-TERM LOUDNESS (Green=RMS/LUFS, Amber=Peak dBFS)",
        fill=(228, 228, 231),
        font=font,
    )

    # Bottom metadata readout badge bar
    draw.rectangle([margin_x + 2, timeline_bot, right_x - 2, p3_bot - 2], fill=(24, 24, 30), outline=(63, 63, 70))
    badge_text = (
        f"Peak dBFS: {analysis.peak_dbfs:.2f} dB  |  "
        f"True-Peak: {analysis.true_peak_dbfs:.2f} dB  |  "
        f"RMS dBFS: {analysis.rms_dbfs:.2f} dB  |  "
        f"LUFS: {analysis.integrated_lufs:.2f}  |  "
        f"Clipped Samples: {analysis.clipping_sample_count}  |  "
        f"Dominant Hz: {analysis.dominant_frequency_hz:.1f} Hz"
    )
    draw.text((margin_x + 10, timeline_bot + 7), badge_text, fill=(34, 211, 238), font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    preview_path_str: str | None = None
    if save_preview_path is not None:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        preview_path_str = str(out_p.resolve())

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "path": str(path.resolve()),
        "preview_path": preview_path_str,
        "width": width,
        "height": height,
        "render_time_ms": elapsed_ms,
        "panels": [
            "time_domain_waveform",
            "frequency_spectrum_spectrogram",
            "itu_bs1770_loudness_timeline",
        ],
        "badge": {
            "Peak dBFS": analysis.peak_dbfs,
            "RMS dBFS": analysis.rms_dbfs,
            "LUFS": analysis.integrated_lufs,
            "Clipped Samples": analysis.clipping_sample_count,
            "Dominant Hz": analysis.dominant_frequency_hz,
        },
        "analysis": analysis.to_dict(),
        "png_bytes": png_bytes,
    }
