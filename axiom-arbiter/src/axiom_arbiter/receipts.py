"""Tamper-evident ScienceVerificationReceipt seals (`science.verified.v1`), Ed25519/JWS signed via cipher-crest."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

# The canonical payload bound by both the digest and the JWS.
PAYLOAD_KEYS = ("theorem", "axioms_used", "verdict_status", "timestamp")


def canonical_sha256(payload: Mapping[str, Any]) -> str:
    """SHA-256 over canonical JSON (sorted keys, compact separators) so any field reorder is byte-identical."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generate_signing_keypair() -> dict[str, Any]:
    """Fresh Ed25519 authorship keypair (requires `cipher-crest[signing]`)."""
    from cipher_crest.engine import generate_ed25519_keypair

    return generate_ed25519_keypair()


def sign_science_receipt(
    *,
    theorem: str,
    axioms_used: list[str] | tuple[str, ...] = (),
    verdict_status: str,
    timestamp: str | None = None,
    sign_with: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Seal a verification outcome: a flat, JSON-safe receipt carrying its digest, EdDSA JWS and public JWK."""
    from cipher_crest.engine import generate_ed25519_keypair, sign_jws_eddsa

    keypair = sign_with or generate_ed25519_keypair()
    payload = {
        "theorem": theorem,
        "axioms_used": [str(a) for a in axioms_used],
        "verdict_status": verdict_status,
        "timestamp": timestamp or datetime.now(UTC).isoformat(),
    }
    return {
        **payload,
        "alg": "EdDSA",
        "kid": str(keypair.get("kid") or ""),
        "digest": canonical_sha256(payload),
        "jws": sign_jws_eddsa(payload, keypair["private_jwk"], kid=keypair.get("kid")),
        "public_jwk": keypair["public_jwk"],
    }


def verify_science_receipt(receipt: Mapping[str, Any]) -> bool:
    """Recompute the digest and re-verify the JWS; any edit to the payload makes the receipt invalid."""
    from cipher_crest.engine import verify_jws_eddsa

    try:
        payload = {key: receipt[key] for key in PAYLOAD_KEYS}
        if canonical_sha256(payload) != receipt.get("digest"):
            return False
        return bool(verify_jws_eddsa(receipt["jws"], receipt["public_jwk"]).get("valid"))
    except Exception:  # noqa: BLE001 - a malformed receipt is simply not valid
        return False
