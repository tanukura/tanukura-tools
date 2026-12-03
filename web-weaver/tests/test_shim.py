"""Backwards-compatibility shim & vault adapter tests for `savage_web` -> `web_weaver`."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import savage_web
import web_weaver
from key_keep.store import KeyringVault
from web_weaver.registry.store import RegistryStore
from web_weaver.vault import default_web_vault
from web_weaver.workflows import canvas as canvas_mod

_WEB_WEAVER_ROOT = Path(__file__).resolve().parent.parent
_WEB_WEAVER_SRC = str(_WEB_WEAVER_ROOT / "src")
_KEY_KEEP_SRC = str(_WEB_WEAVER_ROOT.parent / "key-keep" / "src")


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    src_paths = f"{_WEB_WEAVER_SRC}{os.pathsep}{_KEY_KEEP_SRC}"
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_paths}{os.pathsep}{existing}" if existing else src_paths
    return env


def test_savage_web_shim_aliases_web_weaver() -> None:
    assert savage_web.ui.server is web_weaver.ui.server
    assert savage_web.ui.server.SavageWebApp is web_weaver.ui.server.WebWeaverApp
    assert savage_web.ui.server.SavageWebHTTPHandler is web_weaver.ui.server.WebWeaverHTTPHandler
    assert savage_web.cli.main is web_weaver.cli.main
    assert savage_web.config.PlatformPaths is web_weaver.config.PlatformPaths


def test_savage_web_lazy_submodule_resolution_in_fresh_process(tmp_path: Path) -> None:
    code = (
        "import savage_web; "
        "v = savage_web.vault; "
        "import web_weaver.vault; "
        "assert v is web_weaver.vault; "
        "print('WW_LAZY_SUBMOD_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=_subprocess_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "WW_LAZY_SUBMOD_OK" in proc.stdout


@pytest.mark.parametrize(
    "module_name",
    ["web_weaver", "web_weaver.cli", "savage_web", "savage_web.cli"],
)
def test_web_weaver_and_savage_web_cli_module_entrypoints(tmp_path: Path, module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", module_name, "--help"],
        cwd=tmp_path,
        env=_subprocess_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "usage: web-weaver" in proc.stdout


def test_default_web_vault_aead_fallback_lookup_and_list_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEY_KEEP_MASTER_KEY", "web-weaver-fallback-master")
    os_dir = tmp_path / "os"
    shared_dir = tmp_path / "sh"

    legacy_web = KeyringVault(
        service="savage-web",
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        allow_env=False,
    )
    assert legacy_web.set("LEGACY_WEB_TOKEN", "web-secret-1", share_globally=False).ok

    legacy_keys = KeyringVault(
        service="savage-keys",
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        allow_env=False,
    )
    assert legacy_keys.set("LEGACY_KEYS_TOKEN", "keys-secret-2", share_globally=False).ok

    wv = default_web_vault(
        os_secrets_dir=os_dir,
        shared_vault_dir=shared_dir,
        use_os_native=False,
        allow_env=False,
    )
    assert wv.get("LEGACY_WEB_TOKEN") == "web-secret-1"
    assert wv.lookup("LEGACY_WEB_TOKEN").source == "os-encrypted-vault:savage-web"
    assert wv.get("LEGACY_KEYS_TOKEN") == "keys-secret-2"
    assert wv.lookup("LEGACY_KEYS_TOKEN").source == "os-encrypted-vault:savage-keys"
    assert wv.list_keys() == ["LEGACY_KEYS_TOKEN", "LEGACY_WEB_TOKEN"]


def test_default_web_vault_and_legacy_canvas_node_compatibility(tmp_path) -> None:
    vault = default_web_vault(
        os_secrets_dir=tmp_path / "os_secrets",
        shared_vault_dir=tmp_path / "shared_vault",
        use_os_native=False,
        allow_env=False,
    )
    assert vault.service == "web-weaver"
    assert "savage-web" in vault.fallback_services
    assert "key-keep" in vault.fallback_services
    assert "savage-keys" in vault.fallback_services

    legacy_graph = {
        "nodes": [
            {
                "id": "node-savage-keys-1",
                "template_id": "savage-keys",
                "title": "savage-keys",
                "group": "vault",
                "config": {"owner": "fabl-forge"},
            }
        ],
        "edges": [],
    }
    res = canvas_mod.discover_canvas_node(
        legacy_graph["nodes"][0],
        graph=legacy_graph,
        vault=vault,
        registry=RegistryStore(web_weaver.config.PlatformPaths.discover().registry_file),
    )
    assert res["connected"] is True
    assert res["template_id"] == "savage-keys"
