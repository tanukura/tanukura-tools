"""Credential vault helpers backed by `key_keep` (with legacy service fallbacks)."""

from __future__ import annotations

from pathlib import Path

from key_keep.store import SHARED_VAULT_SERVICE, KeyringVault

DEFAULT_WEB_SERVICE = "web-weaver"
LEGACY_WEB_FALLBACK_SERVICES: tuple[str, ...] = (
    "savage-web",
    "key-keep",
    "savage-keys",
    SHARED_VAULT_SERVICE,
)


def default_web_vault(
    *,
    service: str = DEFAULT_WEB_SERVICE,
    os_secrets_dir: Path | None = None,
    shared_vault_dir: Path | None = None,
    systemd_creds_dir: Path | None = None,
    use_os_native: bool = True,
    allow_env: bool | None = None,
) -> KeyringVault:
    """Construct a ``KeyringVault`` configured for ``web-weaver`` and legacy fallbacks."""
    return KeyringVault(
        service=service,
        fallback_services=LEGACY_WEB_FALLBACK_SERVICES,
        os_secrets_dir=os_secrets_dir,
        shared_vault_dir=shared_vault_dir,
        systemd_creds_dir=systemd_creds_dir,
        use_os_native=use_os_native,
        allow_env=allow_env,
    )
