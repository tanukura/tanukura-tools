"""Code Puppy & pydantic-ai Toolset Plugin for Sonic Synthesis.

Exposes 7 standards-governed audio, acoustic, MIDI, and 3-panel visual-feedback tools:
- `audio_render_feedback` (Vision `ToolReturn` + `BinaryContent(image/png)`)
- `audio_synthesize` (Vision `ToolReturn` + `BinaryContent(image/png)`)
- `audio_edit` (Vision `ToolReturn` + `BinaryContent(image/png)`)
- `audio_analyze`
- `audio_validate`
- `audio_midi_create`
- `audio_standards_info`
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from sonic_synthesis.engine import (
    analyze_audio,
    edit_audio,
    generate_midi,
    synthesize_audio,
)
from sonic_synthesis.standards import (
    AUDIO_STANDARDS_REGISTRY,
    get_audio_standard_spec,
    validate_audio_standard,
)
from sonic_synthesis.visual_feedback import render_audio_visual_feedback

TOOL_NAMES: tuple[str, ...] = (
    "audio_render_feedback",
    "audio_synthesize",
    "audio_edit",
    "audio_analyze",
    "audio_validate",
    "audio_midi_create",
    "audio_standards_info",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to Sonic Synthesis (`audio_*` tools), a standards-governed audio, acoustic, "
    "DSP editing, MIDI synthesis, and 3-panel visual-feedback studio. Whenever you synthesize or "
    "modify audio, inspect the returned 3-panel visual feedback sheet PNG (Time-Domain Waveform, "
    "Frequency Spectrum/Spectrogram, and ITU-R BS.1770/EBU R128 Loudness timeline) to verify "
    "amplitude, clipping, silence intervals, and dominant frequencies."
)


def _to_json_safe(value: Any) -> Any:
    """Normalize any tool return payload into pure JSON-safe primitives for Pydantic & pydantic-ai contract stability."""
    try:
        from pydantic_core import to_jsonable_python

        return to_jsonable_python(value, fallback=str)
    except Exception:  # noqa: BLE001
        if isinstance(value, dict):
            return {str(k): _to_json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_to_json_safe(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if hasattr(value, "model_dump"):
            return _to_json_safe(value.model_dump(mode="json"))
        return value


def _build_tool_error(tool_name: str, exc: BaseException) -> dict[str, Any]:
    """Build a contract-stable, LLM-actionable error response so pydantic-ai never aborts the agent turn."""
    msg = str(exc).strip() or type(exc).__name__
    return {
        "ok": False,
        "success": False,
        "valid": False,
        "tool": tool_name,
        "error_type": type(exc).__name__,
        "error": msg,
        "hint": "Check audio/MIDI path, waveform/DSP parameters, and sample rate, then retry.",
    }


def _coerce_list_of_dicts(val: list[dict[str, Any]] | dict[str, Any] | str | None) -> list[dict[str, Any]]:
    if val is None:
        return []
    if isinstance(val, dict):
        return [val]
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in ("none", "null"):
            return []
        import ast as _ast

        for loader in (json.loads, _ast.literal_eval):
            try:
                parsed = loader(s)
                if isinstance(parsed, dict):
                    return [parsed]
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)]
            except Exception:  # noqa: BLE001
                continue
        return []
    if isinstance(val, (list, tuple)):
        return [x for x in val if isinstance(x, dict)]
    return []


def _wrap_vision_return(
    summary_dict: dict[str, Any],
    png_bytes: bytes | None,
) -> Any:
    """Wrap tool output in `pydantic_ai.ToolReturn` with `BinaryContent` PNG attachment when available."""
    summary_dict = _to_json_safe(summary_dict)
    if png_bytes is None:
        return summary_dict
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: summary_dict[k]
            for k in ("ok", "valid", "format_id", "output_path", "sample_rate", "duration_sec")
            if k in summary_dict
        }
        return ToolReturn(
            return_value=summary_dict,
            content=[BinaryContent(data=png_bytes, media_type="image/png")],
            metadata=light_meta,
        )
    except ImportError:
        fallback = dict(summary_dict)
        fallback["png_byte_length"] = len(png_bytes)
        return fallback


def audio_render_feedback(
    source_path: str,
    width: int | float = 900,
    height: int | float = 480,
    save_preview_path: str | None = None,
) -> Any:
    """Render a 3-panel dark-mode Audio Visual Feedback Sheet PNG (Waveform, Spectrogram, ITU-R BS.1770 Loudness) for any audio or MIDI file."""
    try:
        fb = render_audio_visual_feedback(
            source_path,
            width=int(round(float(width or 900))),
            height=int(round(float(height or 480))),
            save_preview_path=save_preview_path,
        )
        png_bytes = fb.pop("png_bytes")
        return _wrap_vision_return(fb, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_render_feedback", exc)


def audio_synthesize(
    output_path: str,
    waveform: str = "sine",
    frequency_hz: float = 440.0,
    end_frequency_hz: float = 880.0,
    chord_frequencies: list[float] | None = None,
    duration_sec: float = 1.0,
    sample_rate: int | float = 44100,
    channels: int | float = 1,
    bit_depth: int | float = 16,
    amplitude: float = 0.8,
    envelope_adsr: tuple[float, float, float, float] | list[float] | None = (0.02, 0.05, 0.8, 0.05),
    include_visual_feedback: bool = True,
) -> Any:
    """Synthesize a standards-compliant WAV, AIFF, or MIDI waveform (`sine`, `square`, `sawtooth`, `triangle`, `white_noise`, `chirp`, `chord`) and return its 3-panel visual feedback PNG."""
    try:
        adsr_tuple: tuple[float, float, float, float] | None = None
        if envelope_adsr is not None and len(envelope_adsr) == 4:
            adsr_tuple = (
                float(envelope_adsr[0]),
                float(envelope_adsr[1]),
                float(envelope_adsr[2]),
                float(envelope_adsr[3]),
            )
        res = synthesize_audio(
            output_path,
            waveform=waveform,
            frequency_hz=float(frequency_hz),
            end_frequency_hz=float(end_frequency_hz),
            chord_frequencies=chord_frequencies,
            duration_sec=float(duration_sec),
            sample_rate=int(round(float(sample_rate or 44100))),
            channels=int(round(float(channels or 1))),
            bit_depth=int(round(float(bit_depth or 16))),
            amplitude=float(amplitude),
            envelope_adsr=adsr_tuple,
        )
        summary = _to_json_safe(res.to_dict())
        if not include_visual_feedback:
            return summary
        fb = render_audio_visual_feedback(res.output_path)
        png_bytes = fb.pop("png_bytes")
        summary["visual_feedback"] = _to_json_safe(fb)
        return _wrap_vision_return(summary, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_synthesize", exc)


def audio_edit(
    source_path: str,
    operations: list[dict[str, Any]] | dict[str, Any] | str,
    output_path: str | None = None,
    include_visual_feedback: bool = True,
) -> Any:
    """Apply deterministic DSP edits (`trim`, `fade`, `normalize`, `gain`, `mix`, `reverse`, `silence_pad`, `remove_dc_offset`, `resample`) and return the updated 3-panel visual feedback PNG."""
    try:
        ops_list = _coerce_list_of_dicts(operations)
        res = edit_audio(source_path, output_path=output_path, operations=ops_list)
        summary = _to_json_safe(res.to_dict())
        if not include_visual_feedback:
            return summary
        fb = render_audio_visual_feedback(res.output_path)
        png_bytes = fb.pop("png_bytes")
        summary["visual_feedback"] = _to_json_safe(fb)
        return _wrap_vision_return(summary, png_bytes)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_edit", exc)


def audio_analyze(source_path: str) -> dict[str, Any]:
    """Analyze an audio, MIDI, or WebVTT file for duration, sample rate, True-Peak dBFS, RMS dBFS, ITU-R BS.1770 LUFS, DC offset, dominant frequency, clipping, and silence intervals."""
    try:
        return _to_json_safe(analyze_audio(source_path).to_dict())
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_analyze", exc)


def audio_validate(source_path: str, filename_hint: str = "") -> dict[str, Any]:
    """Validate an audio, MIDI, or WebVTT file against its governing body's binary/structural specification (WAV/BWF, FLAC RFC 9639, OGG/Opus RFC 3533/6716, AIFF, MIDI SMF, W3C WebVTT)."""
    try:
        return _to_json_safe(validate_audio_standard(source_path, filename_hint=filename_hint).model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_validate", exc)


def audio_midi_create(
    output_path: str,
    tempo_bpm: int | float = 120,
    notes: list[dict[str, Any]] | dict[str, Any] | str | None = None,
    render_wav_path: str | None = None,
    sample_rate: int | float = 44100,
    include_visual_feedback: bool = False,
) -> Any:
    """Create a Standard MIDI File (`.mid`) from a list of note events and optionally render it directly to a RIFF WAVE (`.wav`) file."""
    try:
        coerced_notes = _coerce_list_of_dicts(notes) if notes is not None else None
        res = generate_midi(
            output_path,
            tempo_bpm=int(round(float(tempo_bpm or 120))),
            notes=coerced_notes,
            render_wav_path=render_wav_path,
            sample_rate=int(round(float(sample_rate or 44100))),
        )
        summary = _to_json_safe(res.to_dict())
        if include_visual_feedback:
            target = res.rendered_wav_path or res.midi_path
            fb = render_audio_visual_feedback(target)
            png_bytes = fb.pop("png_bytes")
            summary["visual_feedback"] = _to_json_safe(fb)
            return _wrap_vision_return(summary, png_bytes)
        return summary
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_midi_create", exc)


def audio_standards_info(format_id: str | None = None) -> dict[str, Any]:
    """Query the governing body, specification IDs, encodings, metadata containers, and structural rules for one or all supported audio/MIDI/caption standards."""
    try:
        if format_id:
            spec = get_audio_standard_spec(format_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown audio standard '{format_id}'.",
                    "available_formats": sorted(AUDIO_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "count": len(AUDIO_STANDARDS_REGISTRY),
                "standards": {k: v.to_dict() for k, v in AUDIO_STANDARDS_REGISTRY.items()},
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("audio_standards_info", exc)


# Tool function aliases matching Chroma Canon naming conventions
tool_audio_render_feedback = audio_render_feedback
tool_audio_synthesize = audio_synthesize
tool_audio_edit = audio_edit
tool_audio_analyze = audio_analyze
tool_audio_validate = audio_validate
tool_audio_midi_create = audio_midi_create
tool_audio_standards_info = audio_standards_info


class _FallbackToolset:
    """Lightweight fallback toolset when `pydantic_ai` is not installed in the current environment."""

    def __init__(self, toolset_id: str = "sonic_synthesis") -> None:
        self.id = toolset_id
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool_plain(
        self,
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        del metadata

        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            t_name = name or fn.__name__
            self.tools[t_name] = fn
            return fn

        return _decorator


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 7 Sonic Synthesis tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    vision_tools = {
        "audio_render_feedback": audio_render_feedback,
        "audio_synthesize": audio_synthesize,
        "audio_edit": audio_edit,
    }
    plain_tools = {
        "audio_analyze": audio_analyze,
        "audio_validate": audio_validate,
        "audio_midi_create": audio_midi_create,
        "audio_standards_info": audio_standards_info,
    }
    registered: dict[str, Callable[..., Any]] = {}
    for name, fn in vision_tools.items():
        try:
            decorated = target.tool_plain(name=name, metadata={"code_mode_native": True})(fn)
        except TypeError:
            decorated = target.tool_plain(name=name)(fn)
        registered[name] = decorated
    for name, fn in plain_tools.items():
        decorated = target.tool_plain(name=name)(fn)
        registered[name] = decorated
    return registered


def get_toolset() -> Any:
    """Return a `pydantic_ai.toolsets.FunctionToolset(id="sonic_synthesis")` with all 7 tools registered."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="sonic_synthesis")
    except ImportError:
        ft = _FallbackToolset(toolset_id="sonic_synthesis")
    register_tools_on_target(ft)
    return ft


def handle_audio_command(args: Sequence[str]) -> str:
    """Handle `/audio [standards|inspect|validate|synthesize|render]` slash command in Code Puppy."""
    if not args:
        return (
            "Sonic Synthesis Audio Commands:\n"
            "  /audio standards [format]          Show governing body & specification rules\n"
            "  /audio inspect <path>              Analyze acoustic metrics (Peak/RMS dBFS, LUFS, dominant Hz, silence)\n"
            "  /audio validate <path>             Validate binary headers against governing specification\n"
            "  /audio render <path> [out.png]     Render 3-panel dark-mode Audio Visual Feedback Sheet PNG"
        )
    sub = args[0].lower()
    if sub == "standards":
        fmt = args[1] if len(args) > 1 else None
        return json.dumps(audio_standards_info(fmt), indent=2)
    if sub == "inspect" and len(args) >= 2:
        return json.dumps(audio_analyze(args[1]), indent=2)
    if sub == "validate" and len(args) >= 2:
        return json.dumps(audio_validate(args[1]), indent=2)
    if sub == "render" and len(args) >= 2:
        out = args[2] if len(args) >= 3 else str(Path(args[1]).with_suffix(".feedback.png"))
        fb = render_audio_visual_feedback(args[1], save_preview_path=out)
        fb.pop("png_bytes", None)
        return json.dumps(fb, indent=2)
    return "Invalid `/audio` arguments. Run `/audio` for usage."


def register_legacy_callbacks() -> bool:
    """Register Sonic Synthesis with Code Puppy's `code_puppy.callbacks` system when available."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        single_registrars: list[dict[str, Any]] = []
        vision_set = {
            "audio_render_feedback": audio_render_feedback,
            "audio_synthesize": audio_synthesize,
            "audio_edit": audio_edit,
        }
        plain_set = {
            "audio_analyze": audio_analyze,
            "audio_validate": audio_validate,
            "audio_midi_create": audio_midi_create,
            "audio_standards_info": audio_standards_info,
        }
        for name, fn in {**vision_set, **plain_set}.items():
            is_vision = name in vision_set

            def _bind(t_name: str, t_fn: Callable[..., Any], native: bool) -> Callable[[Any], Any]:
                def _register_one(target: Any) -> Any:
                    if native:
                        return target.tool_plain(name=t_name, metadata={"code_mode_native": True})(t_fn)
                    return target.tool_plain(name=t_name)(t_fn)

                return _register_one

            single_registrars.append({"name": name, "register_func": _bind(name, fn, is_vision)})
        return single_registrars

    def _register_agent_tools(agent_name: str | None = None) -> list[str]:
        del agent_name
        return list(TOOL_NAMES)

    def _load_prompt() -> str:
        return AGENT_SYSTEM_PROMPT

    def _custom_help() -> list[tuple[str, str]]:
        return [
            ("audio", "狸 Standards-governed audio analysis & 3-panel visual feedback (standards|inspect|validate|render)"),
        ]

    def _emit_info(text: str) -> None:
        try:
            from code_puppy import messaging

            emit = getattr(messaging, "emit_info", None)
            if callable(emit):
                emit(text)
                return
        except Exception:
            pass
        print(text)

    def _custom_command(command: str, name: str) -> bool | None:
        if name != "audio":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        _emit_info(handle_audio_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


def install_into_code_puppy(target_dir: str | Path | None = None) -> dict[str, Any]:
    """Generate and install the `sonic_synthesis.py` UC tool (`bento.sonic_synthesis`) into Code Puppy."""
    pkg_dir = Path(__file__).resolve().parent
    repo_src = str(pkg_dir.parent)
    workspace_root = pkg_dir.parent.parent.parent
    venv_site = str(workspace_root / ".venv" / "Lib" / "site-packages")

    bento_tools_dir = (
        Path(target_dir)
        if target_dir is not None
        else (Path.home() / ".code_puppy" / "tools" / "bento")
    )
    bento_tools_dir.mkdir(parents=True, exist_ok=True)

    uc_source = f'''from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

TOOL_META = {{
    "name": "sonic_synthesis",
    "namespace": "bento",
    "description": (
        "Standards-governed audio, acoustic & MIDI synthesis, inspection, DSP editing, "
        "and 3-panel visual-feedback studio (actions: standards, inspect, validate, "
        "synthesize, edit, midi, render)."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
}}

_SONIC_SRC = {repo_src!r}
_SONIC_SITE = {venv_site!r}
if _SONIC_SRC not in sys.path and Path(_SONIC_SRC).exists():
    sys.path.insert(0, _SONIC_SRC)
if _SONIC_SITE not in sys.path and Path(_SONIC_SITE).exists():
    sys.path.append(_SONIC_SITE)


def sonic_synthesis(
    action: str = "standards",
    source_path: str = "",
    output_path: str = "",
    format_id: str = "",
    waveform: str = "sine",
    frequency_hz: float = 440.0,
    end_frequency_hz: float = 880.0,
    duration_sec: float = 1.0,
    sample_rate: int = 44100,
    channels: int = 1,
    bit_depth: int = 16,
    amplitude: float = 0.8,
    tempo_bpm: int = 120,
    notes_json: str = "",
    operations_json: str = "",
    width: int = 900,
    height: int = 480,
) -> dict[str, Any]:
    """Run any Sonic Synthesis audio, MIDI, or 3-panel visual-feedback operation."""
    from sonic_synthesis.code_puppy_plugin import (
        _build_tool_error,
        _coerce_list_of_dicts,
        _to_json_safe,
        audio_standards_info,
    )
    from sonic_synthesis.engine import analyze_audio, edit_audio, generate_midi, synthesize_audio
    from sonic_synthesis.standards import validate_audio_standard
    from sonic_synthesis.visual_feedback import render_audio_visual_feedback

    try:
        act = action.strip().lower()
        if act == "standards":
            return audio_standards_info(format_id or None)
        if act in ("inspect", "analyze"):
            return _to_json_safe(analyze_audio(source_path).to_dict())
        if act == "validate":
            return _to_json_safe(validate_audio_standard(source_path).model_dump(mode="json"))
        if act == "synthesize":
            return _to_json_safe(
                synthesize_audio(
                    output_path,
                    waveform=waveform,
                    frequency_hz=frequency_hz,
                    end_frequency_hz=end_frequency_hz,
                    duration_sec=duration_sec,
                    sample_rate=sample_rate,
                    channels=channels,
                    bit_depth=bit_depth,
                    amplitude=amplitude,
                ).to_dict()
            )
        if act == "edit":
            ops = _coerce_list_of_dicts(operations_json) if operations_json.strip() else []
            return _to_json_safe(edit_audio(source_path, output_path=output_path or None, operations=ops).to_dict())
        if act == "midi":
            notes = _coerce_list_of_dicts(notes_json) if notes_json.strip() else None
            return _to_json_safe(
                generate_midi(
                    output_path,
                    tempo_bpm=tempo_bpm,
                    notes=notes,
                    render_wav_path=source_path or None,
                    sample_rate=sample_rate,
                ).to_dict()
            )
        if act == "render":
            fb = render_audio_visual_feedback(
                source_path,
                width=width,
                height=height,
                save_preview_path=output_path or None,
            )
            fb.pop("png_bytes", None)
            return _to_json_safe(fb)
        return {{"ok": False, "error": f"Unknown sonic_synthesis action '{{action}}'."}}
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("sonic_synthesis", exc)
'''

    tool_file = bento_tools_dir / "sonic_synthesis.py"
    tool_file.write_text(uc_source, encoding="utf-8")
    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        (uc_bento_dir / "sonic_synthesis.py").write_text(uc_source, encoding="utf-8")
    return {
        "installed": True,
        "target_dir": str(bento_tools_dir.resolve()),
        "uc_tool_path": str(tool_file.resolve()),
        "tool_name": "bento.sonic_synthesis",
    }
