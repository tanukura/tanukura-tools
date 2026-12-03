"""Real Windows NTFS tests for hard links, directory junctions, read-only, and inspection."""

from __future__ import annotations

from pathlib import Path

from model_mapper.core.ntfs import (
    create_hardlink,
    create_junction,
    inspect_path,
    is_junction,
    is_readonly,
    is_same_drive,
    remove_link_safely,
    set_readonly,
)


def test_hardlink_creation_inspection_and_readonly_safe_unlink(tmp_path: Path) -> None:
    vault_file = tmp_path / "vault" / "flux.safetensors"
    vault_file.parent.mkdir(parents=True)
    vault_file.write_bytes(b"flux-weights-data-123456")

    app_link = tmp_path / "app" / "unet" / "flux.safetensors"
    set_readonly(vault_file, True)
    assert is_readonly(vault_file)

    create_hardlink(vault_file, app_link)
    assert app_link.exists()
    assert is_same_drive(vault_file, app_link)

    insp = inspect_path(app_link, expected_source=vault_file)
    assert insp.exists
    assert insp.kind == "hardlink"
    assert insp.matches_source
    assert insp.nlink == 2

    # Unlinking the hardlink must succeed even when master is Read-Only,
    # and MUST keep the master intact and still Read-Only!
    remove_link_safely(app_link, preserve_source_readonly=vault_file)
    assert not app_link.exists()
    assert vault_file.exists()
    assert vault_file.read_bytes() == b"flux-weights-data-123456"
    assert is_readonly(vault_file)

    # Cleanup read-only so pytest tmp_path teardown succeeds cleanly
    set_readonly(vault_file, False)


def test_directory_junction_creation_and_safe_removal(tmp_path: Path) -> None:
    vault_loras = tmp_path / "vault" / "loras"
    vault_loras.mkdir(parents=True)
    lora_file = vault_loras / "detail.safetensors"
    lora_file.write_bytes(b"lora-bytes")

    app_loras = tmp_path / "forge" / "models" / "Lora"
    create_junction(vault_loras, app_loras)

    assert app_loras.exists()
    assert is_junction(app_loras)
    assert (app_loras / "detail.safetensors").read_bytes() == b"lora-bytes"

    insp = inspect_path(app_loras, expected_source=vault_loras)
    assert insp.exists
    assert insp.kind == "junction"
    assert insp.matches_source

    # Removing the junction must NOT delete files in vault_loras
    remove_link_safely(app_loras)
    assert not app_loras.exists()
    assert lora_file.exists()
    assert lora_file.read_bytes() == b"lora-bytes"
