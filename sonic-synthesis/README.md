<div align="center">

<a href="https://github.com/tanukura">
  <img src="docs/assets/tanukura-bento-shield.svg" alt="Tanukura Bento Suite v0.0.1" width="328" />
</a>

<br />

# Sonic Synthesis

**Standards-Governed Audio, Acoustic &amp; MIDI Synthesis, Deterministic DSP Editing, and 3-Panel Agentic Visual-Feedback Studio**

<p>
  <a href="https://github.com/tanukura"><img src="https://img.shields.io/badge/Tanukura-Bento_v0.0.1-BA2F1D?style=flat" alt="Tanukura Bento v0.0.1" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-0EA5E9?style=flat" alt="License MIT" /></a>
  <a href="DESIGN.md"><img src="https://img.shields.io/badge/Docs-DESIGN.md-10B981?style=flat" alt="Design Doc" /></a>
  <img src="https://img.shields.io/badge/Engine-Pure_Python_DSP_%2B_Pillow-06B6D4?style=flat" alt="Pure Python DSP + Pillow" />
  <img src="https://img.shields.io/badge/Standards-EBU_·_IETF_·_ITU--R_·_MMA_·_W3C-8B5CF6?style=flat" alt="Standards Governed" />
  <img src="https://img.shields.io/badge/Agentic-Code_Puppy_%2B_pydantic--ai-F59E0B?style=flat" alt="Code Puppy Plugin" />
</p>

</div>

---

## Overview

**Sonic Synthesis** (`sonic-synthesis` / `ssynth`) gives coding and vision agents eyes and ears for audio engineering, procedural sound design, MIDI composition, and broadcast loudness compliance—running 100% in-process with **zero external C/FFmpeg runtime dependencies and zero background servers**:

1. **3-Panel Dark-Mode Audio Visual Feedback Sheet (`render_audio_visual_feedback`):**
   Converts any audio or MIDI file into a high-contrast 3-panel diagnostic PNG sheet returned directly to vision-capable LLMs via `pydantic_ai.ToolReturn` + `BinaryContent(media_type="image/png")`:
   - **Top Panel:** Time-domain Waveform (L/R or mono envelope, red clipping markers, purple silence-gap shading, and millisecond/second time ruler grid).
   - **Middle Panel:** Frequency Spectrum / Spectrogram heatmap (short-time Goertzel/DFT energy across logarithmically spaced frequency bands from 50 Hz to Nyquist with Hz labels).
   - **Bottom Panel:** ITU-R BS.1770-5 / EBU R128 Short-Term Loudness &amp; Peak dBFS timeline + metadata readout badge (`Peak dBFS`, `True-Peak`, `RMS dBFS`, `LUFS`, `Clipped Samples`, `Dominant Hz`).
2. **Standards-Governed Binary &amp; Structural Compliance (`AUDIO_STANDARDS_REGISTRY`):**
   Validates container headers, chunks, stream descriptors, and timed-text syntax against the official specifications of **Microsoft/IBM, EBU, IETF, Xiph.Org, Apple/EA, the MIDI Manufacturers Association, and W3C**.
3. **Pure-Python Procedural Synthesis, Deterministic DSP &amp; MIDI-to-WAV Rendering:**
   Synthesizes waveforms (`sine`, `square`, `sawtooth`, `triangle`, `white_noise`, `chirp`, `chord`) with ADSR envelopes, runs 9 deterministic DSP operations (`trim`, `fade`, `normalize`, `gain`, `mix`, `reverse`, `silence_pad`, `remove_dc_offset`, `resample`), and generates Standard MIDI Files (`.mid`) with direct polyphonic harmonic rendering to `.wav`.

---

## Canonical Audio, MIDI &amp; Timed-Text Standards Registry

| Format ID | Extensions | Creating / Maintaining Body | Governing Standards Enforced |
| :--- | :--- | :--- | :--- |
| **`WAV`** | `.wav`, `.wave`, `.bwf` | **Microsoft, IBM &amp; EBU** | **RIFF WAVE 1.0**, **EBU Tech 3285 (BWF)**, **ITU-R BS.1352**, **RFC 2361** — `RIFF....WAVE` header, `fmt ` chunk format tags (`0x0001` PCM, `0x0003` IEEE Float, `0xFFFE` Extensible), `BlockAlign`, `ByteRate`, and `data` chunk bounds |
| **`FLAC`** | `.flac` | **IETF CELLAR WG &amp; Xiph.Org** | **IETF RFC 9639** — 4-byte `fLaC` magic, mandatory first `STREAMINFO` block (type 0, 34 bytes), block-size bounds, 20-bit sample rate, channel count, bit depth, total samples, and 16-byte MD5 signature |
| **`OGG` / `OPUS`** | `.ogg`, `.opus`, `.oga` | **IETF &amp; Xiph.Org** | **IETF RFC 3533 (Ogg)**, **IETF RFC 6716 / RFC 7845 (Opus)**, **Vorbis I** — `OggS` capture pattern, BOS page flag (`0x02`), segment table framing, `OpusHead` or `\x01vorbis` identification header |
| **`AIFF`** | `.aiff`, `.aif`, `.aifc` | **Apple Inc. &amp; Electronic Arts** | **Apple AIFF v1.3**, **AIFF-C**, **EA IFF 85** — `FORM....AIFF`/`AIFC` header, `COMM` chunk with 80-bit IEEE 754 extended sample rate, and `SSND` chunk bounds |
| **`MIDI`** | `.mid`, `.midi`, `.smf` | **MIDI Manufacturers Association (MMA)** | **MMA SMF 1.0**, **MIDI 2.0**, **RFC 6295** — `MThd` header chunk, format `0`/`1`/`2`, track count matching `MTrk` chunks, non-zero time division, and VLQ event framing |
| **`WEBVTT`** | `.vtt`, `.webvtt` | **W3C Timed Text Working Group** | **W3C WebVTT**, **RFC 8216** — UTF-8 `WEBVTT` header signature and `[HH:]MM:SS.mmm --> [HH:]MM:SS.mmm` strictly increasing cue timestamps |

---

## Code Puppy &amp; `pydantic-ai` Toolset

| Tool Name | Vision (`BinaryContent`) | Capabilities |
| :--- | :---: | :--- |
| **`audio_render_feedback`** | Yes (`image/png`) | Renders a 3-panel dark-mode Audio Visual Feedback Sheet PNG (Waveform, Spectrogram, ITU-R BS.1770 Loudness + telemetry badge). |
| **`audio_synthesize`** | Yes (`image/png`) | Synthesizes `sine`, `square`, `sawtooth`, `triangle`, `white_noise`, `chirp`, or `chord` with ADSR envelope to `.wav`/`.aiff`/`.mid` and returns visual feedback. |
| **`audio_edit`** | Yes (`image/png`) | Applies deterministic DSP chains (`trim`, `fade`, `normalize`, `gain`, `mix`, `reverse`, `silence_pad`, `remove_dc_offset`, `resample`) and returns visual feedback. |
| **`audio_analyze`** | JSON Report | Computes duration, sample rate, channels, bit depth, True-Peak dBFS, RMS dBFS, integrated LUFS, DC offset, ZCR, dominant frequency (Hz), clipping count, and silence intervals. |
| **`audio_validate`** | JSON Report | Validates binary headers and chunk structures against `WAV`, `FLAC`, `OGG`/`OPUS`, `AIFF`, `MIDI`, and `WEBVTT` specifications. |
| **`audio_midi_create`** | JSON / Optional PNG | Creates a valid SMF 1.0 `.mid` file from note dicts and optionally synthesizes it directly into a `.wav` file. |
| **`audio_standards_info`** | JSON Report | Queries organizing bodies, specification IDs, encodings, and structural rules for one or all 6 standards. |

---

## CLI Quick Start (`sonic-synthesis` / `ssynth`)

### 1. Make `sonic-synthesis` &amp; `ssynth` runnable from any directory (e.g. `PS F:\>`)
```powershell
# Install globally onto your PATH (~/.local/bin) as an editable uv tool (one-time setup):
uv tool install --python 3.13 --editable "<path-to-tanukura-tools>\sonic-synthesis" --force

# Or run from any folder without global install using --project:
uv run --project "<path-to-tanukura-tools>" sonic-synthesis standards
```

### 2. Core CLI Commands
```powershell
# List all 6 governing audio, MIDI & timed-text standards (or use short alias `ssynth`)
sonic-synthesis standards

# Synthesize a 440 Hz A4 sine wave and render its 3-panel visual feedback PNG
sonic-synthesis synthesize tone.wav --waveform sine --frequency 440 --duration 1.0
sonic-synthesis render tone.wav -o tone.feedback.png

# Run a deterministic DSP pipeline (remove DC offset, fade in/out, normalize to -1.0 dBFS)
sonic-synthesis edit tone.wav -o tone_mastered.wav --ops '[{"op":"remove_dc_offset"},{"op":"fade","fade_in_sec":0.05,"fade_out_sec":0.05},{"op":"normalize","target_dbfs":-1.0}]'

# Create a MIDI sequence and render it directly to WAV
sonic-synthesis midi melody.mid --tempo 120 --render-wav melody.wav

# Install the bento.sonic_synthesis UC tool into Code Puppy
sonic-synthesis install-puppy
```

---

## License

Copyright (C) 2026 Tanukura. Released under the **MIT License (`MIT`)**. See [`LICENSE`](LICENSE).
