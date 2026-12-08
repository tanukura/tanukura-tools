"""CLI entrypoint for `tanukura-sandbox`."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from tanukura_sandbox.runner import (
    DEFAULT_GRACE_S,
    DEFAULT_IMAGE,
    DEFAULT_MEMORY,
    DEFAULT_PIDS_LIMIT,
    build_sandbox_image,
    cleanup_orphans,
    detect_podman_backend,
    doctor_report,
    graceful_stop_container,
    run_imre_algo,
    run_sandbox,
    stop_all_managed,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tanukura-sandbox",
        description="Minimal standalone rootless Podman Linux /sandbox with durable leases & graceful shutdowns.",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_doc = sub.add_parser("doctor", help="Inspect Podman backend, image readiness, and managed containers.")
    p_doc.add_argument("--image", default=DEFAULT_IMAGE)
    p_doc.add_argument("--json", action="store_true")

    p_build = sub.add_parser("build", help="Build localhost/tanukura-sandbox:latest from Containerfile.")
    p_build.add_argument("--image", default=DEFAULT_IMAGE)
    p_build.add_argument("--no-cache", action="store_true")
    p_build.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="Run a command inside the durable sandbox with graceful SIGTERM shutdown.")
    p_run.add_argument("--image", default=DEFAULT_IMAGE)
    p_run.add_argument("--mount", action="append", default=[], help="Mount spec `<host>:<container>[:ro|rw]`")
    p_run.add_argument("--env", action="append", default=[], help="Extra env `KEY=VALUE`")
    p_run.add_argument("--workdir", default="/workspace")
    p_run.add_argument("--label", default="run")
    p_run.add_argument("--timeout", type=float, default=300.0)
    p_run.add_argument("--grace", type=int, default=DEFAULT_GRACE_S)
    p_run.add_argument("--memory", default=DEFAULT_MEMORY)
    p_run.add_argument("--pids-limit", type=int, default=DEFAULT_PIDS_LIMIT)
    p_run.add_argument("--no-cache-volumes", action="store_true")
    p_run.add_argument("--network", default="default")
    p_run.add_argument("--json", action="store_true")
    p_run.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to execute inside sandbox (prefix with `--`).")

    p_stop = sub.add_parser("stop", help="Gracefully stop a managed sandbox container (or `all`).")
    p_stop.add_argument("target", help="Container name or `all`")
    p_stop.add_argument("--grace", type=int, default=DEFAULT_GRACE_S)
    p_stop.add_argument("--json", action="store_true")

    p_clean = sub.add_parser("cleanup", help="Reap orphaned managed containers & stale leases.")
    p_clean.add_argument("--grace", type=int, default=DEFAULT_GRACE_S)
    p_clean.add_argument("--json", action="store_true")

    p_imre = sub.add_parser("imre", help="AOT-compile and execute a typed Python algorithm via Imre inside /sandbox.")
    p_imre.add_argument("--script", default="", help="Host path to typed Python .py file")
    p_imre.add_argument("--code", default="", help="Inline typed Python source code")
    p_imre.add_argument("--mode", choices=("run", "benchmark", "build"), default="run")
    p_imre.add_argument("--mount", action="append", default=[], help="Extra mount `<host>:<container>[:ro|rw]`")
    p_imre.add_argument("--timeout", type=float, default=300.0)
    p_imre.add_argument("--json", action="store_true")
    p_imre.add_argument("script_args", nargs=argparse.REMAINDER, help="Arguments passed to the compiled binary (prefix with `--`).")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.subcommand in (None, "doctor"):
        rep = doctor_report(image=getattr(args, "image", DEFAULT_IMAGE))
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep.get("ok") else 1

    if args.subcommand == "build":
        res = build_sandbox_image(image=args.image, no_cache=args.no_cache)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.subcommand == "stop":
        be = detect_podman_backend()
        if args.target.lower() == "all":
            res = stop_all_managed(be, grace_s=args.grace)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0
        ok = graceful_stop_container(be, args.target, grace_s=args.grace, remove=True)
        print(json.dumps({"ok": ok, "stopped": args.target}, indent=2))
        return 0 if ok else 1

    if args.subcommand == "cleanup":
        res = cleanup_orphans(grace_s=args.grace)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.subcommand == "imre":
        s_args = list(args.script_args)
        if s_args and s_args[0] == "--":
            s_args = s_args[1:]
        res = run_imre_algo(
            script_path=args.script or None,
            code=args.code,
            script_args=s_args,
            mode=args.mode,
            mounts=args.mount,
            timeout_s=args.timeout,
        )
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if res.get("stdout"):
                sys.stdout.write(str(res["stdout"]) + "\n")
            if res.get("stderr"):
                sys.stderr.write(str(res["stderr"]) + "\n")
        return int(res.get("returncode", 0 if res.get("ok") else 1))

    if args.subcommand == "run":
        cmd = list(args.cmd)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            parser.error("Missing sandbox command (pass after `--`).")
        env_map: dict[str, str] = {}
        for item in args.env:
            if "=" in item:
                k, v = item.split("=", 1)
                env_map[k] = v
        res = run_sandbox(
            cmd,
            image=args.image,
            mounts=args.mount,
            env=env_map,
            workdir=args.workdir,
            label=args.label,
            timeout_s=args.timeout,
            grace_s=args.grace,
            memory=args.memory,
            pids_limit=args.pids_limit,
            use_cache_volumes=not args.no_cache_volumes,
            network=args.network,
        )
        if args.json:
            print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        else:
            if res.stdout:
                sys.stdout.write(res.stdout)
            if res.stderr:
                sys.stderr.write(res.stderr)
        return res.returncode

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
