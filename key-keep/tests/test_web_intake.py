"""Tests for 127.0.0.1 browser secret intake & RAM-only GitHub repository bootstrapper."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from key_keep.github_pat_web import (
    bootstrap_github_org_repos,
    build_ephemeral_repo_bootstrap_pat_url,
)
from key_keep.metadata import CredentialPolicyStore
from key_keep.store import SecretLookup, StoreResult
from key_keep.web_intake import create_web_intake_server, resolve_intake_item


class _MemoryStore:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def lookup(self, key: str) -> SecretLookup:
        val = self.data.get(key)
        return SecretLookup(key=key, value=val, source="memory" if val is not None else None)

    def get(self, key: str) -> str | None:
        return self.data.get(key)

    def exists(self, key: str) -> bool:
        return key in self.data

    def set(self, key: str, value: str, *, share_globally: bool = True) -> StoreResult:
        self.data[key] = value
        return StoreResult(ok=True, key=key, backends=("memory",))

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None

    def list_keys(self) -> list[str]:
        return sorted(self.data)


def test_resolve_intake_item_known_providers_and_github_orgs() -> None:
    openai_it = resolve_intake_item("OPENAI_API_KEY")
    assert "platform.openai.com" in openai_it.create_url
    assert openai_it.github_org == ""

    gh_it = resolve_intake_item("GITHUB_PAT_STORYARCH_AI")
    assert gh_it.github_org == "storyarch-ai"
    assert "target_name=storyarch-ai" in gh_it.create_url
    assert "administration" not in gh_it.create_url


def test_web_intake_loopback_csrf_and_auto_close(tmp_path: Path) -> None:
    store = _MemoryStore()
    pstore = CredentialPolicyStore(tmp_path / "policies.json")
    items = [
        resolve_intake_item("OPENAI_API_KEY"),
        resolve_intake_item("CF_API_TOKEN"),
    ]
    httpd, url, done_event = create_web_intake_server(
        items,
        store=store,
        policy_store=pstore,
    )
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        parsed = urllib.parse.urlparse(url)
        base = f"http://{parsed.netloc}"
        session_tok = parsed.path.rsplit("/", 1)[-1]

        # 1. Wrong GET path returns 403
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{base}/intake/wrong-token", timeout=5)
        assert exc_info.value.code == 403

        # 2. Valid GET serves no-store HTML page
        with urllib.request.urlopen(url, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Cache-Control") == "no-store"
            html_body = resp.read().decode("utf-8")
            assert "OPENAI_API_KEY" in html_body
            assert "CF_API_TOKEN" in html_body

        # 3. POST without X-Key-Keep-Token CSRF header returns 403
        bad_req = urllib.request.Request(
            f"{base}/api/save",
            data=json.dumps({"key": "OPENAI_API_KEY", "value": "sk-test-1"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as csrf_exc:
            urllib.request.urlopen(bad_req, timeout=5)
        assert csrf_exc.value.code == 403
        assert store.get("OPENAI_API_KEY") is None

        # 4. Save key 1 -> stored, done_event still False
        def _post_key(k: str, v: str) -> dict[str, Any]:
            req = urllib.request.Request(
                f"{base}/api/save",
                data=json.dumps({"key": k, "value": v}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json", "X-Key-Keep-Token": session_tok},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.loads(r.read().decode("utf-8"))

        r1 = _post_key("OPENAI_API_KEY", "sk-live-secret-1")
        assert r1["ok"] is True
        assert r1["all_present"] is False
        assert not done_event.is_set()

        # 5. Save key 2 -> stored, all_present=True, done_event triggers auto-shutdown!
        r2 = _post_key("CF_API_TOKEN", "cf-live-secret-2")
        assert r2["ok"] is True
        assert r2["all_present"] is True
        assert done_event.is_set()
        assert store.get("OPENAI_API_KEY") == "sk-live-secret-1"
        assert store.get("CF_API_TOKEN") == "cf-live-secret-2"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_ephemeral_repo_bootstrap_url_and_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    url = build_ephemeral_repo_bootstrap_pat_url("storyarch-ai")
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert qs["target_name"] == ["storyarch-ai"]
    assert qs["expires_in"] == ["1"]
    assert qs["administration"] == ["write"]

    calls: list[tuple[str, str]] = []

    def _mock_req(
        method: str,
        path: str,
        token: str,
        payload: dict[str, Any] | None = None,
        **_: Any,
    ) -> tuple[int, Any]:
        calls.append((method, path))
        if method == "GET" and path == "repos/storyarch-ai/new-svc":
            return 404, {"message": "Not Found"}
        if method == "POST" and path == "orgs/storyarch-ai/repos":
            assert payload is not None
            assert payload["private"] is True
            return 201, {"full_name": "storyarch-ai/new-svc"}
        if method == "PATCH" and path == "repos/storyarch-ai/new-svc":
            assert payload is not None
            assert payload["web_commit_signoff_required"] is True
            return 200, {}
        if method == "PUT":
            return 204, None
        return 404, {}

    monkeypatch.setattr("key_keep.github_pat_web._github_json_request", _mock_req)
    report = bootstrap_github_org_repos(
        "storyarch-ai",
        [("new-svc", "Private microservice")],
        "github_pat_ephemeralRamOnly",
        private=True,
    )
    assert report["ok"] is True
    assert report["results"][0]["created"] is True
    assert report["results"][0]["dependabot_alerts"] is True
    assert report["results"][0]["actions_sha_pinning"] is True
    assert ("PATCH", "repos/storyarch-ai/new-svc") in calls
