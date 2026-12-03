"""Comprehensive test suite for Cipher Crest."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cipher_crest import (
    CRYPTO_STANDARDS_REGISTRY,
    build_intoto_execution_statement,
    canonical_jcs_sha256,
    canonicalize_jcs,
    compute_artifact_digests,
    create_crl_jws,
    create_trust_root_manifest,
    generate_and_audit_sbom,
    generate_ed25519_keypair,
    get_standard_spec,
    inspect_and_verify_jwt,
    inspect_jwk,
    inspect_openssh_pubkey,
    inspect_pem_artifact,
    list_standards,
    reinitialize_key_epoch,
    render_security_crest_card,
    resolve_epoch_key_for_seq,
    revoke_key_epoch,
    rotate_key_epoch,
    sign_host_attestation,
    sign_jws_eddsa,
    sign_worker_claim,
    verify_crl_jws,
    verify_host_attestation,
    verify_jws_eddsa,
    verify_trust_root_manifest,
    verify_worker_claim,
)
from cipher_crest.cli import app
from cipher_crest.code_puppy_plugin import (
    TOOL_NAMES,
    cipher_audit_or_generate_sbom,
    cipher_hash_artifact,
    cipher_inspect_jwk,
    cipher_inspect_jwt,
    cipher_inspect_pem,
    cipher_inspect_ssh_key,
    cipher_standards_info,
    get_toolset,
    handle_cipher_command,
    install_into_code_puppy,
)
from cipher_crest.engine import (
    REDACTED_PRIVATE_KEY_PLACEHOLDER,
    REDACTED_SECRET_PLACEHOLDER,
)

runner = CliRunner()


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _make_hs256_jwt(header: dict, payload: dict, secret: str) -> str:
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url(sig)}"


def test_standards_registry_covers_all_seven_standards() -> None:
    expected_ids = {
        "JOSE_JWT",
        "JWK",
        "X509_PEM",
        "OPENSSH_PUBKEY",
        "FIPS_HASH",
        "SPDX",
        "CYCLONEDX",
    }
    assert set(CRYPTO_STANDARDS_REGISTRY.keys()) == expected_ids
    all_stds = list_standards()
    assert len(all_stds) == 7
    for std_id in expected_ids:
        spec = get_standard_spec(std_id)
        assert spec is not None
        assert spec.standard_id == std_id
        assert len(spec.spec_documents) >= 1
        assert len(spec.normative_rules) >= 1

    # Check alias lookup
    assert get_standard_spec("jwt") == CRYPTO_STANDARDS_REGISTRY["JOSE_JWT"]
    assert get_standard_spec("rfc7638") == CRYPTO_STANDARDS_REGISTRY["JWK"]
    assert get_standard_spec("cdx") == CRYPTO_STANDARDS_REGISTRY["CYCLONEDX"]


def test_jwt_inspection_and_hmac_verification() -> None:
    strong_secret = "tanukura-cipher-crest-super-secret-key-32b!"
    now = 1_800_000_000
    token = _make_hs256_jwt(
        {"alg": "HS256", "typ": "JWT", "kid": "key-1"},
        {
            "iss": "https://auth.tanukura.dev",
            "sub": "agent-007",
            "aud": ["bento-suite", "code-puppy"],
            "iat": now - 60,
            "nbf": now - 30,
            "exp": now + 3600,
        },
        strong_secret,
    )
    rep = inspect_and_verify_jwt(
        token,
        hmac_secret=strong_secret,
        expected_issuer="https://auth.tanukura.dev",
        expected_audience="code-puppy",
        current_timestamp=now,
    )
    assert rep.valid_structure is True
    assert rep.algorithm == "HS256"
    assert rep.key_id == "key-1"
    assert rep.signature_verified is True
    assert rep.is_expired is False
    assert rep.seconds_until_expiry == 3600
    assert rep.validation.valid is True
    assert rep.validation.security_posture == "PASS"

    # Wrong HMAC secret must fail verification
    bad_rep = inspect_and_verify_jwt(
        token,
        hmac_secret="wrong-secret-that-is-still-32-bytes-long!!",
        current_timestamp=now,
    )
    assert bad_rep.signature_verified is False
    assert bad_rep.validation.valid is False
    assert any(f.code == "JWT_SIGNATURE_INVALID" for f in bad_rep.validation.findings)


def test_jwt_rfc8725_alg_none_expiry_and_secret_redaction() -> None:
    now = 1_800_000_000
    h_b64 = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    p_b64 = _b64url(
        json.dumps(
            {
                "sub": "user-1",
                "exp": now - 120,
                "nbf": now + 500,
                "client_secret": "top-secret-value-never-leak",
            }
        ).encode("utf-8")
    )
    unsecured_token = f"{h_b64}.{p_b64}."

    rep = inspect_and_verify_jwt(unsecured_token, current_timestamp=now)
    assert rep.validation.valid is False
    assert rep.validation.security_posture == "FAIL"
    assert rep.validation.redacted_secrets is True
    assert rep.payload["client_secret"] == REDACTED_SECRET_PLACEHOLDER
    assert "client_secret" in rep.redacted_claim_keys

    codes = {f.code for f in rep.validation.findings}
    assert "JWT_ALG_NONE_FORBIDDEN" in codes
    assert "JWT_EXPIRED" in codes
    assert "JWT_NOT_YET_VALID" in codes
    assert "JWT_SENSITIVE_CLAIM_REDACTED" in codes


def test_jwk_rfc7638_thumbprint_and_private_key_redaction() -> None:
    # EC P-256 JWK containing private key parameter 'd'
    x_b64 = _b64url(b"\x01" * 32)
    y_b64 = _b64url(b"\x02" * 32)
    d_b64 = _b64url(b"\x99" * 32)
    ec_private_jwk = {
        "kty": "EC",
        "crv": "P-256",
        "x": x_b64,
        "y": y_b64,
        "d": d_b64,
        "kid": "ec-main",
        "use": "sig",
    }

    rep = inspect_jwk(ec_private_jwk)
    assert rep.validation.valid is True
    assert rep.contains_private_key is True
    assert rep.validation.redacted_secrets is True
    assert rep.key_count == 1

    key_info = rep.keys[0]
    assert key_info.contains_private_key is True
    assert key_info.redacted_fields == ["d"]
    assert key_info.sanitized_jwk["d"] == REDACTED_PRIVATE_KEY_PLACEHOLDER
    assert d_b64 not in json.dumps(rep.model_dump())

    # Verify exact RFC 7638 canonical SHA-256 thumbprint calculation
    expected_canonical = json.dumps(
        {"crv": "P-256", "kty": "EC", "x": x_b64, "y": y_b64},
        separators=(",", ":"),
        sort_keys=True,
    )
    expected_tp = _b64url(hashlib.sha256(expected_canonical.encode("utf-8")).digest())
    assert key_info.canonical_thumbprint_json == expected_canonical
    assert key_info.thumbprint_sha256 == expected_tp
    assert rep.primary_thumbprint_uri == f"urn:ietf:params:oauth:jwk-thumbprint:sha-256:{expected_tp}"
    assert any(f.code == "JWK_CONTAINS_PRIVATE_KEY_MATERIAL" for f in rep.validation.findings)


def test_openssh_pubkey_wire_format_and_fingerprint() -> None:
    # Build a deterministic RFC 4253 / RFC 8709 ssh-ed25519 wire blob
    alg_bytes = b"ssh-ed25519"
    pub_raw = bytes(range(32))
    wire_blob = struct.pack(">I", len(alg_bytes)) + alg_bytes + struct.pack(">I", len(pub_raw)) + pub_raw
    b64_blob = base64.b64encode(wire_blob).decode("ascii")
    pubkey_line = f"ssh-ed25519 {b64_blob} tanukura@bento"

    rep = inspect_openssh_pubkey(pubkey_line)
    assert rep.validation.valid is True
    assert rep.outer_key_type == "ssh-ed25519"
    assert rep.inner_key_type == "ssh-ed25519"
    assert rep.key_bits == 256
    assert rep.comment == "tanukura@bento"

    expected_sha256_fp = "SHA256:" + base64.b64encode(hashlib.sha256(wire_blob).digest()).decode("ascii").rstrip("=")
    assert rep.fingerprint_sha256 == expected_sha256_fp

    # Outer prefix mismatch must be flagged
    mismatch_rep = inspect_openssh_pubkey(f"ssh-rsa {b64_blob} mismatch@bento")
    assert mismatch_rep.validation.valid is False
    assert any(f.code == "SSH_KEY_TYPE_MISMATCH" for f in mismatch_rep.validation.findings)

    # Private key block must be blocked
    priv_rep = inspect_openssh_pubkey("-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----")
    assert priv_rep.validation.valid is False
    assert priv_rep.validation.redacted_secrets is True
    assert any(f.code == "SSH_PRIVATE_KEY_BLOCKED" for f in priv_rep.validation.findings)


def test_x509_pem_inspection_and_private_key_redaction() -> None:
    # Construct a valid ASN.1 DER SEQUENCE (tag 0x30, length 10, 10 bytes content)
    der_payload = b"\x30\x0a" + (b"\x02\x03\x01\x00\x01" * 2)
    b64_cert = base64.b64encode(der_payload).decode("ascii")
    pem_text = (
        f"-----BEGIN CERTIFICATE-----\n{b64_cert}\n-----END CERTIFICATE-----\n"
        "-----BEGIN PRIVATE KEY-----\nU0VDUkVUX1BSSVZBVEVfS0VZX0JZVEVT\n-----END PRIVATE KEY-----"
    )

    res = inspect_pem_artifact(pem_text)
    assert res["block_count"] == 2
    assert res["redacted_private_keys"] == 1
    assert res["validation"]["redacted_secrets"] is True
    assert "U0VDUkVUX1BSSVZBVEVfS0VZX0JZVEVT" not in json.dumps(res)

    cert_block = res["blocks"][0]
    assert cert_block["label"] == "CERTIFICATE"
    assert cert_block["asn1_valid_sequence"] is True
    assert cert_block["fingerprint_sha256"] == hashlib.sha256(der_payload).hexdigest()

    priv_block = res["blocks"][1]
    assert priv_block["redacted"] is True
    assert priv_block["payload"] == REDACTED_PRIVATE_KEY_PLACEHOLDER


def test_fips_hash_and_w3c_sri_verification(tmp_path: Path) -> None:
    artifact = tmp_path / "payload.bin"
    content = b"Tanukura Cipher Crest deterministic FIPS 180-4 & W3C SRI test vector"
    artifact.write_bytes(content)

    rep = compute_artifact_digests(artifact)
    assert rep.byte_length == len(content)
    assert rep.sha256 == hashlib.sha256(content).hexdigest()
    assert rep.sha384 == hashlib.sha384(content).hexdigest()
    assert rep.sha512 == hashlib.sha512(content).hexdigest()
    assert rep.sha3_256 == hashlib.sha3_256(content).hexdigest()
    assert rep.blake2b == hashlib.blake2b(content).hexdigest()

    # Verify matching W3C SRI sha384 string
    sri_ok = compute_artifact_digests(artifact, verify_expected=rep.sri_sha384)
    assert sri_ok.verified is True
    assert sri_ok.matched_algorithm == "sri_sha384"
    assert sri_ok.validation.valid is True

    # Verify mismatching digest fails
    sri_bad = compute_artifact_digests(artifact, verify_expected="sha256:0000000000")
    assert sri_bad.verified is False
    assert sri_bad.validation.valid is False
    assert any(f.code == "FIPS_HASH_MISMATCH" for f in sri_bad.validation.findings)


def test_sbom_generation_and_auditing_cyclonedx_and_spdx(tmp_path: Path) -> None:
    proj_dir = tmp_path / "demo-project"
    proj_dir.mkdir()
    (proj_dir / "pyproject.toml").write_text(
        '[project]\nname = "demo-project"\nversion = "1.2.3"\nlicense = { text = "MIT" }\n'
        'dependencies = ["pydantic>=2.9.0", "pillow>=11.0.0", "rich>=13.9.0"]\n',
        encoding="utf-8",
    )

    cdx_out = tmp_path / "bom.cdx.json"
    cdx_rep = generate_and_audit_sbom(proj_dir, format_id="CYCLONEDX", output_path=cdx_out)
    assert cdx_out.is_file()
    assert cdx_rep.standard_id == "CYCLONEDX"
    assert cdx_rep.action_performed == "generated_and_audited"
    assert cdx_rep.total_components == 3
    assert cdx_rep.components_with_purl == 3
    assert cdx_rep.components_with_hashes == 3
    assert cdx_rep.validation.valid is True

    spdx_out = tmp_path / "bom.spdx.json"
    spdx_rep = generate_and_audit_sbom(proj_dir, format_id="SPDX", output_path=spdx_out)
    assert spdx_out.is_file()
    assert spdx_rep.standard_id == "SPDX"
    assert spdx_rep.spec_version == "SPDX-2.3"
    assert spdx_rep.total_components == 3
    assert spdx_rep.validation.valid is True

    # Audit an existing CycloneDX SBOM containing a copyleft license and a missing purl
    custom_cdx = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"name": "audit-target", "version": "0.1.0"}},
        "components": [
            {
                "type": "library",
                "name": "gpl-engine",
                "version": "3.0.0",
                "licenses": [{"license": {"id": "GPL-3.0-only"}}],
            }
        ],
    }
    custom_cdx_path = tmp_path / "custom.cdx.json"
    custom_cdx_path.write_text(json.dumps(custom_cdx), encoding="utf-8")
    audit_rep = generate_and_audit_sbom(custom_cdx_path)
    assert audit_rep.action_performed == "audited"
    assert audit_rep.copyleft_count == 1
    finding_codes = {f.code for f in audit_rep.validation.findings}
    assert "SBOM_COPYLEFT_LICENSE_DETECTED" in finding_codes
    assert "SBOM_COMPONENT_MISSING_PURL" in finding_codes


def test_visual_security_crest_card_png_generation(tmp_path: Path) -> None:
    now = 1_800_000_000
    token = _make_hs256_jwt(
        {"alg": "HS256", "typ": "JWT"},
        {"iss": "tanukura", "exp": now + 600},
        "super-secret-32-byte-signing-key!!",
    )
    rep = inspect_and_verify_jwt(token, hmac_secret="super-secret-32-byte-signing-key!!", current_timestamp=now)
    card_path = tmp_path / "crest-audit.png"
    card = render_security_crest_card(rep.model_dump(), title="JWT Visual Audit", save_preview_path=card_path)

    assert card_path.is_file()
    assert card["png_byte_length"] > 500
    assert card["png_bytes"][:8] == b"\x89PNG\r\n\x1a\n"
    assert card["security_posture"] == "PASS"


def test_code_puppy_plugin_toolset_and_uc_installer(tmp_path: Path) -> None:
    toolset = get_toolset()
    assert getattr(toolset, "id", None) == "cipher_crest"

    info = cipher_standards_info("JOSE_JWT")
    assert info["found"] is True
    assert info["standard"]["standard_id"] == "JOSE_JWT"

    all_info = cipher_standards_info()
    assert all_info["count"] == 7

    assert len(TOOL_NAMES) == 7

    # Test tool wrappers directly
    jwt_token = _make_hs256_jwt({"alg": "HS256"}, {"exp": 2_000_000_000}, "secret-key-at-least-32-bytes-long!!")
    jwt_res = cipher_inspect_jwt(jwt_token, hmac_secret="secret-key-at-least-32-bytes-long!!", current_timestamp=1_900_000_000)
    assert isinstance(jwt_res, dict) or hasattr(jwt_res, "return_value")

    jwk_res = cipher_inspect_jwk({"kty": "OKP", "crv": "Ed25519", "x": _b64url(b"\x11" * 32)})
    assert isinstance(jwk_res, dict)

    alg_bytes = b"ssh-ed25519"
    pub_raw = b"\x22" * 32
    wire_blob = struct.pack(">I", len(alg_bytes)) + alg_bytes + struct.pack(">I", len(pub_raw)) + pub_raw
    ssh_res = cipher_inspect_ssh_key(f"ssh-ed25519 {base64.b64encode(wire_blob).decode('ascii')}")
    assert ssh_res["key_bits"] == 256

    der = b"\x30\x03\x02\x01\x05"
    pem_res = cipher_inspect_pem(f"-----BEGIN PUBLIC KEY-----\n{base64.b64encode(der).decode('ascii')}\n-----END PUBLIC KEY-----")
    assert pem_res["block_count"] == 1

    hash_res = cipher_hash_artifact("hello-cipher-crest")
    assert len(hash_res["sha256"]) == 64

    sbom_res = cipher_audit_or_generate_sbom(str(Path(__file__).resolve().parent.parent))
    assert sbom_res["standard_id"] == "CYCLONEDX"
    assert sbom_res["total_components"] >= 4

    # Slash command handler
    help_text = handle_cipher_command([])
    assert "/cipher jwt" in help_text
    std_cmd_json = json.loads(handle_cipher_command(["standards", "JWK"]))
    assert std_cmd_json["standard"]["standard_id"] == "JWK"

    # Install UC tool into isolated tmp_path
    uc_dir = tmp_path / "uc_bento"
    install_res = install_into_code_puppy(target_dir=uc_dir)
    assert install_res["installed"] is True
    assert install_res["tool_name"] == "cipher_crest"
    assert install_res["namespace"] == "bento"
    uc_file = uc_dir / "cipher_crest.py"
    assert uc_file.is_file()
    uc_code = uc_file.read_text(encoding="utf-8")
    assert '"name": "cipher_crest"' in uc_code
    assert '"namespace": "bento"' in uc_code


def test_cli_commands(tmp_path: Path) -> None:
    res_std = runner.invoke(app, ["standards", "--json"])
    assert res_std.exit_code == 0
    assert "JOSE_JWT" in res_std.stdout

    sample_file = tmp_path / "sample.txt"
    sample_file.write_text("tanukura-cli-test", encoding="utf-8")
    card_png = tmp_path / "hash-card.png"
    res_hash = runner.invoke(app, ["hash", str(sample_file), "--card", str(card_png)])
    assert res_hash.exit_code == 0
    assert card_png.is_file()


def test_canonicalize_jcs_rfc8785_determinism() -> None:
    a = {"b": 1.0, "a": -0.0, "nested": {"z": True, "m": "hello\u0020world"}, "arr": [3, 1, 2]}
    b = {"arr": [3, 1, 2], "nested": {"m": "hello world", "z": True}, "a": 0, "b": 1}
    assert canonicalize_jcs(a) == canonicalize_jcs(b)
    assert canonicalize_jcs(a) == '{"a":0,"arr":[3,1,2],"b":1,"nested":{"m":"hello world","z":true}}'
    assert canonical_jcs_sha256(a) == canonical_jcs_sha256(b)

    with pytest.raises(ValueError):
        canonicalize_jcs({"bad": float("nan")})


def test_ed25519_jws_sign_verify_and_tamper_rejection() -> None:
    pytest.importorskip("cryptography")
    kp = generate_ed25519_keypair()
    assert kp["public_jwk"]["kty"] == "OKP"
    assert kp["public_jwk"]["crv"] == "Ed25519"
    assert "d" not in kp["public_jwk"]
    assert kp["private_jwk"]["d"]

    payload = {"bundle_id": "test-bundle", "bundle_epoch": 7, "rules": []}
    jws = sign_jws_eddsa(payload, kp["private_jwk"])
    assert len(jws.split(".")) == 3

    ok = verify_jws_eddsa(jws, kp["public_jwk"])
    assert ok["valid"] is True
    assert ok["payload"] == payload
    assert ok["kid"] == kp["kid"]

    # Tamper payload segment
    h_b64, p_b64, s_b64 = jws.split(".")
    tampered_p = _b64url(b'{"bundle_id":"test-bundle","bundle_epoch":1,"rules":[]}')
    bad = verify_jws_eddsa(f"{h_b64}.{tampered_p}.{s_b64}", kp["public_jwk"])
    assert bad["valid"] is False

    # Wrong key fails
    other = generate_ed25519_keypair()
    wrong_key = verify_jws_eddsa(jws, other["public_jwk"])
    assert wrong_key["valid"] is False

    # Disallowed alg=none fails
    none_hdr = _b64url(b'{"alg":"none"}')
    none_res = verify_jws_eddsa(f"{none_hdr}.{p_b64}.{s_b64}", kp["public_jwk"])
    assert none_res["valid"] is False


def test_intoto_dual_attestation_and_trust_root_epochs() -> None:
    pytest.importorskip("cryptography")
    root_kp = generate_ed25519_keypair()
    host1_kp = generate_ed25519_keypair()
    host2_kp = generate_ed25519_keypair()
    worker_kp = generate_ed25519_keypair()

    claim_payload = {
        "operation": "tanukura.vault.v1/verify_weight",
        "input_sha256": "a" * 64,
        "output_sha256": "b" * 64,
        "duration_ms": 12,
    }
    worker_sig = sign_worker_claim(claim_payload, worker_kp["private_jwk"])
    assert verify_worker_claim(worker_sig, worker_kp["public_jwk"])["valid"] is True

    stmt = build_intoto_execution_statement(
        receipt_id="rcpt_test_1",
        seq=1,
        prev_receipt_sha256="0" * 64,
        cartridge_id="model-mapper",
        capability="tanukura.vault.v1",
        operation="tanukura.vault.v1/verify_weight",
        input_sha256="a" * 64,
        output_sha256="b" * 64,
    )
    host_sig = sign_host_attestation(stmt, host1_kp["private_jwk"])
    signed_stmt = {**stmt, "signatures": {"worker_claim": worker_sig, "host_attestation": host_sig}}
    assert verify_host_attestation(signed_stmt, host1_kp["public_jwk"])["valid"] is True

    # Payload tamper after signing must fail verification
    tampered_stmt = json.loads(json.dumps(signed_stmt))
    tampered_stmt["predicate"]["decision"] = "DENY"
    assert verify_host_attestation(tampered_stmt, host1_kp["public_jwk"])["valid"] is False

    # Trust root creation, rotation, revocation, and reinitialization
    tr_jws = create_trust_root_manifest(root_kp["private_jwk"], host1_kp["public_jwk"], valid_from_seq=0)
    tr_ver = verify_trust_root_manifest(tr_jws, root_kp["public_jwk"])
    assert tr_ver["valid"] is True

    rot = rotate_key_epoch(
        tr_jws,
        root_private_jwk=root_kp["private_jwk"],
        old_private_jwk=host1_kp["private_jwk"],
        new_public_jwk=host2_kp["public_jwk"],
        new_private_jwk=host2_kp["private_jwk"],
        effective_seq=3,
    )
    assert rot["old_kid"] == host1_kp["kid"]
    assert rot["new_kid"] == host2_kp["kid"]
    assert verify_trust_root_manifest(rot["trust_root_jws"], root_kp["public_jwk"])["valid"] is True

    rev = revoke_key_epoch(
        rot["trust_root_jws"],
        root_private_jwk=root_kp["private_jwk"],
        kid=host2_kp["kid"],
        compromised_at_seq=3,
    )
    rev_ver = verify_trust_root_manifest(rev["trust_root_jws"], root_kp["public_jwk"])
    assert rev_ver["valid"] is True
    assert resolve_epoch_key_for_seq(rev_ver["manifest"], host2_kp["kid"], 3)["valid"] is True
    bad_rev = resolve_epoch_key_for_seq(rev_ver["manifest"], host2_kp["kid"], 4)
    assert bad_rev["valid"] is False
    assert "VERIFY_ERR_KEY_REVOKED" in bad_rev["error"]

    host3_kp = generate_ed25519_keypair()
    reinit = reinitialize_key_epoch(
        rev["trust_root_jws"],
        root_private_jwk=root_kp["private_jwk"],
        new_public_jwk=host3_kp["public_jwk"],
        local_seq=4,
        anchored_seq=6,
        last_anchored_root="c" * 64,
    )
    assert reinit["reinit_event"]["event_type"] == "ledger.epoch_reinitialized.v1"
    assert reinit["reinit_event"]["effective_seq"] == 5
    assert reinit["reinit_event"]["anchored_seq"] == 6
    assert reinit["reinit_event"]["gap_start_seq"] == 4
    assert reinit["reinit_event"]["gap_end_seq"] == 6
    assert resolve_epoch_key_for_seq(reinit["manifest"], host3_kp["kid"], 5)["valid"] is True

    # Replaying an unrelated JWS signed by host1_kp into rotation_receipt must fail
    tampered_manifest = json.loads(json.dumps(rot["manifest"]))
    tampered_manifest["epochs"][1]["rotation_receipt"]["old_signature_jws"] = sign_jws_eddsa(
        {"unrelated": True, "effective_seq": 999},
        host1_kp["private_jwk"],
        kid=host1_kp["kid"],
    )
    tampered_tr = sign_jws_eddsa(tampered_manifest, root_kp["private_jwk"], kid=root_kp["kid"])
    assert verify_trust_root_manifest(tampered_tr, root_kp["public_jwk"])["valid"] is False

    crl = create_crl_jws(root_kp["private_jwk"], [{"kid": host2_kp["kid"], "compromised_at_seq": 3}])
    crl_ver = verify_crl_jws(crl, root_kp["public_jwk"])
    assert crl_ver["valid"] is True
    assert host2_kp["kid"] in crl_ver["payload"]["revoked_kids"]
