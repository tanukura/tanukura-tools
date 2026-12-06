"""Comprehensive unit tests for `tanukura-hub` (CLI, Completer, Loadout Config, and TUI)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

from tanukura_hub.catalog import (
    CARTRIDGES,
    SUBCOMMANDS,
    apply_loadout_preset,
    get_suite_token_summary,
    load_config,
    resolve_cartridge_id,
    set_cartridge_enabled,
    toggle_cartridge,
)
from tanukura_hub.code_puppy_plugin import install_into_code_puppy
from tanukura_hub.commands import handle_tanukura_command
from tanukura_hub.completer import TanukuraCompleter
from tanukura_hub.tui import build_tanukura_menu, render_cartridge_preview, run_control_center_flow


def _doc(text: str) -> SimpleNamespace:
    return SimpleNamespace(text_before_cursor=text, cursor_position=len(text))


def test_cartridge_resolution_and_token_budget(tmp_path: Path) -> None:
    puppy_home = tmp_path / ".code_puppy"
    assert resolve_cartridge_id("image") == "chroma-canon"
    assert resolve_cartridge_id("svg") == "chroma-canon"
    assert resolve_cartridge_id("ccanon") == "chroma-canon"
    assert resolve_cartridge_id("layout") == "layout-lens"
    assert resolve_cartridge_id("llens") == "layout-lens"
    assert resolve_cartridge_id("vm_vanguard") == "vm-vanguard"
    assert resolve_cartridge_id("nonexistent") is None

    cfg = load_config(puppy_home)
    summary_default = get_suite_token_summary(cfg, puppy_home)
    assert summary_default["active_cartridges"] == 2
    assert summary_default["total_cartridges"] == 9
    assert summary_default["total_tools"] == 62
    assert summary_default["active_tools"] == 16
    assert summary_default["saved_tokens"] > 0

    # Toggle layout-lens off -> only chroma-canon remains active (10 tools)
    new_state = toggle_cartridge("layout-lens", puppy_home=puppy_home, reload_agent=False)
    assert new_state is False
    summary_after = get_suite_token_summary(puppy_home=puppy_home)
    assert summary_after["active_cartridges"] == 1
    assert summary_after["active_tools"] == 10

    # Apply minimal preset -> Cipher Crest (7) + VM Vanguard (7) = 2 cartridges, 14 tools
    apply_loadout_preset("minimal", puppy_home=puppy_home, reload_agent=False)
    summary_min = get_suite_token_summary(puppy_home=puppy_home)
    assert summary_min["active_cartridges"] == 2
    assert summary_min["active_tools"] == 14

    # Apply full preset -> all 9 cartridges (62 tools)
    apply_loadout_preset("full", puppy_home=puppy_home, reload_agent=False)
    summary_full = get_suite_token_summary(puppy_home=puppy_home)
    assert summary_full["active_cartridges"] == 9
    assert summary_full["active_tools"] == 62


def test_completer_stages_across_tanukura_t_and_kanji_aliases(tmp_path: Path) -> None:
    sample_svg = tmp_path / "seal.svg"
    sample_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>', encoding="utf-8")

    comp = TanukuraCompleter()

    # No trailing space -> SlashCompleter owns bare `/t`, so TanukuraCompleter yields nothing
    assert list(comp.get_completions(_doc("/t"), None)) == []

    # Stage 1 works identically for `/tanukura `, `/t `, and `/狸 `
    for trigger in ("/tanukura ", "/t ", "/狸 "):
        stage1 = [c.text for c in comp.get_completions(_doc(trigger), None)]
        assert "tui" in stage1
        assert "image" in stage1
        assert "svg" in stage1
        assert "layout" in stage1
        assert "bento" in stage1

    # Stage 1 prefix filtering
    filtered = [c.text for c in comp.get_completions(_doc("/狸 lay"), None)]
    assert filtered == ["layout"]

    # Stage 2 subcommand actions
    img_actions = [c.text for c in comp.get_completions(_doc("/t image "), None)]
    assert img_actions == ["inspect", "validate", "convert", "diff", "standards"]

    lay_actions = [c.text for c in comp.get_completions(_doc("/tanukura layout c"), None)]
    assert lay_actions == ["contrast"]

    enable_opts = [c.text for c in comp.get_completions(_doc("/t enable "), None)]
    assert "all" in enable_opts
    assert "chroma-canon" in enable_opts
    assert "vm-vanguard" in enable_opts

    # Stage 3 local file completion
    prefix = str(tmp_path / "se")
    path_hits = [c.text for c in comp.get_completions(_doc(f"/t svg view {prefix}"), None)]
    assert any(hit.endswith("seal.svg") for hit in path_hits)


def test_unified_command_routing_and_rewritten_help(tmp_path: Path) -> None:
    puppy_home = tmp_path / ".code_puppy"

    help_txt = handle_tanukura_command(["help"], puppy_home=puppy_home)
    assert "/tanukura" in help_txt and "/t" in help_txt and "/狸" in help_txt

    # Studio help rewrites `/image` -> `/t image` and `/layout` -> `/t layout`
    img_help = handle_tanukura_command(["image"], puppy_home=puppy_home)
    assert "/t image inspect" in img_help
    assert "//image" not in img_help

    lay_contrast = json.loads(
        handle_tanukura_command(["layout", "contrast", "#FFFFFF", "#18181B"], puppy_home=puppy_home)
    )
    assert lay_contrast["contrast_ratio"] >= 15.0

    img_std = json.loads(handle_tanukura_command(["image", "standards", "PNG"], puppy_home=puppy_home))
    assert "PNG" in json.dumps(img_std)

    # Enable/disable commands
    en_msg = handle_tanukura_command(["enable", "audio"], puppy_home=puppy_home)
    assert "sonic-synthesis" in en_msg
    dis_msg = handle_tanukura_command(["disable", "audio"], puppy_home=puppy_home)
    assert "sonic-synthesis" in dis_msg

    #Every subcommand in SUBCOMMANDS responds cleanly with empty args (usage text)
    for sub_name in SUBCOMMANDS:
        out = handle_tanukura_command([sub_name], puppy_home=puppy_home)
        assert f"/t {sub_name}" in out


def test_install_cleans_legacy_bridges_and_syncs_uc_flags(tmp_path: Path) -> None:
    puppy_home = tmp_path / ".code_puppy"
    legacy_cc = puppy_home / "plugins" / "chroma_canon"
    legacy_ll = puppy_home / "plugins" / "layout_lens"
    legacy_cc.mkdir(parents=True)
    legacy_ll.mkdir(parents=True)
    (legacy_cc / "register_callbacks.py").write_text("# old", encoding="utf-8")
    (legacy_ll / "register_callbacks.py").write_text("# old", encoding="utf-8")

    # Pin the legacy (0.0.x) ABI so the test does not depend on host `pup` / Pax detection.
    res = install_into_code_puppy(
        puppy_home=puppy_home, sync_uc=True, clean_legacy_bridges=True, target_version="0.0.x"
    )
    assert res["installed"] is True
    assert not legacy_cc.exists()
    assert not legacy_ll.exists()
    assert (puppy_home / "plugins" / "tanukura" / "register_callbacks.py").exists()

    # Default config has chroma-canon=True and sonic-synthesis=False -> reflected in UC files!
    cc_uc = (puppy_home / "plugins" / "universal_constructor" / "bento" / "chroma_canon.py").read_text(encoding="utf-8")
    ss_uc = (puppy_home / "plugins" / "universal_constructor" / "bento" / "sonic_synthesis.py").read_text(encoding="utf-8")
    assert '"enabled": True' in cc_uc
    assert '"enabled": False' in ss_uc

    # Enabling sonic-synthesis updates its UC file to True
    set_cartridge_enabled("sonic-synthesis", True, puppy_home=puppy_home, reload_agent=False)
    ss_uc_after = (puppy_home / "plugins" / "universal_constructor" / "bento" / "sonic_synthesis.py").read_text(encoding="utf-8")
    assert '"enabled": True' in ss_uc_after


def test_legacy_custom_help_has_no_leading_slashes(monkeypatch: object) -> None:
    """Verify none of the 9 packages' standalone `_custom_help` tuples start with `/` or contain `<`."""
    import sys
    from types import ModuleType

    from tanukura_hub.catalog import load_cartridge_plugin_module

    captured_help: list[tuple[str, str]] = []
    fake_cp = ModuleType("code_puppy")
    fake_cb = ModuleType("code_puppy.callbacks")

    def _reg_cb(hook: str, fn: object) -> None:
        if hook == "custom_command_help" and callable(fn):
            captured_help.extend(fn())

    fake_cb.register_callback = _reg_cb  # type: ignore[attr-defined]
    fake_cp.callbacks = fake_cb  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "code_puppy", fake_cp)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "code_puppy.callbacks", fake_cb)  # type: ignore[attr-defined]

    for spec in CARTRIDGES:
        mod = load_cartridge_plugin_module(spec)
        assert mod.register_legacy_callbacks() is True

    assert len(captured_help) == 10  # chroma-canon registers both /svg and /image
    for cmd_name, desc in captured_help:
        assert not cmd_name.startswith("/"), f"Leading slash in {cmd_name!r}"
        assert "<" not in cmd_name, f"Usage token in {cmd_name!r}"
        assert "狸" in desc


def test_tui_preview_and_flow_if_termflow_installed(tmp_path: Path) -> None:
    try:
        import termflow  # noqa: F401
    except ImportError:
        return

    puppy_home = tmp_path / ".code_puppy"
    cfg = load_config(puppy_home)
    preview = render_cartridge_preview(CARTRIDGES[0], cfg, puppy_home)
    assert "Chroma Canon" in preview
    assert "Context Loadout Meter" in preview

    keys = iter(["e", "escape"])
    buf = io.StringIO()

    def _factory(c: dict, b: list, **kw: object) -> object:
        return build_tanukura_menu(
            c,
            b,
            size=lambda: (110, 28),
            output=buf,
            key_source=lambda: next(keys),
            **kw,
        )

    res = run_control_center_flow(puppy_home=puppy_home, menu_factory=_factory, open_browser=False)
    assert res.loadout_changed is True
    updated_cfg = load_config(puppy_home)
    # First row (chroma-canon) was toggled from True -> False by pressing 'e'
    assert updated_cfg["enabled_cartridges"]["chroma-canon"] is False


def test_bento_header_box_exact_cell_alignment_and_health_colors(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Enforce exact visual cell alignment on all Bento header boxes & green/yellow/red/grey health dots."""
    # Pin the legacy (0.0.x) ABI: health dots must track Universal Constructor sync state regardless of host `pup`.
    monkeypatch.setenv("TANUKURA_CODE_PUPPY_TARGET", "0.0.x")  # type: ignore[attr-defined]
    from tanukura_hub import catalog
    from tanukura_hub.bento_ui import (
        ICON_BLUE,
        ICON_CYAN,
        ICON_ORANGE,
        STATUS_GREEN,
        STATUS_GREY,
        STATUS_RED,
        STATUS_YELLOW,
        TANUKURA_CREAM,
        TANUKURA_RED,
        compute_responsive_list_width,
        fg_hex,
        format_branded_heading,
        format_cartridge_row_label,
        format_footer_instructions,
        format_icon_row_label,
        render_bento_header_box,
        strip_ansi,
        visual_cell_width,
    )

    # 1. Every cartridge's Bento box must have identical visual width across top/mid/bot lines,
    #    and no ugly trailing padding inside `(alias)`
    for spec in CARTRIDGES:
        box = render_bento_header_box("TANUKURA · BENTO CARTRIDGE", spec.name, spec.cli_alias)
        assert len(box) == 3
        w_top, w_mid, w_bot = (visual_cell_width(line) for line in box)
        assert w_top == w_mid == w_bot, f"Misaligned Bento box for {spec.id}: {(w_top, w_mid, w_bot)}"
        plain_mid = strip_ansi(box[1])
        assert f"({spec.cli_alias})" in plain_mid
        assert plain_mid.startswith("│") and plain_mid.endswith("│")

    # Even super-long future cartridge names/badges auto-expand without breaking alignment
    long_box = render_bento_header_box(
        "TANUKURA · BENTO CARTRIDGE",
        "Quantum Holographic Synthesizer Studio",
        "qholosynth",
    )
    assert len({visual_cell_width(line) for line in long_box}) == 1

    # 2. Verify green / yellow / red / grey status dot colors & 狸 red + cream heading
    assert fg_hex(STATUS_GREEN) in format_cartridge_row_label("Chroma Canon", "ok")
    assert fg_hex(STATUS_YELLOW) in format_cartridge_row_label("Chroma Canon", "warning")
    assert fg_hex(STATUS_RED) in format_cartridge_row_label("Chroma Canon", "error")
    assert fg_hex(STATUS_GREY) in format_cartridge_row_label("Chroma Canon", "off")

    heading = format_branded_heading("Tanukura · Bento Control Center")
    assert fg_hex(TANUKURA_RED) in heading and fg_hex(TANUKURA_CREAM) in heading

    assert fg_hex(ICON_BLUE) in format_icon_row_label("↻", ICON_BLUE, "Sync")
    assert fg_hex(ICON_BLUE) in format_icon_row_label("▸", ICON_BLUE, "Web")
    assert fg_hex(ICON_ORANGE) in format_icon_row_label("◆", ICON_ORANGE, "Preset")
    assert fg_hex(ICON_CYAN) in format_icon_row_label("≡", ICON_CYAN, "Services")

    # 3. Verify live cartridge health transitions: warning (unsynced UC) -> ok (synced UC) -> off
    puppy_home = tmp_path / ".code_puppy"
    cfg = load_config(puppy_home)
    # Before UC files are installed in tmp_path, enabled chroma-canon reports 'warning' (yellow)
    st_warn = catalog.get_cartridge_stats(CARTRIDGES[0], cfg, puppy_home)
    assert st_warn["health"] == "warning"
    assert st_warn["issues"]

    catalog.sync_all_cartridges_to_uc(puppy_home)
    st_ok = catalog.get_cartridge_stats(CARTRIDGES[0], cfg, puppy_home)
    assert st_ok["health"] == "ok"
    assert not st_ok["issues"]

    # Disabled cartridge reports 'off' (grey)
    st_off = catalog.get_cartridge_stats(CARTRIDGES[4], cfg, puppy_home)
    assert st_off["health"] == "off"

    # Wider responsive left pane on wide terminals
    assert compute_responsive_list_width(150) >= 64
    footer = format_footer_instructions("Folio Forge · Studio", (("Esc/b", "back"), ("q/x", "exit TUI")))
    assert "[Folio Forge · Studio" in strip_ansi(footer)


def test_fixed_column_footer_x_positions_and_novel_nomenclature_marquee() -> None:
    """Verify exact Novel Nomenclature marquee timeline AND zero X-position drift across all sections."""
    from tanukura_hub.bento_ui import (
        SLOT_DISABLED,
        TANUKURA_CREAM,
        fg_hex,
        format_fixed_footer_bar,
        format_marquee_container_text,
        strip_ansi,
        visual_cell_width,
    )

    # 1. Immediate continuous wraparound marquee when overflowing `[]` (static when fitting!)
    assert format_marquee_container_text("Cartridge · Mesh Marshal", 4.2) == "Cartridge · Mesh Marshal"
    section = "Cartridge · Novel Nomenclature"
    assert format_marquee_container_text(section, 0.0, step_sec=0.18) == "Cartridge · Novel Nomenc"
    assert format_marquee_container_text(section, 0.19, step_sec=0.18) == "Cartridge · ovel Nomencl"
    assert format_marquee_container_text(section, 0.37, step_sec=0.18) == "Cartridge · vel Nomencla"
    assert format_marquee_container_text(section, 0.55, step_sec=0.18) == "Cartridge · el Nomenclat"
    assert format_marquee_container_text(section, 0.73, step_sec=0.18) == "Cartridge · l Nomenclatu"
    assert format_marquee_container_text(section, 0.91, step_sec=0.18) == "Cartridge ·  Nomenclatur"
    assert format_marquee_container_text(section, 1.09, step_sec=0.18) == "Cartridge · Nomenclature"
    assert format_marquee_container_text(section, 1.81, step_sec=0.18) == "Cartridge · nclature   N"
    # Full 21-char cycle ("Novel Nomenclature   ") wraps cleanly back to frame 0
    assert format_marquee_container_text(section, 21 * 0.18 + 0.01, step_sec=0.18) == "Cartridge · Novel Nomenc"

    # 2. Verify EVERY slot starts at the EXACT same visual X column across ALL sections & pages!
    bars = [
        format_fixed_footer_bar("Cartridge · Mesh Marshal", {"tab", "move", "select", "toggle", "standards", "settings", "web", "exit"}),
        format_fixed_footer_bar("Cartridge · Novel Nomenclature", {"tab", "move", "select", "toggle", "standards", "settings", "web", "exit"}, elapsed_sec=1.09),
        format_fixed_footer_bar("Functions · Web Hub", {"tab", "move", "select", "settings", "web", "exit"}),
        format_fixed_footer_bar("Studio · Folio Forge", {"move", "select", "toggle", "standards", "back", "exit"}),
        format_fixed_footer_bar("Input · Sonic Synthesis", {"select", "back", "exit"}),
        format_fixed_footer_bar("Standards · Chroma Canon", {"move", "json", "back", "exit"}),
    ]
    plain_bars = [strip_ansi(b) for b in bars]

    # Total visual width of every bar is 100% identical
    widths = {visual_cell_width(b) for b in bars}
    assert len(widths) == 1

    # Every option token starts at the exact same column offset across all 6 bars!
    for token in ("Tab section", "↑/↓ move", "Enter open", "Space toggle", "s specs", "j json", "i settings", "w web", "Esc back", "Ctrl+Q exit"):
        col_positions = {visual_cell_width(pb[: pb.index(token)]) for pb in plain_bars}
        assert len(col_positions) == 1, f"Slot {token!r} jumped across columns: {col_positions}"

    # Verify disabled slots render in SLOT_DISABLED dark grey while active slots use bright keycaps
    web_bar = bars[2]
    assert f"{fg_hex(SLOT_DISABLED)}Space toggle" in web_bar
    assert f"{fg_hex(SLOT_DISABLED)}Esc back" in web_bar
    assert f"{fg_hex(TANUKURA_CREAM)}" in web_bar


def test_wa04_no_competing_code_puppy_plugin_entry_points() -> None:
    """WA-04: Neither tanukura-hub nor any of the 9 cartridges declare `code_puppy.plugins` entry points."""
    import tomllib

    tools_root = Path(__file__).resolve().parents[2]
    package_dirs = ["tanukura-hub", *(spec.id for spec in CARTRIDGES)]
    assert len(package_dirs) == 10  # hub + 9 cartridges

    for pkg in package_dirs:
        pyproject_path = tools_root / pkg / "pyproject.toml"
        assert pyproject_path.is_file(), f"Missing {pyproject_path}"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        entry_points = data.get("project", {}).get("entry-points", {})
        assert "code_puppy.plugins" not in entry_points, (
            f"{pyproject_path} must not declare competing code_puppy.plugins entry points"
        )


def test_wa07_tanukura_tools_dependency_pins() -> None:
    """WA-07: All 9 tanukura-tools packages pin `pydantic>=2.10` and 8 cartridges pin `pydantic-ai-slim>=2.69.0`."""
    import re
    import tomllib

    tools_root = Path(__file__).resolve().parents[2]
    package_dirs = ["tanukura-hub", *(spec.id for spec in CARTRIDGES)]

    def _parse_min_version(dep: str) -> tuple[int, ...]:
        match = re.search(r">=\s*(\d+(?:\.\d+)*)", dep)
        assert match is not None, f"Expected >= pin in {dep!r}"
        return tuple(int(part) for part in match.group(1).split("."))

    for pkg in package_dirs:
        pyproject_path = tools_root / pkg / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        deps = data.get("project", {}).get("dependencies", [])
        pydantic_deps = [d for d in deps if re.match(r"^pydantic(?:\b|\[|[><=!~])", d)]
        assert len(pydantic_deps) == 1, f"Expected single pydantic pin in {pyproject_path}, got {pydantic_deps}"
        assert _parse_min_version(pydantic_deps[0]) >= (2, 10), (
            f"{pyproject_path} must pin pydantic>=2.10, got {pydantic_deps[0]!r}"
        )

        if pkg != "tanukura-hub":
            agent_deps = data.get("project", {}).get("optional-dependencies", {}).get("agent", [])
            slim_deps = [d for d in agent_deps if d.startswith("pydantic-ai-slim")]
            assert len(slim_deps) == 1, f"Expected pydantic-ai-slim pin in {pyproject_path}, got {slim_deps}"
            assert _parse_min_version(slim_deps[0]) >= (2, 69, 0), (
                f"{pyproject_path} must pin pydantic-ai-slim>=2.69.0, got {slim_deps[0]!r}"
            )


def test_wa06_cartridge_custom_command_emits_info_and_returns_true(
    monkeypatch: object,
    capsys: object,
) -> None:
    """WA-06 Bug 5: Every cartridge `_custom_command` emits via `emit_info` (with `print` fallback) and returns True."""
    import sys
    from types import ModuleType

    from tanukura_hub.catalog import load_cartridge_plugin_module

    command_map: dict[str, tuple[str, str]] = {
        "axiom-arbiter": ("axiom", "handle_axiom_command"),
        "chroma-canon": ("svg", "handle_svg_command"),
        "cipher-crest": ("cipher", "handle_cipher_command"),
        "folio-forge": ("folio", "handle_folio_command"),
        "layout-lens": ("layout", "handle_layout_command"),
        "mesh-marshal": ("mesh", "handle_mesh_command"),
        "schema-smith": ("schema", "handle_schema_command"),
        "sonic-synthesis": ("audio", "handle_audio_command"),
        "vm-vanguard": ("vm", "handle_vm_command"),
    }

    for spec in CARTRIDGES:
        cmd_name, handler_name = command_map[spec.id]
        mod = load_cartridge_plugin_module(spec)

        # 1. `handle_*_command` continues returning `str` for unit tests and Pax Command(handler=...)
        handler_fn = getattr(mod, handler_name)
        direct_out = handler_fn([])
        assert isinstance(direct_out, str) and len(direct_out) > 0

        # 2. Register callbacks with fake `code_puppy.messaging.emit_info`
        captured_callbacks: dict[str, object] = {}
        emitted: list[str] = []

        fake_cp = ModuleType("code_puppy")
        fake_cb = ModuleType("code_puppy.callbacks")
        fake_msg = ModuleType("code_puppy.messaging")

        def _reg_cb(hook: str, fn: object, *, store: dict[str, object] = captured_callbacks) -> None:
            store[hook] = fn

        def _emit_info(text: str, *, sink: list[str] = emitted) -> None:
            sink.append(text)

        fake_cb.register_callback = _reg_cb  # type: ignore[attr-defined]
        fake_msg.emit_info = _emit_info  # type: ignore[attr-defined]
        fake_cp.callbacks = fake_cb  # type: ignore[attr-defined]
        fake_cp.messaging = fake_msg  # type: ignore[attr-defined]

        monkeypatch.setitem(sys.modules, "code_puppy", fake_cp)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "code_puppy.callbacks", fake_cb)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "code_puppy.messaging", fake_msg)  # type: ignore[attr-defined]

        assert mod.register_legacy_callbacks() is True
        custom_cmd = captured_callbacks["custom_command"]
        assert callable(custom_cmd)

        # Matching command emits via emit_info and strictly returns True (never str!)
        test_cmds = [cmd_name, "image"] if spec.id == "chroma-canon" else [cmd_name]
        for trigger in test_cmds:
            emitted.clear()
            res = custom_cmd(f"/{trigger}", trigger)
            assert res is True, f"{spec.id} /{trigger} returned {res!r} instead of True"
            assert len(emitted) == 1 and isinstance(emitted[0], str) and len(emitted[0]) > 0

        # Unrelated command returns None
        assert custom_cmd("/unrelated", "unrelated") is None

        # 3. Fallback to print() when emit_info is unavailable
        delattr(fake_msg, "emit_info")
        capsys.readouterr()  # type: ignore[attr-defined]
        res_fallback = custom_cmd(f"/{cmd_name}", cmd_name)
        assert res_fallback is True
        stdout = capsys.readouterr().out  # type: ignore[attr-defined]
        assert len(stdout.strip()) > 0


def test_wa06_cartridge_custom_command_unclosed_quote_and_pre_name_guard(
    monkeypatch: object,
) -> None:
    """WA-06: Unclosed quotes must not crash matching or unrelated commands across all 9 cartridges."""
    import sys
    from types import ModuleType

    from tanukura_hub.catalog import load_cartridge_plugin_module

    command_map: dict[str, tuple[str, ...]] = {
        "axiom-arbiter": ("axiom",),
        "chroma-canon": ("svg", "image"),
        "cipher-crest": ("cipher",),
        "folio-forge": ("folio",),
        "layout-lens": ("layout",),
        "mesh-marshal": ("mesh",),
        "schema-smith": ("schema",),
        "sonic-synthesis": ("audio",),
        "vm-vanguard": ("vm",),
    }

    for spec in CARTRIDGES:
        mod = load_cartridge_plugin_module(spec)
        captured_callbacks: dict[str, object] = {}
        emitted: list[str] = []

        fake_cp = ModuleType("code_puppy")
        fake_cb = ModuleType("code_puppy.callbacks")
        fake_msg = ModuleType("code_puppy.messaging")

        def _reg_cb(hook: str, fn: object, *, store: dict[str, object] = captured_callbacks) -> None:
            store[hook] = fn

        def _emit_info(text: str, *, sink: list[str] = emitted) -> None:
            sink.append(text)

        fake_cb.register_callback = _reg_cb  # type: ignore[attr-defined]
        fake_msg.emit_info = _emit_info  # type: ignore[attr-defined]
        fake_cp.callbacks = fake_cb  # type: ignore[attr-defined]
        fake_cp.messaging = fake_msg  # type: ignore[attr-defined]

        monkeypatch.setitem(sys.modules, "code_puppy", fake_cp)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "code_puppy.callbacks", fake_cb)  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "code_puppy.messaging", fake_msg)  # type: ignore[attr-defined]

        assert mod.register_legacy_callbacks() is True
        custom_cmd = captured_callbacks["custom_command"]
        assert callable(custom_cmd)

        # Unrelated command with unclosed quotes must return None without touching shlex.split
        emitted.clear()
        assert custom_cmd('/unrelated "unclosed', "unrelated") is None
        assert emitted == []

        # Matching command with unclosed quotes emits clear notice and returns True
        for trigger in command_map[spec.id]:
            emitted.clear()
            res = custom_cmd(f'/{trigger} "unclosed', trigger)
            assert res is True, f"{spec.id} /{trigger} with unclosed quote returned {res!r}"
            assert len(emitted) == 1
            assert "Invalid command quoting" in emitted[0]


def test_workflow_contract_bridge_and_cli(capsys: object) -> None:
    """Verify `tanukura-hub` re-exports the canonical workflow API and serves `workflows`/`next` CLI."""
    from tanukura_hub import (
        WORKFLOW_SCHEMA_VERSION,
        export_workflow_manifest,
        get_workflow,
        list_workflows,
        recommend_next_step,
    )
    from tanukura_hub.cli import main as hub_cli_main
    from tanukura_hub.workflows import WORKFLOW_BY_ID

    manifest = export_workflow_manifest()
    assert manifest["schema"] == WORKFLOW_SCHEMA_VERSION
    assert "model-provision" in WORKFLOW_BY_ID
    assert get_workflow("model-dedup-adopt") is not None
    assert len(list_workflows()) >= 6

    rec = recommend_next_step("model-provision:rom_genie.audit:missing")
    assert rec["next_step_id"] == "model_mapper.lookup_and_hardlink"

    assert hub_cli_main(["workflows", "--json"]) == 0
    out_wf = capsys.readouterr().out  # type: ignore[attr-defined]
    assert json.loads(out_wf)["schema"] == WORKFLOW_SCHEMA_VERSION

    assert hub_cli_main(["next", "model-provision:cipher_crest.sha256_verify:hash_mismatch", "--json"]) == 0
    out_next = capsys.readouterr().out  # type: ignore[attr-defined]
    assert json.loads(out_next)["next_step_id"] == "quarantine_delete_part"


def test_repo_map_bridge_and_cli(tmp_path: Path, monkeypatch: object, capsys: object) -> None:
    """Verify `tanukura-hub` bridges native Rust `tanukura-map` via API and CLI."""
    from tanukura_hub import REPO_MAP_SCHEMA_VERSION, find_tanukura_map_binary, map_query
    from tanukura_hub.cli import main as hub_cli_main

    monkeypatch.setenv("TANUKURA_BENTO_HOME", str(tmp_path / "bento_home"))  # type: ignore[attr-defined]
    assert find_tanukura_map_binary() is not None

    q = map_query("tanukura-bento-suite", "recommend_next_step", limit=3)
    assert q["schema"] == REPO_MAP_SCHEMA_VERSION
    assert q["matches"][0]["qualname"] == "recommend_next_step"

    assert hub_cli_main(["map", "tanukura-bento-suite", "query", "recommend_next_step", "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)  # type: ignore[attr-defined]
    assert parsed["engine"] == "tanukura-map-rust"
    assert parsed["matches"][0]["qualname"] == "recommend_next_step"






