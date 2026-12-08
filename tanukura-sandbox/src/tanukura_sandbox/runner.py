"""Durable rootless Podman Linux `/sandbox` engine with PID 1 tini & graceful SIGTERM shutdowns."""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_IMAGE = "localhost/tanukura-sandbox:latest"
MANAGED_LABEL = "tanukura.managed=true"
DEFAULT_GRACE_S = 10
DEFAULT_MEMORY = "8g"
DEFAULT_PIDS_LIMIT = 512

CACHE_VOLUMES: tuple[tuple[str, str], ...] = (
    ("tanukura-sbx-uv-cache", "/cache/uv"),
    ("tanukura-sbx-uv-python", "/cache/uv-python"),
    ("tanukura-sbx-cargo-cache", "/cache/cargo"),
)

_TELEMETRY_OFF_ENV: dict[str, str] = {
    "UV_DISABLE_TELEMETRY": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
}

_WIN_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/](.*)$")


@dataclass(frozen=True)
class PodmanBackend:
    """Resolved standalone Podman command prefix (native or WSL rootless Podman; never Docker)."""

    mode: str  # "native" | "wsl"
    argv_prefix: tuple[str, ...]
    wsl_distro: str = ""
    version: str = ""

    def cmd(self, *podman_args: str) -> list[str]:
        return [*self.argv_prefix, *podman_args]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "argv_prefix": list(self.argv_prefix),
            "wsl_distro": self.wsl_distro,
            "version": self.version,
        }


@dataclass(frozen=True)
class SandboxRunResult:
    """Structured result of a durable sandbox execution."""

    run_id: str
    container_name: str
    image: str
    returncode: int
    timed_out: bool
    interrupted: bool
    graceful_shutdown: bool
    elapsed_s: float
    stdout: str
    stderr: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "container_name": self.container_name,
            "image": self.image,
            "returncode": self.returncode,
            "timed_out": self.timed_out,
            "interrupted": self.interrupted,
            "graceful_shutdown": self.graceful_shutdown,
            "elapsed_s": round(self.elapsed_s, 3),
            "stdout": self.stdout,
            "stderr": self.stderr,
        }


def sandbox_state_dir() -> Path:
    """Durable state directory for active sandbox leases (`~/.tanukura/bento/sandbox`)."""
    override = os.environ.get("TANUKURA_SANDBOX_STATE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    bento_home = os.environ.get("TANUKURA_BENTO_HOME", "").strip()
    if bento_home:
        return Path(bento_home).expanduser().resolve() / "sandbox"
    return Path.home() / ".tanukura" / "bento" / "sandbox"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Crash-safe temp + fsync + replace JSON persistence."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    encoded = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        with tmp.open("wb") as fp:
            fp.write(encoded)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()


def to_wsl_path(host_path: str | Path) -> str:
    """Convert a Windows path (`F:\\REPOS\\foo`) to a WSL mount path (`/mnt/f/REPOS/foo`)."""
    raw = str(host_path).strip()
    if raw.startswith("/"):
        return raw
    m = _WIN_DRIVE_RE.match(raw)
    if m:
        drive = m.group(1).lower()
        rest = m.group(2).replace("\\", "/")
        return f"/mnt/{drive}/{rest}"
    return raw.replace("\\", "/")


def _format_mount_spec(mount_spec: str, backend: PodmanBackend) -> str:
    """Normalize `<host_path>:<container_path>[:ro|rw]` across Windows + WSL Podman."""
    # Handle Windows drive letter (`C:\...:/src:ro` -> split carefully after drive prefix)
    raw = mount_spec.strip()
    if backend.mode == "wsl":
        m = re.match(r"^([A-Za-z]:[^:]+):([^:]+)(?::(.+))?$", raw)
        if m:
            host_p = to_wsl_path(m.group(1))
            cont_p = m.group(2)
            opts = m.group(3) or "ro"
            return f"{host_p}:{cont_p}:{opts}"
    parts = raw.split(":")
    if len(parts) == 2:
        return f"{parts[0]}:{parts[1]}:ro"
    return raw


def _probe_podman_version(argv_prefix: Sequence[str]) -> str | None:
    try:
        proc = subprocess.run(
            [*argv_prefix, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and "podman" in proc.stdout.lower():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _list_wsl_distros() -> list[str]:
    if os.name != "nt":
        return []
    try:
        proc = subprocess.run(
            ["wsl", "-l", "-q"],
            capture_output=True,
            timeout=8,
            check=False,
        )
        if proc.returncode != 0:
            return []
        # `wsl -l -q` outputs UTF-16LE on Windows
        raw_bytes = proc.stdout or b""
        text = raw_bytes.decode("utf-16-le", errors="ignore") if b"\x00" in raw_bytes else raw_bytes.decode("utf-8", errors="ignore")
        return [ln.strip().lstrip("\ufeff") for ln in text.splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def detect_podman_backend() -> PodmanBackend:
    """Resolve a standalone rootless Podman backend (native binary or WSL Podman; never Docker)."""
    env_bin = os.environ.get("TANUKURA_PODMAN_BIN", "").strip()
    if env_bin:
        ver = _probe_podman_version([env_bin])
        if ver:
            return PodmanBackend(mode="native", argv_prefix=(env_bin,), version=ver)
        raise RuntimeError(f"TANUKURA_PODMAN_BIN={env_bin!r} did not respond to `--version`.")

    native = shutil.which("podman")
    if native:
        ver = _probe_podman_version([native])
        if ver:
            return PodmanBackend(mode="native", argv_prefix=(native,), version=ver)

    if os.name == "nt":
        env_distro = os.environ.get("TANUKURA_PODMAN_WSL_DISTRO", "").strip()
        candidates = [env_distro] if env_distro else []
        if not candidates:
            distros = _list_wsl_distros()
            # Prefer non-Ubuntu distros first (respecting workspaces that keep Ubuntu untouched)
            non_ubuntu = [d for d in distros if d.lower() != "ubuntu"]
            candidates = non_ubuntu + [d for d in distros if d.lower() == "ubuntu"]

        for distro in candidates:
            if not distro:
                continue
            prefix = ("wsl", "-d", distro, "--", "/usr/bin/podman")
            ver = _probe_podman_version(prefix)
            if ver:
                return PodmanBackend(mode="wsl", argv_prefix=prefix, wsl_distro=distro, version=ver)

    raise RuntimeError(
        "No rootless Podman runtime found (checked native `podman` and WSL `/usr/bin/podman`). "
        "Install Podman or set TANUKURA_PODMAN_BIN / TANUKURA_PODMAN_WSL_DISTRO."
    )


def default_containerfile_path() -> Path:
    return Path(__file__).resolve().parents[2] / "Containerfile"


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == 259  # STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def image_exists(backend: PodmanBackend, image: str = DEFAULT_IMAGE) -> bool:
    proc = subprocess.run(
        backend.cmd("image", "exists", image),
        capture_output=True,
        timeout=15,
        check=False,
    )
    return proc.returncode == 0


def list_managed_containers(
    backend: PodmanBackend,
    *,
    include_stopped: bool = True,
) -> list[dict[str, Any]]:
    """List containers labeled `tanukura.managed=true`."""
    args = ["ps"]
    if include_stopped:
        args.append("-a")
    args.extend(["--filter", f"label={MANAGED_LABEL}", "--format", "json"])
    proc = subprocess.run(
        backend.cmd(*args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        parsed = json.loads(proc.stdout)
        return parsed if isinstance(parsed, list) else []
    except ValueError:
        return []


def graceful_stop_container(
    backend: PodmanBackend,
    container_name: str,
    *,
    grace_s: int = DEFAULT_GRACE_S,
    remove: bool = True,
) -> bool:
    """Send SIGTERM via `podman stop --time <grace_s>` for clean shutdown, then ensure removal."""
    stop_proc = subprocess.run(
        backend.cmd("stop", "--ignore", "--time", str(max(1, grace_s)), container_name),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=max(15, grace_s + 15),
        check=False,
    )
    if remove:
        subprocess.run(
            backend.cmd("rm", "--ignore", "--force", container_name),
            capture_output=True,
            timeout=15,
            check=False,
        )
    return stop_proc.returncode == 0


def stop_all_managed(
    backend: PodmanBackend | None = None,
    *,
    grace_s: int = DEFAULT_GRACE_S,
) -> dict[str, Any]:
    """Gracefully stop all running `tanukura.managed=true` containers."""
    be = backend or detect_podman_backend()
    containers = list_managed_containers(be, include_stopped=True)
    stopped: list[str] = []
    for c in containers:
        names = c.get("Names") or []
        cname = str(names[0] if isinstance(names, list) and names else c.get("Id", ""))
        if not cname:
            continue
        graceful_stop_container(be, cname, grace_s=grace_s, remove=True)
        stopped.append(cname)
    return {"ok": True, "stopped_count": len(stopped), "stopped": stopped}


def cleanup_orphans(
    backend: PodmanBackend | None = None,
    *,
    grace_s: int = DEFAULT_GRACE_S,
) -> dict[str, Any]:
    """Reap orphaned managed containers & stale lease files whose owner process has exited."""
    be = backend or detect_podman_backend()
    active_dir = sandbox_state_dir() / "active"
    reaped_leases: list[str] = []
    reaped_containers: list[str] = []
    live_container_names: set[str] = set()

    if active_dir.is_dir():
        for lease_file in sorted(active_dir.glob("*.json")):
            try:
                data = json.loads(lease_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                with contextlib.suppress(OSError):
                    lease_file.unlink()
                reaped_leases.append(lease_file.name)
                continue
            owner_pid = int(data.get("owner_pid") or 0)
            cname = str(data.get("container_name") or "")
            if _pid_is_alive(owner_pid):
                if cname:
                    live_container_names.add(cname)
                continue
            if cname:
                graceful_stop_container(be, cname, grace_s=grace_s, remove=True)
                reaped_containers.append(cname)
            with contextlib.suppress(OSError):
                lease_file.unlink()
            reaped_leases.append(lease_file.name)

    # Also reap any managed containers not backed by a live owner lease
    for c in list_managed_containers(be, include_stopped=True):
        names = c.get("Names") or []
        cname = str(names[0] if isinstance(names, list) and names else c.get("Id", ""))
        if cname and cname not in live_container_names:
            graceful_stop_container(be, cname, grace_s=grace_s, remove=True)
            if cname not in reaped_containers:
                reaped_containers.append(cname)

    return {
        "ok": True,
        "reaped_containers": reaped_containers,
        "reaped_leases": reaped_leases,
        "live_containers": sorted(live_container_names),
    }


def build_sandbox_image(
    *,
    backend: PodmanBackend | None = None,
    image: str = DEFAULT_IMAGE,
    containerfile: Path | None = None,
    no_cache: bool = False,
) -> dict[str, Any]:
    """Build the standalone `localhost/tanukura-sandbox:latest` rootless Podman image."""
    be = backend or detect_podman_backend()
    cf = (containerfile or default_containerfile_path()).resolve()
    if not cf.is_file():
        raise FileNotFoundError(f"Containerfile not found: {cf}")
    ctx_dir = cf.parent

    cf_arg = to_wsl_path(cf) if be.mode == "wsl" else str(cf)
    ctx_arg = to_wsl_path(ctx_dir) if be.mode == "wsl" else str(ctx_dir)

    args = ["build", "-t", image, "-f", cf_arg]
    if no_cache:
        args.append("--no-cache")
    args.append(ctx_arg)

    t0 = time.monotonic()
    proc = subprocess.run(
        be.cmd(*args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1200,
        check=False,
    )
    elapsed_s = time.monotonic() - t0
    return {
        "ok": proc.returncode == 0,
        "image": image,
        "elapsed_s": round(elapsed_s, 2),
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout[-2000:],
        "stderr_tail": proc.stderr[-2000:],
    }


def run_sandbox(
    command: Sequence[str],
    *,
    backend: PodmanBackend | None = None,
    image: str = DEFAULT_IMAGE,
    mounts: Sequence[str] = (),
    env: dict[str, str] | None = None,
    workdir: str = "/workspace",
    label: str = "run",
    timeout_s: float = 300.0,
    grace_s: int = DEFAULT_GRACE_S,
    memory: str = DEFAULT_MEMORY,
    pids_limit: int = DEFAULT_PIDS_LIMIT,
    use_cache_volumes: bool = True,
    network: str = "default",
) -> SandboxRunResult:
    """Run a command inside a durable rootless Podman sandbox with guaranteed graceful shutdown."""
    if not command:
        raise ValueError("Sandbox command must not be empty.")
    be = backend or detect_podman_backend()
    run_id = uuid.uuid4().hex[:10]
    safe_label = re.sub(r"[^a-zA-Z0-9_-]+", "-", label).strip("-").lower()[:24] or "run"
    cname = f"tanukura-sbx-{safe_label}-{os.getpid()}-{run_id}"

    active_dir = sandbox_state_dir() / "active"
    lease_path = active_dir / f"{run_id}.json"
    lease_payload = {
        "run_id": run_id,
        "container_name": cname,
        "image": image,
        "label": safe_label,
        "owner_pid": os.getpid(),
        "started_at": datetime.now(UTC).isoformat(),
        "grace_s": grace_s,
        "command": list(command),
        "backend": be.to_dict(),
    }
    _atomic_write_json(lease_path, lease_payload)

    podman_args: list[str] = [
        "run",
        "--rm",
        "--name",
        cname,
        "--label",
        MANAGED_LABEL,
        "--label",
        f"tanukura.run_id={run_id}",
        "--label",
        f"tanukura.owner_pid={os.getpid()}",
        "--stop-signal",
        "SIGTERM",
        "--stop-timeout",
        str(max(1, grace_s)),
        "--memory",
        memory,
        "--pids-limit",
        str(pids_limit),
        "-w",
        workdir,
    ]
    if network and network != "default":
        podman_args.extend(["--network", network])

    merged_env = dict(_TELEMETRY_OFF_ENV)
    if env:
        merged_env.update(env)
    for k, v in sorted(merged_env.items()):
        podman_args.extend(["-e", f"{k}={v}"])

    if use_cache_volumes:
        for vol_name, cont_path in CACHE_VOLUMES:
            podman_args.extend(["-v", f"{vol_name}:{cont_path}"])

    for m in mounts:
        podman_args.extend(["-v", _format_mount_spec(m, be)])

    podman_args.append(image)
    podman_args.extend(list(command))

    state = {"interrupted": False, "graceful_shutdown": False, "stopped": False}
    prev_handlers: dict[int, Any] = {}

    def _cleanup_container() -> None:
        if state["stopped"]:
            return
        state["stopped"] = True
        with contextlib.suppress(Exception):
            graceful_stop_container(be, cname, grace_s=grace_s, remove=True)
            state["graceful_shutdown"] = True
        with contextlib.suppress(OSError):
            if lease_path.exists():
                lease_path.unlink()

    def _on_signal(signum: int, _frame: Any) -> None:
        del signum
        state["interrupted"] = True
        _cleanup_container()
        raise KeyboardInterrupt("Sandbox interrupted; graceful SIGTERM stop issued.")

    atexit.register(_cleanup_container)
    sig_list = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        sig_list.append(signal.SIGBREAK)  # type: ignore[attr-defined]
    for sig in sig_list:
        with contextlib.suppress(ValueError, OSError):
            prev_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)

    t0 = time.monotonic()
    timed_out = False
    stdout_txt = ""
    stderr_txt = ""
    returncode = 1

    try:
        proc = subprocess.Popen(
            be.cmd(*podman_args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            stdout_txt, stderr_txt = proc.communicate(timeout=timeout_s)
            returncode = int(proc.returncode or 0)
            state["stopped"] = True
        except subprocess.TimeoutExpired:
            timed_out = True
            _cleanup_container()
            with contextlib.suppress(Exception):
                stdout_txt, stderr_txt = proc.communicate(timeout=max(5, grace_s + 5))
            returncode = 124
        except KeyboardInterrupt:
            state["interrupted"] = True
            _cleanup_container()
            with contextlib.suppress(Exception):
                stdout_txt, stderr_txt = proc.communicate(timeout=5)
            returncode = 130
    finally:
        for sig, prev in prev_handlers.items():
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, prev)
        atexit.unregister(_cleanup_container)
        if not state["stopped"]:
            _cleanup_container()
        with contextlib.suppress(OSError):
            if lease_path.exists():
                lease_path.unlink()

    elapsed_s = time.monotonic() - t0
    result = SandboxRunResult(
        run_id=run_id,
        container_name=cname,
        image=image,
        returncode=returncode,
        timed_out=timed_out,
        interrupted=bool(state["interrupted"]),
        graceful_shutdown=bool(state["graceful_shutdown"] or returncode == 0),
        elapsed_s=elapsed_s,
        stdout=stdout_txt,
        stderr=stderr_txt,
    )
    with contextlib.suppress(OSError):
        _atomic_write_json(
            sandbox_state_dir() / "last_run.json",
            {
                **result.to_dict(),
                "stdout": stdout_txt[-4000:],
                "stderr": stderr_txt[-4000:],
                "finished_at": datetime.now(UTC).isoformat(),
            },
        )
    return result


IMRE_BIN_IN_SANDBOX = "/cache/cargo/imre-target/release/imre"
IMRE_BIN_CACHE_DIR = "/cache/cargo/imre-bin-cache"
DEFAULT_IMRE_REPO = Path(os.environ.get("TANUKURA_IMRE_REPO", r"F:\REPOS\imre"))


def _encode_bash_script(script: str) -> list[str]:
    """Wrap a bash script in base64 transport so Windows/WSL quoting and CRLF never mangle it."""
    import base64

    clean = script.replace("\r\n", "\n")
    b64 = base64.b64encode(clean.encode("utf-8")).decode("ascii")
    return ["bash", "-lc", f"echo {b64} | base64 -d | bash"]


def run_imre_algo(
    *,
    script_path: str | Path | None = None,
    code: str = "",
    script_args: Sequence[str] = (),
    mode: str = "run",  # "run" | "benchmark" | "build"
    imre_repo: str | Path | None = None,
    mounts: Sequence[str] = (),
    env: dict[str, str] | None = None,
    timeout_s: float = 300.0,
    memory: str = DEFAULT_MEMORY,
    image: str = DEFAULT_IMAGE,
) -> dict[str, Any]:
    """AOT-compile and execute a typed Python algorithm with `imre` (`F:\\REPOS\\imre`) inside `/sandbox`.

    - Uses the cached release binary at `/cache/cargo/imre-target/release/imre` (auto-building once from
      `imre_repo` if not cached yet).
    - Content-addresses compiled native `-O3` executables in `/cache/cargo/imre-bin-cache/<sha256>`
      so repeat executions skip compilation and run native machine code immediately.
    - Supports `mode="run"`, `mode="benchmark"` (CPython 3 vs Imre `-O3`), and `mode="build"`.
    """
    import hashlib
    import shlex

    eff_mode = (mode or "run").strip().lower()
    if eff_mode not in ("run", "benchmark", "build"):
        return {"ok": False, "error": f"Unsupported imre mode {mode!r}; expected 'run', 'benchmark', or 'build'."}

    eff_mounts = list(mounts)
    repo_p = Path(imre_repo).expanduser() if imre_repo else DEFAULT_IMRE_REPO
    if repo_p.is_dir():
        eff_mounts.append(f"{repo_p.resolve()}:/workspace/imre:ro")

    if script_path is not None and str(script_path).strip():
        sp = Path(script_path).expanduser().resolve()
        if not sp.is_file():
            return {"ok": False, "error": f"Python algorithm file not found: {sp}"}
        source_bytes = sp.read_bytes()
        eff_mounts.append(f"{sp.parent}:/workspace/input:ro")
        container_py = f"/workspace/input/{sp.name}"
        write_inline = ""
        stem = sp.stem
    elif (code or "").strip():
        norm_code = code.replace("\r\n", "\n")
        if not norm_code.endswith("\n"):
            norm_code += "\n"
        source_bytes = norm_code.encode("utf-8")
        import base64

        py_b64 = base64.b64encode(source_bytes).decode("ascii")
        container_py = "/tmp/imre_algo.py"
        write_inline = f"echo {py_b64} | base64 -d > {container_py}\n"
        stem = "imre_algo"
    else:
        return {"ok": False, "error": "Provide either `script_path` (host .py file) or `code` (inline typed Python)."}

    sha = hashlib.sha256(source_bytes).hexdigest()[:16]
    cached_bin = f"{IMRE_BIN_CACHE_DIR}/{stem}_{sha}"
    quoted_args = " ".join(shlex.quote(str(a)) for a in script_args)

    # Auto-build imre once if the persistent cargo cache doesn't contain it yet
    ensure_imre = (
        f'IMRE="{IMRE_BIN_IN_SANDBOX}"\n'
        'if [ ! -x "$IMRE" ]; then\n'
        '  if [ -d /workspace/imre ]; then\n'
        '    echo "[tanukura-sandbox] building imre release into /cache/cargo/imre-target..." >&2\n'
        '    (cd /workspace/imre && CARGO_TARGET_DIR=/cache/cargo/imre-target cargo build --workspace --release --locked) >&2\n'
        '  else\n'
        '    echo "imre binary not cached and /workspace/imre not mounted" >&2\n'
        '    exit 2\n'
        '  fi\n'
        'fi\n'
        f'mkdir -p "{IMRE_BIN_CACHE_DIR}"\n'
        f'if [ ! -x "{cached_bin}" ]; then\n'
        f'  "$IMRE" build "{container_py}" -o "{cached_bin}" >&2\n'
        '  CACHE_HIT=0\n'
        'else\n'
        '  CACHE_HIT=1\n'
        'fi\n'
    )

    if eff_mode == "build":
        tail = (
            f'echo "__IMRE_META__:{{\\"cache_hit\\":$CACHE_HIT,\\"binary\\":\\"{cached_bin}\\",\\"sha256_prefix\\":\\"{sha}\\"}}"\n'
            f'ls -lh "{cached_bin}"\n'
        )
    elif eff_mode == "benchmark":
        tail = (
            f't0=$(date +%s%3N); py_out=$(python3 "{container_py}" {quoted_args}); t1=$(date +%s%3N)\n'
            'py_ms=$((t1 - t0))\n'
            f't2=$(date +%s%3N); imre_out=$("{cached_bin}" {quoted_args}); t3=$(date +%s%3N)\n'
            'imre_ms=$((t3 - t2))\n'
            'echo "=== CPython 3 (${py_ms} ms) ==="\n'
            'printf "%s\\n" "$py_out"\n'
            'echo "=== Imre AOT -O3 (${imre_ms} ms) ==="\n'
            'printf "%s\\n" "$imre_out"\n'
            f'echo "__IMRE_META__:{{\\"cache_hit\\":$CACHE_HIT,\\"cpython_ms\\":$py_ms,\\"imre_ms\\":$imre_ms,\\"sha256_prefix\\":\\"{sha}\\"}}"\n'
        )
    else:
        tail = (
            f't0=$(date +%s%3N); "{cached_bin}" {quoted_args}; rc=$?; t1=$(date +%s%3N)\n'
            'imre_ms=$((t1 - t0))\n'
            f'echo "__IMRE_META__:{{\\"cache_hit\\":$CACHE_HIT,\\"imre_ms\\":$imre_ms,\\"sha256_prefix\\":\\"{sha}\\"}}" >&2\n'
            'exit $rc\n'
        )

    full_sh = f"set -euo pipefail\n{write_inline}{ensure_imre}{tail}"
    res = run_sandbox(
        _encode_bash_script(full_sh),
        image=image,
        mounts=eff_mounts,
        env=env,
        workdir="/tmp",
        label=f"imre-{eff_mode}",
        timeout_s=timeout_s,
        memory=memory,
    )

    meta: dict[str, Any] = {}
    clean_stdout_lines: list[str] = []
    for ln in (res.stdout or "").splitlines():
        if ln.startswith("__IMRE_META__:"):
            with contextlib.suppress(ValueError):
                meta.update(json.loads(ln.split(":", 1)[1]))
        else:
            clean_stdout_lines.append(ln)
    clean_stderr_lines: list[str] = []
    for ln in (res.stderr or "").splitlines():
        if ln.startswith("__IMRE_META__:"):
            with contextlib.suppress(ValueError):
                meta.update(json.loads(ln.split(":", 1)[1]))
        else:
            clean_stderr_lines.append(ln)

    out: dict[str, Any] = {
        "ok": res.returncode == 0,
        "mode": eff_mode,
        "returncode": res.returncode,
        "elapsed_s": round(res.elapsed_s, 3),
        "cache_hit": bool(meta.get("cache_hit")),
        "imre_ms": meta.get("imre_ms"),
        "cpython_ms": meta.get("cpython_ms"),
        "speedup": (
            round(float(meta["cpython_ms"]) / max(1.0, float(meta["imre_ms"])), 2)
            if (meta.get("cpython_ms") is not None and meta.get("imre_ms") is not None)
            else None
        ),
        "sha256_prefix": meta.get("sha256_prefix", sha),
        "stdout": "\n".join(clean_stdout_lines).strip(),
        "stderr": "\n".join(clean_stderr_lines).strip(),
    }
    return out


def doctor_report(
    *,
    image: str = DEFAULT_IMAGE,
) -> dict[str, Any]:
    """Return full health, backend, image, active containers, and lease report."""
    active_dir = sandbox_state_dir() / "active"
    leases = sorted(p.name for p in active_dir.glob("*.json")) if active_dir.is_dir() else []
    try:
        be = detect_podman_backend()
        has_img = image_exists(be, image)
        managed = list_managed_containers(be, include_stopped=True)
        return {
            "ok": True,
            "backend": be.to_dict(),
            "image": image,
            "image_ready": has_img,
            "containerfile": str(default_containerfile_path()),
            "managed_containers_count": len(managed),
            "managed_containers": managed,
            "active_leases": leases,
            "state_dir": str(sandbox_state_dir()),
        }
    except RuntimeError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "image": image,
            "image_ready": False,
            "active_leases": leases,
            "state_dir": str(sandbox_state_dir()),
        }
