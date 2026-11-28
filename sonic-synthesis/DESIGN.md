# Sonic Synthesis — Architecture &amp; Standards Design (`v0.1.0`)

## 1. Architectural Goal

Provide **Code Puppy**, **`pydantic-ai`**, and the **Tanukura · Bento** suite with an in-process, zero-daemon audio, acoustic, DSP, and MIDI synthesis engine that lets multimodal coding agents *see* sound through a deterministic **3-Panel Audio Visual Feedback Sheet PNG**.

---

## 2. Agentic Audio-Visual Feedback Loop

```mermaid
sequenceDiagram
    participant Agent as Code Puppy / LLM Agent
    participant Plugin as SonicSynthesis Toolset
    participant Engine as Pure-Python DSP & MIDI Engine (engine.py)
    participant Standards as Binary Standards Validator (standards.py)
    participant Vision as 3-Panel Sheet Renderer (visual_feedback.py)

    Agent->>Plugin: audio_synthesize / audio_edit / audio_render_feedback
    Plugin->>Engine: Synthesize waveform / apply DSP ops / render MIDI notes
    Engine->>Standards: Validate RIFF WAVE / AIFF / FLAC / OGG / MIDI / WebVTT chunks
    Engine->>Engine: Compute Peak/True-Peak dBFS, RMS, BS.1770 LUFS, Goertzel DFT Hz, silence gaps
    Plugin->>Vision: Render 3-panel dark-mode PNG (Waveform + Spectrogram + Loudness Timeline)
    Vision-->>Agent: ToolReturn(BinaryContent(image/png) + AudioAnalysisReport JSON)
    Note over Agent: Agent inspects waveform clipping, silence gaps & spectrum in 1 turn
```

---

## 3. Module Architecture

| Module | Responsibility |
| :--- | :--- |
| [`src/sonic_synthesis/standards.py`](src/sonic_synthesis/standards.py) | `AUDIO_STANDARDS_REGISTRY` mapping 6 canonical standards (`WAV`, `FLAC`, `OGG`/`OPUS`, `AIFF`, `MIDI`, `WEBVTT`) to their governing bodies (`Microsoft/IBM`, `EBU`, `IETF`, `Xiph.Org`, `Apple/EA`, `MMA`, `W3C`) and binary chunk/header compliance validators. |
| [`src/sonic_synthesis/engine.py`](src/sonic_synthesis/engine.py) | Pure-Python waveform synthesizer (`sine`, `square`, `sawtooth`, `triangle`, `white_noise`, `chirp`, `chord`) with ADSR envelopes, acoustic analyzer (True-Peak dBFS, RMS dBFS, K-weighted ITU-R BS.1770-5 / EBU R128 LUFS, DC offset, zero-crossing rate, Goertzel DFT dominant frequency, silence detector), 9-op deterministic DSP editor, and SMF 1.0 MIDI generator + polyphonic MIDI-to-WAV synthesizer. |
| [`src/sonic_synthesis/visual_feedback.py`](src/sonic_synthesis/visual_feedback.py) | Pillow-based dark-mode 3-panel PNG compositor: (1) Time-Domain Waveform with red clipping markers, purple silence-gap shading, and time ruler grid; (2) Short-Time DFT Frequency Spectrum/Spectrogram heatmap from 50 Hz to Nyquist; (3) ITU-R BS.1770 Short-Term Loudness &amp; Peak dBFS timeline with telemetry badge. |
| [`src/sonic_synthesis/code_puppy_plugin.py`](src/sonic_synthesis/code_puppy_plugin.py) | `pydantic-ai` `FunctionToolset` (`get_toolset()`), `ToolReturn` + `BinaryContent(media_type="image/png")` wrapper, 7 agent tools, Code Puppy callback bridge, and `install_into_code_puppy()` UC tool generator (`bento.sonic_synthesis`). |
| [`src/sonic_synthesis/cli.py`](src/sonic_synthesis/cli.py) | `sonic-synthesis` (`ssynth`) Typer CLI (`standards`, `inspect`, `validate`, `synthesize`, `edit`, `midi`, `render`, `install-puppy`). |
