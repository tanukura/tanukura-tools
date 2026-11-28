"""Typer CLI for Sonic Synthesis (`sonic-synthesis` / `ssynth`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from sonic_synthesis.code_puppy_plugin import install_into_code_puppy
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

app = typer.Typer(
    name="sonic-synthesis",
    help="Sonic Synthesis — Standards-governed audio, acoustic & MIDI synthesis, DSP editing, and 3-panel visual-feedback studio.",
    no_args_is_help=True,
)
console = Console()


@app.command("standards")
def cmd_standards(
    format_id: Annotated[
        str | None,
        typer.Argument(help="Optional format ID or extension (WAV, FLAC, OGG, OPUS, AIFF, MIDI, WEBVTT)"),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit raw JSON")] = False,
) -> None:
    """List governing bodies and specifications for supported audio, MIDI, and timed-text standards."""
    if format_id:
        spec = get_audio_standard_spec(format_id)
        if spec is None:
            console.print(f"[red]Unknown audio standard:[/red] {format_id}")
            raise typer.Exit(code=1)
        console.print_json(data=spec.to_dict())
        return

    if as_json:
        console.print_json(data={k: v.to_dict() for k, v in AUDIO_STANDARDS_REGISTRY.items()})
        return

    table = Table(title="Sonic Synthesis · Canonical Audio, MIDI & Timed-Text Standards Registry")
    table.add_column("Format", style="cyan bold")
    table.add_column("Category", style="magenta")
    table.add_column("Creating / Maintaining Body", style="green")
    table.add_column("Authoritative Standard IDs", style="white")
    table.add_column("Extensions", style="yellow")
    for fmt_id, spec in AUDIO_STANDARDS_REGISTRY.items():
        table.add_row(
            fmt_id,
            spec.category,
            spec.maintaining_body,
            ", ".join(spec.standard_ids[:2]),
            ", ".join(spec.extensions),
        )
    console.print(table)


@app.command("inspect")
def cmd_inspect(
    path: Annotated[Path, typer.Argument(exists=True, readable=True, help="Path to audio, MIDI, or WebVTT file")],
) -> None:
    """Inspect an audio file and compute acoustic telemetry (Peak/True-Peak dBFS, RMS, LUFS, DC offset, dominant Hz, silence)."""
    rep = analyze_audio(path)
    console.print_json(data=rep.to_dict())


@app.command("validate")
def cmd_validate(
    path: Annotated[Path, typer.Argument(exists=True, readable=True, help="Path to audio, MIDI, or WebVTT file")],
) -> None:
    """Validate an audio, MIDI, or WebVTT file against its governing body's binary/structural specification."""
    rep = validate_audio_standard(path)
    console.print_json(data=rep.model_dump(mode="json"))
    if not rep.valid:
        raise typer.Exit(code=1)


@app.command("synthesize")
def cmd_synthesize(
    output: Annotated[Path, typer.Argument(help="Output .wav, .aiff, or .mid file path")],
    waveform: Annotated[
        str,
        typer.Option("--waveform", "-w", help="sine | square | sawtooth | triangle | white_noise | chirp | chord"),
    ] = "sine",
    frequency: Annotated[float, typer.Option("--frequency", "-f", help="Fundamental frequency in Hz")] = 440.0,
    end_frequency: Annotated[float, typer.Option("--end-frequency", help="End frequency in Hz for chirp")] = 880.0,
    duration: Annotated[float, typer.Option("--duration", "-d", help="Duration in seconds")] = 1.0,
    sample_rate: Annotated[int, typer.Option("--sample-rate", "-r", help="Sample rate in Hz")] = 44100,
    channels: Annotated[int, typer.Option("--channels", "-c", help="Channel count")] = 1,
    bit_depth: Annotated[int, typer.Option("--bit-depth", "-b", help="Bit depth (8, 16, 24, 32)")] = 16,
    amplitude: Annotated[float, typer.Option("--amplitude", "-a", help="Peak amplitude (0.0 .. 1.0)")] = 0.8,
) -> None:
    """Synthesize a standards-compliant audio waveform or MIDI file."""
    res = synthesize_audio(
        output,
        waveform=waveform,
        frequency_hz=frequency,
        end_frequency_hz=end_frequency,
        duration_sec=duration,
        sample_rate=sample_rate,
        channels=channels,
        bit_depth=bit_depth,
        amplitude=amplitude,
    )
    console.print_json(data=res.to_dict())


@app.command("edit")
def cmd_edit(
    source: Annotated[Path, typer.Argument(exists=True, readable=True, help="Source WAV/AIFF path")],
    output: Annotated[Path | None, typer.Option("-o", "--output", help="Destination WAV/AIFF path")] = None,
    operations: Annotated[
        str,
        typer.Option(
            "--operations",
            "--ops",
            help='JSON array of DSP operations, e.g. \'[{"op":"normalize","target_dbfs":-1.0}]\'',
        ),
    ] = "[]",
) -> None:
    """Apply deterministic DSP operations (trim, fade, normalize, gain, mix, reverse, silence_pad, remove_dc_offset, resample)."""
    ops_list = json.loads(operations)
    res = edit_audio(source, output_path=output, operations=ops_list)
    console.print_json(data=res.to_dict())


@app.command("midi")
def cmd_midi(
    output: Annotated[Path, typer.Argument(help="Output .mid path")],
    tempo: Annotated[int, typer.Option("--tempo", "-t", help="Tempo in BPM")] = 120,
    notes: Annotated[
        str | None,
        typer.Option(
            "--notes",
            help='Optional JSON array of notes: \'[{"pitch":60,"start_beat":0.0,"duration_beats":1.0,"velocity":100}]\'',
        ),
    ] = None,
    render_wav: Annotated[
        Path | None,
        typer.Option("--render-wav", "-w", help="Optional .wav path to synthesize the MIDI sequence into"),
    ] = None,
    sample_rate: Annotated[int, typer.Option("--sample-rate", "-r")] = 44100,
) -> None:
    """Generate a Standard MIDI File (.mid) and optionally render it directly to a RIFF WAVE (.wav) file."""
    parsed_notes = json.loads(notes) if notes else None
    res = generate_midi(
        output,
        tempo_bpm=tempo,
        notes=parsed_notes,
        render_wav_path=render_wav,
        sample_rate=sample_rate,
    )
    console.print_json(data=res.to_dict())


@app.command("render")
def cmd_render(
    source: Annotated[Path, typer.Argument(exists=True, readable=True, help="Input audio or MIDI file")],
    output: Annotated[Path, typer.Option("-o", "--output", help="Output 3-panel visual feedback PNG path")],
    width: Annotated[int, typer.Option("--width", "-w")] = 900,
    height: Annotated[int, typer.Option("--height", "-h")] = 480,
) -> None:
    """Render a 3-panel dark-mode Audio Visual Feedback Sheet PNG (Waveform, Spectrogram, ITU-R BS.1770 Loudness)."""
    fb = render_audio_visual_feedback(
        source,
        width=width,
        height=height,
        save_preview_path=output,
    )
    fb.pop("png_bytes", None)
    console.print_json(data=fb)


@app.command("install-puppy")
def cmd_install_puppy(
    target_dir: Annotated[
        Path | None,
        typer.Option("--target-dir", help="Custom Code Puppy UC tools directory (defaults to ~/.code_puppy/tools/bento)"),
    ] = None,
) -> None:
    """Install the Sonic Synthesis UC tool (`bento.sonic_synthesis`) into Code Puppy."""
    res = install_into_code_puppy(target_dir)
    console.print_json(data=res)
