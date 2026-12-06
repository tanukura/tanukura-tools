"""CLI for `api-atlas` (`scan`, `list`, `show`, `translate`, `invoke`, `delete`, `serve`)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import Any

from .scanner import AtlasError, delete_atlas, list_atlases, load_atlas, scan_remote_api
from .translator import invoke_operation, translate_payload


def _emit(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="api-atlas",
        description="Scan external APIs (OpenAPI/OIDC/MCP), detect contract drift, and translate payloads cleanly into Tanukura.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan a remote URL and persist its capability atlas")
    p_scan.add_argument("url", help="Base URL or direct OpenAPI JSON URL")
    p_scan.add_argument("--name", dest="api_id", default="", help="Friendly ID for this remote API")
    p_scan.add_argument("--oauth", dest="oauth_provider", default="", help="Optional key-keep OAuth provider ID")
    p_scan.add_argument("--allow-localhost", action="store_true", help="Allow loopback http://127.0.0.1 / localhost")
    p_scan.add_argument("--no-save", action="store_true", help="Do not persist atlas to disk")

    sub.add_parser("list", help="List all scanned remote APIs")

    p_show = sub.add_parser("show", help="Show discovered operations & schemas for a scanned API")
    p_show.add_argument("api_id")

    p_del = sub.add_parser("delete", help="Delete a cached remote API atlas")
    p_del.add_argument("api_id")

    p_tr = sub.add_parser("translate", help="Translate JSON payload from stdin via a mapping JSON file/string")
    p_tr.add_argument("--mapping", default="", help="JSON mapping object string")
    p_tr.add_argument("--target-schema", default="", help="Canonical schema name (bento_event|resource_item) or JSON")
    p_tr.add_argument("--source-api", default="external")

    p_inv = sub.add_parser("invoke", help="Pre-flight validate & invoke (dry-run by default) a scanned operation")
    p_inv.add_argument("api_id")
    p_inv.add_argument("operation_id")
    p_inv.add_argument("--path-params", default="{}", help="JSON object of path params")
    p_inv.add_argument("--query-params", default="{}", help="JSON object of query params")
    p_inv.add_argument("--body", default="", help="Optional JSON request body string")
    p_inv.add_argument("--oauth", dest="oauth_provider", default="", help="Optional key-keep OAuth provider ID")
    p_inv.add_argument("--execute", action="store_true", help="Actually send the network request (default is dry-run)")
    p_inv.add_argument("--allow-localhost", action="store_true")

    p_srv = sub.add_parser("serve", help="Run standalone hardened FastAPI server for api-atlas")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8776)

    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "scan":
            atlas = scan_remote_api(
                args.url,
                api_id=args.api_id,
                oauth_provider=args.oauth_provider,
                allow_localhost=args.allow_localhost,
                persist=not args.no_save,
            )
            _emit({"ok": True, **atlas.to_dict()})
            return 0
        if args.command == "list":
            items = list_atlases()
            _emit({"ok": True, "count": len(items), "apis": items})
            return 0
        if args.command == "show":
            atlas = load_atlas(args.api_id)
            if atlas is None:
                _emit({"ok": False, "error": f"Unknown scanned API {args.api_id!r}"})
                return 1
            _emit({"ok": True, **atlas.to_dict()})
            return 0
        if args.command == "delete":
            ok = delete_atlas(args.api_id)
            _emit({"ok": ok, "api_id": args.api_id})
            return 0 if ok else 1
        if args.command == "translate":
            raw_in = sys.stdin.read()
            payload = json.loads(raw_in) if raw_in.strip() else {}
            mapping = json.loads(args.mapping) if args.mapping.strip() else None
            t_schema: Any = args.target_schema or None
            if isinstance(t_schema, str) and t_schema.strip().startswith("{"):
                t_schema = json.loads(t_schema)
            res = translate_payload(payload, mapping, source_api=args.source_api, target_schema=t_schema)
            _emit(res)
            return 0 if res.get("ok") else 1
        if args.command == "invoke":
            atlas = load_atlas(args.api_id)
            if atlas is None:
                _emit({"ok": False, "error": f"Unknown scanned API {args.api_id!r}"})
                return 1
            res = invoke_operation(
                atlas,
                args.operation_id,
                path_params=json.loads(args.path_params),
                query_params=json.loads(args.query_params),
                body=json.loads(args.body) if args.body.strip() else None,
                oauth_provider=args.oauth_provider,
                dry_run=not args.execute,
                allow_localhost=args.allow_localhost,
            )
            _emit(res)
            return 0 if res.get("ok") else 1
        if args.command == "serve":
            import uvicorn

            from .app import create_app

            uvicorn.run(create_app(host=args.host, port=args.port), host=args.host, port=args.port)
            return 0
    except (AtlasError, ValueError) as exc:
        _emit({"ok": False, "error": str(exc)})
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
