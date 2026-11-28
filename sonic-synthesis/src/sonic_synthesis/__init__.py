"""Sonic Synthesis — Standards-governed audio, acoustic & MIDI synthesis, DSP editing, and 3-panel visual feedback."""

from __future__ import annotations

from sonic_synthesis.code_puppy_plugin import (
    TOOL_NAMES,
    audio_analyze,
    audio_edit,
    audio_midi_create,
    audio_render_feedback,
    audio_standards_info,
    audio_synthesize,
    audio_validate,
    get_toolset,
    install_into_code_puppy,
)
from sonic_synthesis.engine import (
    AudioAnalysisReport,
    EditAudioResult,
    MidiGenerationResult,
    SynthesisResult,
    analyze_audio,
    edit_audio,
    generate_midi,
    read_pcm_samples,
    render_midi_to_wav,
    synthesize_audio,
    write_pcm_file,
)
from sonic_synthesis.standards import (
    AUDIO_STANDARDS_REGISTRY,
    AudioStandardFinding,
    AudioStandardSpec,
    AudioValidationReport,
    get_audio_standard_spec,
    validate_audio_standard,
)
from sonic_synthesis.visual_feedback import render_audio_visual_feedback

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AUDIO_STANDARDS_REGISTRY",
    "AudioAnalysisReport",
    "AudioStandardFinding",
    "AudioStandardSpec",
    "AudioValidationReport",
    "EditAudioResult",
    "MidiGenerationResult",
    "SynthesisResult",
    "TOOL_NAMES",
    "analyze_audio",
    "audio_analyze",
    "audio_edit",
    "audio_midi_create",
    "audio_render_feedback",
    "audio_standards_info",
    "audio_synthesize",
    "audio_validate",
    "edit_audio",
    "generate_midi",
    "get_audio_standard_spec",
    "get_toolset",
    "install_into_code_puppy",
    "read_pcm_samples",
    "render_audio_visual_feedback",
    "render_midi_to_wav",
    "synthesize_audio",
    "validate_audio_standard",
    "write_pcm_file",
]
