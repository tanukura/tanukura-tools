"""Lossless Schema-Validated Payload Translator & Safe Remote Invoker (`tanukura.bridge_envelope/v1`).

Guarantees:
1. Outgoing parameters & request bodies are validated against the scanned OpenAPI JSON Schema
   BEFORE any outbound network call is made.
2. Incoming remote payloads are translated via declarative dot-path / coercion mapping specs into
   canonical Tanukura objects (e.g. `bento_event`, `tool_entry`, or custom target schemas) and
   validated against the target schema.
3. Every translated output carries `taint_level: "UNTRUSTED_EXTERNAL"` + SHA-256 provenance digest
   so Bento governance hooks prevent prompt-injection escalation.
4. Mutating remote operations (`POST`, `PUT`, `PATCH`, `DELETE`) default to `dry_run=True` unless
   explicitly executed with `dry_run=False`.
"""

from __future__ import annotations

import hashlib
import json
import urllib.parse
from datetime import UTC, datetime
from typing import Any

from .scanner import (
    AtlasError,
    RemoteApiAtlas,
    RemoteOperation,
    _http_json_request,
    resolve_oauth_bearer,
    validate_target_url,
)

BRIDGE_ENVELOPE_SCHEMA = "tanukura.bridge_envelope/v1"

# Built-in Tanukura canonical target schemas for common translation targets
CANONICAL_TARGET_SCHEMAS: dict[str, dict[str, Any]] = {
    "bento_event": {
        "type": "object",
        "required": ["topic", "source_app", "payload"],
        "properties": {
            "topic": {"type": "string"},
            "source_app": {"type": "string"},
            "payload": {"type": "object"},
            "correlation_id": {"type": "string"},
        },
    },
    "resource_item": {
        "type": "object",
        "required": ["id", "title"],
        "properties": {
            "id": {"type": "string"},
            "title": {"type": "string"},
            "status": {"type": "string"},
            "url": {"type": "string"},
            "metadata": {"type": "object"},
        },
    },
}


def validate_against_schema(value: Any, schema: dict[str, Any], *, path: str = "$") -> list[str]:
    """Validate `value` against a JSON Schema subset (`type`, `required`, `enum`, `properties`, `items`)."""
    if not schema or not isinstance(schema, dict):
        return []
    errors: list[str] = []

    expected_type = schema.get("type")
    if expected_type is not None:
        allowed = expected_type if isinstance(expected_type, list) else [expected_type]
        if not _matches_json_type(value, allowed):
            errors.append(f"{path}: expected type {expected_type!r}, got {type(value).__name__}")
            return errors

    if "enum" in schema and isinstance(schema["enum"], list) and value not in schema["enum"]:
        errors.append(f"{path}: value {value!r} not in allowed enum {schema['enum']!r}")

    if isinstance(value, dict):
        for req_key in schema.get("required") or ():
            if req_key not in value or value[req_key] is None:
                errors.append(f"{path}.{req_key}: missing required field")
        props = schema.get("properties")
        if isinstance(props, dict):
            for k, sub_schema in props.items():
                if k in value and isinstance(sub_schema, dict):
                    errors.extend(validate_against_schema(value[k], sub_schema, path=f"{path}.{k}"))
    elif isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, elem in enumerate(value):
                errors.extend(validate_against_schema(elem, item_schema, path=f"{path}[{idx}]"))

    return errors


def _matches_json_type(value: Any, allowed: list[str]) -> bool:
    for t in allowed:
        if t == "null" and value is None:
            return True
        if t == "boolean" and isinstance(value, bool):
            return True
        if t == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if t == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
        if t == "string" and isinstance(value, str):
            return True
        if t == "object" and isinstance(value, dict):
            return True
        if t == "array" and isinstance(value, list):
            return True
    return False


def _extract_dot_path(data: Any, expr: str) -> tuple[bool, Any]:
    """Extract a value via dot-path (e.g. `data.items.0.name` or `$` for root)."""
    if not expr or expr == "$":
        return True, data
    cur = data
    for part in expr.lstrip("$.").split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                idx = int(part)
                cur = cur[idx]
            except (ValueError, IndexError):
                return False, None
        else:
            return False, None
    return True, cur


def _coerce_value(val: Any, target_type: str) -> Any:
    if not target_type or val is None:
        return val
    t = target_type.lower()
    if t == "str" or t == "string":
        return str(val)
    if t == "int" or t == "integer":
        return int(val)
    if t == "float" or t == "number":
        return float(val)
    if t == "bool" or t == "boolean":
        if isinstance(val, str):
            return val.strip().lower() in ("1", "true", "yes", "on")
        return bool(val)
    return val


def translate_payload(
    source_payload: Any,
    mapping_spec: dict[str, Any] | None = None,
    *,
    source_api: str = "external",
    operation_id: str = "",
    target_schema: dict[str, Any] | str | None = None,
    status_code: int = 200,
) -> dict[str, Any]:
    """Translate an external API payload into a schema-validated `tanukura.bridge_envelope/v1`."""
    resolved_schema: dict[str, Any] = {}
    if isinstance(target_schema, str) and target_schema.strip():
        key = target_schema.strip().lower()
        if key not in CANONICAL_TARGET_SCHEMAS:
            raise AtlasError(
                f"Unknown canonical target schema {target_schema!r}; known: {', '.join(sorted(CANONICAL_TARGET_SCHEMAS))}"
            )
        resolved_schema = CANONICAL_TARGET_SCHEMAS[key]
    elif isinstance(target_schema, dict):
        resolved_schema = target_schema

    if mapping_spec:
        canonical: dict[str, Any] = {}
        mapping_errors: list[str] = []
        for dest_key, rule in mapping_spec.items():
            if isinstance(rule, str):
                found, val = _extract_dot_path(source_payload, rule)
                if found:
                    canonical[dest_key] = val
            elif isinstance(rule, dict):
                if "const" in rule:
                    canonical[dest_key] = rule["const"]
                    continue
                src_path = str(rule.get("from") or "")
                found, val = _extract_dot_path(source_payload, src_path) if src_path else (False, None)
                if not found:
                    if "default" in rule:
                        val = rule["default"]
                    elif rule.get("required"):
                        mapping_errors.append(f"Missing required source path {src_path!r} for target field {dest_key!r}")
                        continue
                    else:
                        continue
                coerce_to = str(rule.get("type") or "")
                try:
                    val = _coerce_value(val, coerce_to)
                except (ValueError, TypeError) as exc:
                    mapping_errors.append(f"Coercion failed for {dest_key!r} ({coerce_to}): {exc}")
                    continue
                canonical[dest_key] = val
            else:
                canonical[dest_key] = rule
    else:
        canonical = source_payload if isinstance(source_payload, dict) else {"value": source_payload}
        mapping_errors = []

    schema_errors = validate_against_schema(canonical, resolved_schema)
    all_errors = [*mapping_errors, *schema_errors]
    raw_bytes = json.dumps(source_payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")

    return {
        "schema": BRIDGE_ENVELOPE_SCHEMA,
        "ok": len(all_errors) == 0,
        "source_api": source_api,
        "operation_id": operation_id,
        "status_code": status_code,
        "taint_level": "UNTRUSTED_EXTERNAL",
        "schema_valid": len(all_errors) == 0,
        "validation_errors": all_errors,
        "canonical_data": canonical,
        "source_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "translated_at": datetime.now(UTC).isoformat(),
    }


def _find_operation(atlas: RemoteApiAtlas, operation_id: str) -> RemoteOperation:
    for op in atlas.operations:
        if op.operation_id == operation_id:
            return op
    known = ", ".join(op.operation_id for op in atlas.operations[:15])
    raise AtlasError(f"Operation {operation_id!r} not found in atlas {atlas.api_id!r}. Available: {known}")


def invoke_operation(
    atlas: RemoteApiAtlas,
    operation_id: str,
    *,
    path_params: dict[str, Any] | None = None,
    query_params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
    oauth_provider: str = "",
    extra_headers: dict[str, str] | None = None,
    mapping_spec: dict[str, Any] | None = None,
    target_schema: dict[str, Any] | str | None = None,
    dry_run: bool = True,
    allow_localhost: bool = False,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Pre-flight validate, safely execute (or dry-run), and translate a scanned remote API operation."""
    op = _find_operation(atlas, operation_id)
    p_params = dict(path_params or {})
    q_params = dict(query_params or {})

    # 1. Pre-flight validation against scanned parameters & request body schema
    preflight_errors: list[str] = []
    for param in op.parameters:
        pname = str(param.get("name") or "")
        pin = str(param.get("in") or "query")
        preq = bool(param.get("required", False))
        pschema = param.get("schema") if isinstance(param.get("schema"), dict) else {}
        if pin == "path":
            if pname not in p_params:
                preflight_errors.append(f"Missing required path parameter {pname!r}")
            else:
                preflight_errors.extend(validate_against_schema(p_params[pname], pschema, path=f"path.{pname}"))
        elif pin == "query":
            if preq and pname not in q_params:
                preflight_errors.append(f"Missing required query parameter {pname!r}")
            elif pname in q_params:
                preflight_errors.extend(validate_against_schema(q_params[pname], pschema, path=f"query.{pname}"))

    if body is not None and op.request_schema:
        preflight_errors.extend(validate_against_schema(body, op.request_schema, path="body"))
    elif body is None and op.request_schema and op.request_schema.get("required"):
        preflight_errors.append("Missing required JSON request body")

    if preflight_errors:
        return {
            "schema": BRIDGE_ENVELOPE_SCHEMA,
            "ok": False,
            "dry_run": dry_run,
            "source_api": atlas.api_id,
            "operation_id": op.operation_id,
            "safety_tier": op.safety_tier,
            "taint_level": "UNTRUSTED_EXTERNAL",
            "schema_valid": False,
            "validation_errors": preflight_errors,
        }

    # Build target URL safely
    rendered_path = op.path
    for k, v in p_params.items():
        rendered_path = rendered_path.replace("{" + k + "}", urllib.parse.quote(str(v), safe=""))
    full_url = f"{atlas.base_url.rstrip('/')}/{rendered_path.lstrip('/')}"
    if q_params:
        full_url = f"{full_url}?{urllib.parse.urlencode({k: str(v) for k, v in q_params.items()})}"
    validate_target_url(full_url, allow_localhost=allow_localhost)

    if dry_run:
        return {
            "schema": BRIDGE_ENVELOPE_SCHEMA,
            "ok": True,
            "dry_run": True,
            "source_api": atlas.api_id,
            "operation_id": op.operation_id,
            "method": op.method,
            "url": full_url,
            "safety_tier": op.safety_tier,
            "auth_via_key_keep": bool(oauth_provider),
            "preflight_valid": True,
            "note": "Dry-run passed pre-flight schema validation; re-run with dry_run=False to execute.",
        }

    req_headers: dict[str, str] = dict(extra_headers or {})
    if oauth_provider:
        token = resolve_oauth_bearer(oauth_provider, allow_localhost=allow_localhost)
        req_headers["Authorization"] = f"Bearer {token}"

    status_code, resp_json, raw_text = _http_json_request(
        full_url,
        method=op.method,
        body=body,
        headers=req_headers,
        timeout_s=timeout_s,
        allow_localhost=allow_localhost,
    )
    payload_in = resp_json if resp_json is not None else {"raw_text": raw_text[:4096]}

    # Post-flight validation against the remote API's declared OpenAPI response schema
    response_contract_errors = (
        validate_against_schema(payload_in, op.response_schema, path="response")
        if (200 <= status_code < 300 and op.response_schema)
        else []
    )
    translated = translate_payload(
        payload_in,
        mapping_spec,
        source_api=atlas.api_id,
        operation_id=op.operation_id,
        target_schema=target_schema,
        status_code=status_code,
    )
    translated["dry_run"] = False
    translated["method"] = op.method
    translated["url"] = full_url
    translated["safety_tier"] = op.safety_tier
    translated["response_contract_errors"] = response_contract_errors
    if status_code >= 400:
        translated["ok"] = False
    return translated


__all__ = [
    "BRIDGE_ENVELOPE_SCHEMA",
    "CANONICAL_TARGET_SCHEMAS",
    "invoke_operation",
    "translate_payload",
    "validate_against_schema",
]
