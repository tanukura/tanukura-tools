"""Universal `SmolvmCliBackend` microVM runtime for Tanukura VM Vanguard (`vm-vanguard`).

Compliant with `pydantic_ai.workspaces.WorkspaceBackend` & `SupportsCommands` and
`pydantic_ai_harness._smolvm_cli.SmolvmCliBackend`, extended to manage BOTH:
1. Ephemeral microVMs (`pydantic-ai-<32hex>`) for untrusted agent execution (auto-deleted on exit).
2. Named persistent microVMs (`tanukura-vm-<slug>`) for durable DBs, web services, and single-binary
   Kubernetes (`k3s` / `k0s`) that flush their disk on `stop()` (consuming 0 MB RAM) and survive host reboots.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import shlex
import subprocess
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING, Any

import anyio
from anyio import open_process
from pydantic import TypeAdapter, ValidationError
from typing_extensions import TypedDict

from vm_vanguard.contracts import (
    EPHEMERAL_NAME_PREFIX,
    EPHEMERAL_NAME_RE,
    PERSISTENT_NAME_PREFIX,
    CommandResultContract,
    WorkspaceRefContract,
    is_valid_vm_id,
    make_ephemeral_vm_id,
    normalize_persistent_vm_id,
)
from vm_vanguard.ontology import VmExecutionTarget, VmLifecycleClass, VmPowerState

if TYPE_CHECKING:
    from anyio.abc import ByteReceiveStream, ByteSendStream

logger = logging.getLogger("vm_vanguard.runtime")

# Seamless inheritance from `pydantic_ai.workspaces` when installed in the environment:
try:
    from pydantic_ai.workspaces import (
        CommandResult,
        SupportsCommands,
        WorkspaceBackend,
        WorkspaceError,
        WorkspaceOutputLimitError,
        WorkspaceRef,
        WorkspaceTimeoutError,
        WorkspaceUnavailableError,
    )

    PYDANTIC_AI_WORKSPACES_AVAILABLE = True
except ImportError:
    PYDANTIC_AI_WORKSPACES_AVAILABLE = False

    class WorkspaceError(RuntimeError):  # type: ignore[no-redef]
        """Base error raised by a workspace backend."""

    class WorkspaceUnavailableError(WorkspaceError):  # type: ignore[no-redef]
        """Raised when a workspace VM or hypervisor is unavailable."""

    class WorkspaceTimeoutError(WorkspaceError):  # type: ignore[no-redef]
        """Raised when a command in the workspace exceeds its timeout."""

    class WorkspaceOutputLimitError(WorkspaceError):  # type: ignore[no-redef]
        """Raised when command stdout+stderr exceeds the 10 MiB limit."""

        def __init__(self, message: str, *, limit: int = 0, stdout: str = "", stderr: str = "") -> None:
            super().__init__(message)
            self.limit = limit
            self.stdout = stdout
            self.stderr = stderr

    class WorkspaceBackend:  # type: ignore[no-redef]
        """Fallback protocol base when `pydantic_ai.workspaces` is not installed."""

    class SupportsCommands:  # type: ignore[no-redef]
        """Fallback command capability base."""

    CommandResult = CommandResultContract  # type: ignore[misc, assignment]
    WorkspaceRef = WorkspaceRefContract  # type: ignore[misc, assignment]


NAME_PREFIX = EPHEMERAL_NAME_PREFIX
NAME = EPHEMERAL_NAME_RE

_SETUP_TIMEOUT = 60.0
_ENGINE_TIMEOUT_GRACE = 5.0
_MAX_OUTPUT_BYTES = 10 * 1024 * 1024
_OUTPUT_PREVIEW_BYTES = 64 * 1024

_HOST_UNAVAILABLE = frozenset(
    {"UNSUPPORTED_PLATFORM", "RUNTIME_NOT_INSTALLED", "KVM_UNAVAILABLE", "HYPERVISOR_UNAVAILABLE"}
)
_STARTABLE = frozenset({"stopped", "created", "paused"})

# Closes stdin before exec so interactive prompts in non-interactive commands terminate cleanly:
EXEC_SCRIPT = 'exec </dev/null "$@"'


class _Failure(TypedDict):
    code: str
    message: str


class _Report(TypedDict):
    error: _Failure


class _Machine(TypedDict):
    name: str
    state: str


class _Listing(TypedDict):
    machines: list[_Machine]


_REPORT = TypeAdapter(_Report)
_LISTING = TypeAdapter(list[_Machine] | _Listing)


def check_name(name: str, *, allow_persistent: bool = True) -> None:
    """Validate that `name` is a sanctioned VM Vanguard ephemeral or persistent VM name."""
    if EPHEMERAL_NAME_RE.fullmatch(name) is not None:
        return
    if allow_persistent and is_valid_vm_id(name):
        return
    raise ValueError(
        f"SmolvmCliBackend only operates on VMs named '{EPHEMERAL_NAME_PREFIX}<32hex>' "
        f"or '{PERSISTENT_NAME_PREFIX}<slug>', got {name!r}."
    )


def find_cli() -> str | None:
    """Locate `smolvm` in an absolute `PATH` directory (never the current working directory on Windows)."""
    extensions = [".exe", ".com"] if sys.platform == "win32" else [""]
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if os.path.isabs(directory):
            for extension in extensions:
                candidate = os.path.join(directory, "smolvm" + extension)
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    return candidate
    return None


def find_wsl_cli(wsl_distro: str = "Ubuntu") -> bool:
    """Return True if WSL2 is available with `smolvm` installed inside `wsl_distro`."""
    if sys.platform != "win32":
        return False
    try:
        res = subprocess.run(
            ["wsl", "-d", wsl_distro, "--", "sh", "-c", "command -v smolvm >/dev/null 2>&1"],
            capture_output=True,
            timeout=4.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def detect_execution_target(*, prefer_simulator: bool = False, wsl_distro: str = "Ubuntu") -> VmExecutionTarget:
    """Detect the optimal available `smolvm` execution target on this machine."""
    if prefer_simulator or os.environ.get("VM_VANGUARD_SIMULATOR", "").strip() == "1":
        return VmExecutionTarget.DRY_RUN_SIMULATOR
    if find_cli() is not None:
        return VmExecutionTarget.NATIVE_CLI
    if find_wsl_cli(wsl_distro=wsl_distro):
        return VmExecutionTarget.WSL2_KVM
    return VmExecutionTarget.DRY_RUN_SIMULATOR


class _SimulatedVmRegistry:
    """Deterministic in-memory + Virtual FS microVM simulator for tests, CI, and dry-run contract verification."""

    def __init__(self) -> None:
        self.machines: dict[str, dict[str, Any]] = {}
        self.filesystems: dict[str, dict[str, bytes]] = {}

    def reset(self) -> None:
        self.machines.clear()
        self.filesystems.clear()

    def execute_cli(self, action: str, args: tuple[str, ...], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        cmd = ["smolvm", "machine", action, "--error-format", "json", *args]
        name = ""
        workdir = "/workspace"
        image = "alpine:3.20"
        net = False
        i = 0
        while i < len(args):
            tok = args[i]
            if tok == "--name" and i + 1 < len(args):
                name = args[i + 1]
                i += 2
            elif tok == "--workdir" and i + 1 < len(args):
                workdir = args[i + 1]
                i += 2
            elif tok == "--image" and i + 1 < len(args):
                image = args[i + 1]
                i += 2
            elif tok == "--net":
                net = True
                i += 1
            else:
                i += 1

        if action == "ls":
            listing = [{"name": m["name"], "state": m["state"]} for m in self.machines.values()]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(listing).encode(), b"")

        if action == "create":
            self.machines[name] = {
                "name": name,
                "state": "created",
                "image": image,
                "net": net,
            }
            self.filesystems.setdefault(name, {})
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if action in ("start", "resume"):
            if name not in self.machines:
                err = json.dumps({"error": {"code": "NOT_FOUND", "message": f"Machine {name} not found"}}).encode()
                return subprocess.CompletedProcess(cmd, 1, b"", err)
            self.machines[name]["state"] = "running"
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if action == "pause":
            if name not in self.machines:
                err = json.dumps({"error": {"code": "NOT_FOUND", "message": f"Machine {name} not found"}}).encode()
                return subprocess.CompletedProcess(cmd, 1, b"", err)
            self.machines[name]["state"] = "paused"
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if action == "stop":
            if name in self.machines:
                self.machines[name]["state"] = "stopped"
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if action == "delete":
            if name not in self.machines:
                err = json.dumps({"error": {"code": "NOT_FOUND", "message": f"Machine {name} not found"}}).encode()
                return subprocess.CompletedProcess(cmd, 1, b"", err)
            self.machines.pop(name, None)
            self.filesystems.pop(name, None)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if action == "exec":
            if name not in self.machines:
                err = json.dumps({"error": {"code": "NOT_FOUND", "message": f"Machine {name} not found"}}).encode()
                return subprocess.CompletedProcess(cmd, 1, b"", err)
            if self.machines[name]["state"] != "running":
                err = json.dumps(
                    {"error": {"code": "INVALID_STATE", "message": f"Machine {name} is {self.machines[name]['state']}"}}
                ).encode()
                return subprocess.CompletedProcess(cmd, 1, b"", err)
            script_text = (stdin or b"").decode(errors="replace").strip()
            return self._simulate_guest_exec(cmd, name, workdir, script_text)

        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    def _simulate_guest_exec(
        self,
        cmd: list[str],
        name: str,
        workdir: str,
        script_text: str,
    ) -> subprocess.CompletedProcess[bytes]:
        fs = self.filesystems.setdefault(name, {})
        try:
            tokens = shlex.split(script_text)
        except ValueError:
            tokens = script_text.split()

        # Extract the inner argv after `'exec </dev/null "$@"' 'sh'`
        argv: list[str] = []
        env_map: dict[str, str] = {}
        if "sh" in tokens:
            idx = tokens.index("sh")
            argv = tokens[idx + 1 :]
            for tok in tokens[:idx]:
                if "=" in tok and not tok.startswith("-"):
                    k, v = tok.split("=", 1)
                    env_map[k] = v
        else:
            argv = tokens

        if not argv:
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if argv[:2] == ["mkdir", "-p"]:
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if argv[:2] == ["pwd", "-P"] or argv == ["pwd"]:
            return subprocess.CompletedProcess(cmd, 0, f"{workdir}\n".encode(), b"")

        # Handle base64 file helpers used by SmolvmCliBackend.write_bytes / read_bytes / exists / remove
        if len(argv) >= 3 and argv[0] in ("/bin/sh", "sh") and argv[1] == "-c":
            shell_body = argv[2]
        else:
            shell_body = " ".join(argv)

        if shell_body.startswith("__VMV_WRITE_B64__:"):
            _, rel_path, b64_payload = shell_body.split(":", 2)
            full_path = rel_path if rel_path.startswith("/") else f"{workdir.rstrip('/')}/{rel_path}"
            fs[full_path] = base64.b64decode(b64_payload.encode())
            return subprocess.CompletedProcess(cmd, 0, b"OK\n", b"")

        if shell_body.startswith("__VMV_READ_B64__:"):
            _, rel_path = shell_body.split(":", 1)
            full_path = rel_path if rel_path.startswith("/") else f"{workdir.rstrip('/')}/{rel_path}"
            if full_path not in fs:
                return subprocess.CompletedProcess(cmd, 2, b"", f"No such file: {full_path}\n".encode())
            return subprocess.CompletedProcess(cmd, 0, base64.b64encode(fs[full_path]), b"")

        if shell_body.startswith("__VMV_EXISTS__:"):
            _, rel_path = shell_body.split(":", 1)
            full_path = rel_path if rel_path.startswith("/") else f"{workdir.rstrip('/')}/{rel_path}"
            exists = full_path in fs or any(k.startswith(full_path.rstrip("/") + "/") for k in fs)
            return subprocess.CompletedProcess(cmd, 0 if exists else 1, b"", b"")

        if shell_body.startswith("__VMV_REMOVE__:"):
            _, rel_path = shell_body.split(":", 1)
            full_path = rel_path if rel_path.startswith("/") else f"{workdir.rstrip('/')}/{rel_path}"
            fs.pop(full_path, None)
            for k in [k for k in fs if k.startswith(full_path.rstrip("/") + "/")]:
                fs.pop(k, None)
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        if "k3s" in shell_body or "k0s" in shell_body:
            fs["/etc/rancher/k3s/k3s.yaml"] = b"apiVersion: v1\nkind: Config\nclusters:\n- name: tanukura-smolvm\n"
            return subprocess.CompletedProcess(
                cmd,
                0,
                b"[vm-vanguard] single-binary kubernetes node bootstrapped and ready\n",
                b"",
            )

        if argv[0] == "echo":
            expanded: list[str] = []
            for a in argv[1:]:
                if a.startswith("$") and a[1:] in env_map:
                    expanded.append(env_map[a[1:]])
                else:
                    expanded.append(a)
            return subprocess.CompletedProcess(cmd, 0, (" ".join(expanded) + "\n").encode(), b"")

        if argv[0] in ("python", "python3") and len(argv) >= 3 and argv[1] == "-c":
            try:
                res = subprocess.run(
                    [sys.executable, "-c", argv[2], *argv[3:]],
                    capture_output=True,
                    env={**os.environ, **env_map},
                    timeout=10.0,
                    check=False,
                )
                return subprocess.CompletedProcess(cmd, res.returncode, res.stdout, res.stderr)
            except Exception as exc:
                return subprocess.CompletedProcess(cmd, 1, b"", str(exc).encode())

        if argv[0] == "exit" and len(argv) >= 2 and argv[1].isdigit():
            return subprocess.CompletedProcess(cmd, int(argv[1]), b"", b"")

        return subprocess.CompletedProcess(
            cmd,
            0,
            f"[smolvm:{name}] executed: {' '.join(argv)}\n".encode(),
            b"",
        )


SIMULATOR = _SimulatedVmRegistry()


class SmolvmCliBackend(WorkspaceBackend, SupportsCommands):
    """A `smolvm` microVM on this machine, driven through the `smolvm` CLI, as a Pydantic AI `WorkspaceBackend`.

    Supports both:
    - Ephemeral VMs (`pydantic-ai-<32hex>`) for untrusted agent runs.
    - Persistent named VMs (`tanukura-vm-<slug>`) for durable DBs, web services, and single-binary K8s nodes.

    Building a `SmolvmCliBackend` does no I/O. The first operation boots a new persistent or ephemeral VM,
    or starts/resumes the existing VM named by `ref`. Calling `stop()` flushes the VM's virtual disk to
    host storage and frees 100% of its host RAM (0 MB).
    """

    def __init__(
        self,
        *,
        ref: Any | None = None,
        name: str | None = None,
        lifecycle: VmLifecycleClass = VmLifecycleClass.EPHEMERAL,
        image: str | None = "python:3.13-alpine",
        cpus: int = 1,
        memory_mb: int = 512,
        allow_internet_access: bool = False,
        working_dir: str = "/workspace",
        env: Mapping[str, str] | None = None,
        target: VmExecutionTarget | None = None,
        wsl_distro: str = "Ubuntu",
    ) -> None:
        if not working_dir.startswith("/"):
            raise ValueError(f"working_dir must be an absolute POSIX path inside the VM, got {working_dir!r}")

        resolved_ref: WorkspaceRefContract | None = None
        if ref is not None:
            resolved_ref = WorkspaceRefContract.from_any_ref(ref)
            check_name(resolved_ref.id, allow_persistent=True)
            if resolved_ref.id.startswith(PERSISTENT_NAME_PREFIX):
                lifecycle = VmLifecycleClass.PERSISTENT
        elif name:
            if lifecycle == VmLifecycleClass.PERSISTENT or name.startswith(PERSISTENT_NAME_PREFIX):
                lifecycle = VmLifecycleClass.PERSISTENT
                vm_id = normalize_persistent_vm_id(name)
            else:
                vm_id = name if EPHEMERAL_NAME_RE.fullmatch(name) else make_ephemeral_vm_id()
            resolved_ref = WorkspaceRefContract(provider="smol", id=vm_id)

        self._ref = resolved_ref
        self._lifecycle = lifecycle
        self._image = image
        self._cpus = cpus
        self._memory_mb = memory_mb
        self._network = allow_internet_access
        self._working_dir = working_dir
        self._env = {str(k): str(v) for k, v in (env or {}).items()}
        self._wsl_distro = wsl_distro
        self._target = target or detect_execution_target(wsl_distro=wsl_distro)
        self._lock = anyio.Lock()
        self._ready = False
        self._resolved_working_dir: str | None = None

    @property
    def ref(self) -> Any | None:
        """Identity of the VM (`WorkspaceRef(provider='smol', id=...)`), or `None` before one is created."""
        if self._ref is None:
            return None
        return self._ref.to_pydantic_ai_ref()

    @property
    def ref_contract(self) -> WorkspaceRefContract | None:
        """Typed Pydantic v2 `WorkspaceRefContract`."""
        return self._ref

    @property
    def lifecycle(self) -> VmLifecycleClass:
        return self._lifecycle

    @property
    def target(self) -> VmExecutionTarget:
        return self._target

    async def _vm(self) -> str:
        async with self._lock:
            if not self._ready:
                await self._boot()
                self._ready = True
        assert self._ref is not None
        return self._ref.id

    async def _boot(self) -> None:
        if (ref := self._ref) is None:
            vm_id = (
                make_ephemeral_vm_id()
                if self._lifecycle == VmLifecycleClass.EPHEMERAL
                else normalize_persistent_vm_id("default")
            )
            ref = self._ref = WorkspaceRefContract(provider="smol", id=vm_id)
            logger.info("Creating smol VM %s (lifecycle=%s, target=%s)", ref.id, self._lifecycle, self._target)
            options = [
                *(["--net"] if self._network else []),
                *(["--image", self._image] if self._image else []),
            ]
            try:
                await _check("create", "--name", ref.id, *options, target=self._target, wsl_distro=self._wsl_distro)
            except WorkspaceError:
                self._ref = None
                raise
            await _check("start", "--name", ref.id, target=self._target, wsl_distro=self._wsl_distro)
        else:
            state = await _state(ref.id, target=self._target, wsl_distro=self._wsl_distro)
            if state is None:
                if self._lifecycle == VmLifecycleClass.PERSISTENT:
                    logger.info("Provisioning named persistent smol VM %s (target=%s)", ref.id, self._target)
                    options = [
                        *(["--net"] if self._network else []),
                        *(["--image", self._image] if self._image else []),
                    ]
                    await _check("create", "--name", ref.id, *options, target=self._target, wsl_distro=self._wsl_distro)
                    await _check("start", "--name", ref.id, target=self._target, wsl_distro=self._wsl_distro)
                else:
                    raise WorkspaceUnavailableError(_gone_message(ref.id))
            elif state in _STARTABLE:
                await _check(
                    "resume" if state == "paused" else "start",
                    "--name",
                    ref.id,
                    target=self._target,
                    wsl_distro=self._wsl_distro,
                )
            elif state != "running":
                raise WorkspaceUnavailableError(f"The smol VM {ref.id!r} is {state}.")

        result = await self._exec(
            ref.id,
            ["mkdir", "-p", self._working_dir],
            env={},
            working_dir=None,
            timeout=_SETUP_TIMEOUT,
        )
        if result.exit_code != 0:
            raise WorkspaceError(
                f"Could not create working_dir {self._working_dir!r} in smol VM {ref.id}: {result.stderr}"
            )

    async def working_dir(self) -> str:
        """Return the canonical absolute directory commands start in inside the guest VM."""
        if self._resolved_working_dir is None:
            result = await self.run(["pwd", "-P"], timeout=_SETUP_TIMEOUT)
            printed = result.stdout.removesuffix("\n")
            if result.exit_code != 0 or not printed.startswith("/"):
                raise WorkspaceError(
                    "Could not determine the working directory of the smol VM: "
                    f"`pwd -P` exited {result.exit_code} and printed {result.stdout!r}."
                )
            self._resolved_working_dir = printed
        return self._resolved_working_dir

    async def run(
        self,
        command: str | Sequence[str],
        *,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Run a command inside the microVM, killing it on timeout, cancellation, or >10 MiB output."""
        if isinstance(command, str):
            argv = ["/bin/sh", "-c", command] if shell else shlex.split(command)
        else:
            argv = ["/bin/sh", "-c", " ".join(command)] if shell else [str(part) for part in command]
        if not argv:
            raise ValueError("command must not be empty")
        if timeout is not None and (timeout <= 0 or math.isnan(timeout) or math.isinf(timeout)):
            raise ValueError(f"timeout must be a positive finite number of seconds, got {timeout!r}")

        name = await self._vm()
        merged_env = {**self._env, **{str(k): str(v) for k, v in (env or {}).items()}}
        res = await self._exec(name, argv, env=merged_env, working_dir=self._working_dir, timeout=timeout)
        return res.to_pydantic_ai_result()

    async def start(self) -> str:
        """Ensure the VM is created and booted into `running` state."""
        return await self._vm()

    async def stop(self) -> None:
        """Flush guest filesystems (`sync`) and stop the VM so its disk persists and host RAM drops to 0 MB."""
        async with self._lock:
            if self._ref is not None:
                with suppress(Exception):
                    if self._ready:
                        await self._exec(self._ref.id, ["sync"], env={}, working_dir=None, timeout=10.0)
                result = await _cli(
                    "stop",
                    "--name",
                    self._ref.id,
                    target=self._target,
                    wsl_distro=self._wsl_distro,
                )
                if (
                    result.returncode != 0
                    and (await _state(self._ref.id, target=self._target, wsl_distro=self._wsl_distro) or "stopped")
                    not in _STARTABLE
                ):
                    raise _error("stop", result.stderr)
                self._ready = False

    async def pause(self) -> None:
        """Pause guest vCPUs."""
        async with self._lock:
            if self._ref is not None and self._ready:
                await _check("pause", "--name", self._ref.id, target=self._target, wsl_distro=self._wsl_distro)
                self._ready = False

    async def resume(self) -> None:
        """Resume a paused or stopped VM."""
        await self._vm()

    async def destroy(self, *, force_persistent: bool = False) -> None:
        """Delete the VM and its virtual disk."""
        if self._ref is None:
            return
        if self._lifecycle == VmLifecycleClass.PERSISTENT and not force_persistent:
            raise WorkspaceError(
                f"Refusing to destroy named persistent VM {self._ref.id!r} without force_persistent=True. "
                "Call stop() to free 100% of its RAM while keeping its virtual disk across reboots."
            )
        await delete_machine(
            self._ref.id,
            allow_persistent=force_persistent or self._lifecycle == VmLifecycleClass.EPHEMERAL,
            target=self._target,
            wsl_distro=self._wsl_distro,
        )
        self._ready = False

    async def state(self) -> VmPowerState:
        """Query the current power state of this VM from the hypervisor."""
        if self._ref is None:
            return VmPowerState.CREATED
        raw = await _state(self._ref.id, target=self._target, wsl_distro=self._wsl_distro)
        if raw is None:
            return VmPowerState.DESTROYED
        try:
            return VmPowerState(raw.lower())
        except ValueError:
            return VmPowerState.RUNNING if raw == "running" else VmPowerState.UNAVAILABLE

    # --- Workspace Filesystem Operations over `smolvm machine exec` ---

    async def write_bytes(self, path: str, content: bytes) -> None:
        """Write binary content to `path` inside the microVM."""
        b64 = base64.b64encode(content).decode("ascii")
        if self._target == VmExecutionTarget.DRY_RUN_SIMULATOR:
            cmd = f"__VMV_WRITE_B64__:{path}:{b64}"
        else:
            q_path = shlex.quote(path)
            cmd = f"mkdir -p $(dirname -- {q_path}) && printf '%s' {shlex.quote(b64)} | base64 -d > {q_path}"
        res = await self.run(["/bin/sh", "-c", cmd], timeout=30.0)
        if res.exit_code != 0:
            raise WorkspaceError(f"Failed to write {path!r} in VM: {res.stderr}")

    async def read_bytes(self, path: str) -> bytes:
        """Read binary content from `path` inside the microVM."""
        if self._target == VmExecutionTarget.DRY_RUN_SIMULATOR:
            cmd = f"__VMV_READ_B64__:{path}"
        else:
            cmd = f"base64 < {shlex.quote(path)}"
        res = await self.run(["/bin/sh", "-c", cmd], timeout=30.0)
        if res.exit_code != 0:
            raise FileNotFoundError(f"File {path!r} not found in VM: {res.stderr}")
        return base64.b64decode(res.stdout.strip().encode("ascii"))

    async def write_text(self, path: str, content: str, encoding: str = "utf-8") -> None:
        """Write text to `path` inside the microVM."""
        await self.write_bytes(path, content.encode(encoding))

    async def read_text(self, path: str, encoding: str = "utf-8") -> str:
        """Read text from `path` inside the microVM."""
        raw = await self.read_bytes(path)
        return raw.decode(encoding, errors="replace")

    async def exists(self, path: str) -> bool:
        """Return True if `path` exists inside the microVM."""
        if self._target == VmExecutionTarget.DRY_RUN_SIMULATOR:
            cmd = f"__VMV_EXISTS__:{path}"
        else:
            cmd = f"test -e {shlex.quote(path)}"
        res = await self.run(["/bin/sh", "-c", cmd], timeout=15.0)
        return res.exit_code == 0

    async def make_dir(self, path: str, *, parents: bool = True) -> None:
        """Create a directory inside the microVM."""
        flag = "-p" if parents else ""
        cmd = f"mkdir {flag} -- {shlex.quote(path)}".strip()
        res = await self.run(["/bin/sh", "-c", cmd], timeout=15.0)
        if res.exit_code != 0:
            raise WorkspaceError(f"Could not create directory {path!r}: {res.stderr}")

    async def remove(self, path: str, *, recursive: bool = True) -> None:
        """Remove a file or directory inside the microVM."""
        if self._target == VmExecutionTarget.DRY_RUN_SIMULATOR:
            cmd = f"__VMV_REMOVE__:{path}"
        else:
            flag = "-rf" if recursive else "-f"
            cmd = f"rm {flag} -- {shlex.quote(path)}"
        res = await self.run(["/bin/sh", "-c", cmd], timeout=15.0)
        if res.exit_code != 0:
            raise WorkspaceError(f"Could not remove {path!r}: {res.stderr}")

    async def _exec(
        self,
        name: str,
        argv: list[str],
        *,
        env: dict[str, str],
        working_dir: str | None,
        timeout: float | None,
    ) -> CommandResultContract:
        assignments = [f"{key}={value}" for key, value in env.items()]
        script = shlex.join(["exec", "env", "--", *assignments, "/bin/sh", "-c", EXEC_SCRIPT, "sh", *argv]) + "\n"
        options = ["--name", name, "--interactive"]
        if working_dir is not None:
            options += ["--workdir", working_dir]
        if timeout is not None:
            options += ["--timeout", f"{math.ceil((timeout + _ENGINE_TIMEOUT_GRACE) * 1000)}ms"]
        result: subprocess.CompletedProcess[bytes] | None = None
        with anyio.move_on_after(timeout):
            result = await _cli(
                "exec",
                *options,
                "--",
                "/bin/sh",
                "-s",
                stdin=script.encode(),
                target=self._target,
                wsl_distro=self._wsl_distro,
            )
        if result is None:
            raise WorkspaceTimeoutError(f"Command timed out after {timeout:g} seconds")
        if result.returncode != 0 and _failure(result.stderr) is not None:
            state = await _state(name, target=self._target, wsl_distro=self._wsl_distro)
            if state is None:
                raise WorkspaceUnavailableError(_gone_message(name))
            if state in _STARTABLE:
                self._ready = False
                raise WorkspaceError(f"The smol VM {name!r} was {state} before the command ended; run it again.")
            if state != "running":
                raise WorkspaceUnavailableError(f"The smol VM {name!r} is {state}.")
        return CommandResultContract(
            exit_code=result.returncode,
            stdout=result.stdout.decode(errors="replace"),
            stderr=result.stderr.decode(errors="replace"),
        )


@asynccontextmanager
async def ephemeral_vm_session(
    *,
    image: str = "python:3.13-alpine",
    cpus: int = 1,
    memory_mb: int = 512,
    allow_internet_access: bool = False,
    working_dir: str = "/workspace",
    env: Mapping[str, str] | None = None,
    target: VmExecutionTarget | None = None,
    wsl_distro: str = "Ubuntu",
) -> AsyncIterator[SmolvmCliBackend]:
    """Async context manager that boots an ephemeral `pydantic-ai-<32hex>` microVM and destroys it on exit."""
    backend = SmolvmCliBackend(
        lifecycle=VmLifecycleClass.EPHEMERAL,
        image=image,
        cpus=cpus,
        memory_mb=memory_mb,
        allow_internet_access=allow_internet_access,
        working_dir=working_dir,
        env=env,
        target=target,
        wsl_distro=wsl_distro,
    )
    try:
        await backend.start()
        yield backend
    finally:
        if backend.ref_contract is not None:
            with anyio.CancelScope(shield=True):
                await delete_machine(
                    backend.ref_contract.id,
                    allow_persistent=False,
                    target=backend.target,
                    wsl_distro=wsl_distro,
                )


async def delete_machine(
    name: str,
    *,
    allow_persistent: bool = False,
    target: VmExecutionTarget | None = None,
    wsl_distro: str = "Ubuntu",
) -> None:
    """Delete a VM `SmolvmCliBackend` created, and its disk; one already gone returns quietly."""
    check_name(name, allow_persistent=allow_persistent)
    resolved_target = target or detect_execution_target(wsl_distro=wsl_distro)
    result = await _cli("delete", "--name", name, "--force", target=resolved_target, wsl_distro=wsl_distro)
    if result.returncode != 0 and not _is_gone(result.stderr):
        raise _error("delete", result.stderr)


async def list_hypervisor_machines(
    *,
    target: VmExecutionTarget | None = None,
    wsl_distro: str = "Ubuntu",
) -> list[dict[str, str]]:
    """Return all machines currently reported by `smolvm machine ls --json`."""
    resolved_target = target or detect_execution_target(wsl_distro=wsl_distro)
    raw = await _check("ls", "--json", target=resolved_target, wsl_distro=wsl_distro)
    listing = _LISTING.validate_json(raw)
    machines = listing if isinstance(listing, list) else listing["machines"]
    return [{"name": m["name"], "state": m["state"]} for m in machines]


def _is_gone(stderr: bytes) -> bool:
    return (failure := _failure(stderr)) is not None and failure["code"] == "NOT_FOUND"


async def _cli(
    action: str,
    *args: str,
    stdin: bytes | None = None,
    target: VmExecutionTarget = VmExecutionTarget.NATIVE_CLI,
    wsl_distro: str = "Ubuntu",
) -> subprocess.CompletedProcess[bytes]:
    """Run `smolvm machine ACTION` on the selected execution target with a 10 MiB output cap."""
    if target == VmExecutionTarget.DRY_RUN_SIMULATOR:
        return SIMULATOR.execute_cli(action, args, stdin=stdin)

    if target == VmExecutionTarget.WSL2_KVM:
        command = ["wsl", "-d", wsl_distro, "--", "smolvm", "machine", action, "--error-format", "json", *args]
    else:
        if (path := await anyio.to_thread.run_sync(find_cli)) is None:
            raise WorkspaceUnavailableError(
                "smolvm was not found on PATH: install it from https://github.com/smol-machines/smolvm/releases."
            )
        command = [path, "machine", action, "--error-format", "json", *args]

    process = await open_process(command, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL)
    stdout: list[bytes] = []
    stderr: list[bytes] = []
    size = 0

    async def drain(stream: ByteReceiveStream | None, chunks: list[bytes]) -> None:
        nonlocal size
        assert stream is not None
        async for chunk in stream:
            if size <= _MAX_OUTPUT_BYTES:
                size += len(chunk)
                chunks.append(chunk)
                if size > _MAX_OUTPUT_BYTES:
                    process.kill()

    try:
        async with anyio.create_task_group() as tasks:
            if stdin is not None:
                tasks.start_soon(_feed, process.stdin, stdin)
            tasks.start_soon(drain, process.stdout, stdout)
            tasks.start_soon(drain, process.stderr, stderr)
        returncode = await process.wait()
    except BaseException:
        process.kill()
        with anyio.CancelScope(shield=True):
            await process.aclose()
        raise
    await process.aclose()
    if size > _MAX_OUTPUT_BYTES:
        raise WorkspaceOutputLimitError(
            "smol command output exceeded the 10 MiB limit; redirect it to a file and read part of it instead",
            limit=_MAX_OUTPUT_BYTES,
            stdout=b"".join(stdout)[:_OUTPUT_PREVIEW_BYTES].decode(errors="replace"),
            stderr=b"".join(stderr)[:_OUTPUT_PREVIEW_BYTES].decode(errors="replace"),
        )
    return subprocess.CompletedProcess(command, returncode, b"".join(stdout), b"".join(stderr))


async def _feed(stream: ByteSendStream | None, data: bytes) -> None:
    assert stream is not None
    with suppress(anyio.BrokenResourceError, anyio.ClosedResourceError, OSError):
        await stream.send(data)
        await stream.aclose()


async def _check(
    action: str,
    *args: str,
    target: VmExecutionTarget = VmExecutionTarget.NATIVE_CLI,
    wsl_distro: str = "Ubuntu",
) -> bytes:
    result = await _cli(action, *args, target=target, wsl_distro=wsl_distro)
    if result.returncode != 0:
        raise _error(action, result.stderr)
    return result.stdout


async def _state(
    name: str,
    *,
    target: VmExecutionTarget = VmExecutionTarget.NATIVE_CLI,
    wsl_distro: str = "Ubuntu",
) -> str | None:
    listing = _LISTING.validate_json(await _check("ls", "--json", target=target, wsl_distro=wsl_distro))
    machines = listing if isinstance(listing, list) else listing["machines"]
    return next((machine["state"] for machine in machines if machine["name"] == name), None)


def _failure(stderr: bytes) -> _Failure | None:
    last = stderr.rstrip().rpartition(b"\n")[2]
    try:
        return _REPORT.validate_json(last)["error"] if last else None
    except ValidationError:
        return None


def _error(action: str, stderr: bytes) -> WorkspaceError:
    failure = _failure(stderr) or _Failure(code="", message=stderr.decode(errors="replace").strip())
    if failure["code"] in _HOST_UNAVAILABLE:
        return WorkspaceUnavailableError(
            f'This host cannot run a local smol VM ({failure["code"]}): {failure["message"]}'
        )
    return WorkspaceError(f'smolvm machine {action} failed: {failure["message"]}')


def _gone_message(name: str) -> str:
    return f"The smol VM {name!r} no longer exists. Pass `workspace='new'` to start a fresh VM."
