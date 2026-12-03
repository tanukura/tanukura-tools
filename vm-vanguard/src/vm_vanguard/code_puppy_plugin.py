"""Code Puppy & `pydantic-ai` Plugin, Workspace Capability, and Universal Constructor (`bento.vm_vanguard`) for VM Vanguard."""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from vm_vanguard.bento_bridge import VmVanguardBentoBridge
from vm_vanguard.contracts import (
    SingleBinaryK8sSpec,
    VmResourcePolicy,
    VmSpec,
)
from vm_vanguard.manager import VmVanguardManager, build_preset_vm_spec
from vm_vanguard.ontology import (
    VM_STANDARDS_REGISTRY,
    BinaryAcquisitionMode,
    K8sDistribution,
    VmExecutionTarget,
    VmLifecycleClass,
    VmPowerState,
    VmWorkloadArchetype,
    get_standard_spec,
    list_standards,
)
from vm_vanguard.visual_feedback import render_vm_fleet_card

TOOL_NAMES: tuple[str, ...] = (
    "vm_run_ephemeral",
    "vm_provision_persistent",
    "vm_exec_persistent",
    "vm_lifecycle_control",
    "vm_bootstrap_k8s",
    "vm_reclaim_model_ram",
    "vm_ontology_and_standards",
)

AGENT_SYSTEM_PROMPT = (
    "You have access to VM Vanguard (`vm_*` tools and `bento.vm_vanguard`), Tanukura's hardware-isolated "
    "SmolVM microVM orchestrator and Pydantic AI `SmolvmCliBackend` runtime. Use `vm_run_ephemeral` for "
    "short-lived untrusted code/PR execution (auto-destroyed on exit), `vm_provision_persistent` and "
    "`vm_exec_persistent` for named reboot-surviving durable DBs, web services, or Apache-2.0 CNCF "
    "single-binary Kubernetes (`k3s` / `k0s` via release download or source compilation), and "
    "`vm_reclaim_model_ram` to stop background VMs so they drop to 0 MB RAM and free memory for local LLM models."
)

_DEFAULT_MANAGER: VmVanguardManager | None = None


def get_default_manager() -> VmVanguardManager:
    """Return the singleton `VmVanguardManager` wired to the fail-open Tanukura Bento Event Bus."""
    global _DEFAULT_MANAGER
    if _DEFAULT_MANAGER is None:
        mgr = VmVanguardManager()
        VmVanguardBentoBridge(mgr)
        _DEFAULT_MANAGER = mgr
    return _DEFAULT_MANAGER


def _to_json_safe(value: Any) -> Any:
    """Normalize any tool return payload into pure JSON-safe primitives for Pydantic & pydantic-ai contract stability."""
    try:
        from pydantic_core import to_jsonable_python

        return to_jsonable_python(value, fallback=str)
    except Exception:  # noqa: BLE001
        if isinstance(value, dict):
            return {str(k): _to_json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_to_json_safe(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if hasattr(value, "model_dump"):
            return _to_json_safe(value.model_dump(mode="json"))
        return value


def _build_tool_error(tool_name: str, exc: BaseException) -> dict[str, Any]:
    """Build a contract-stable, LLM-actionable error response so pydantic-ai never aborts the agent turn."""
    msg = str(exc).strip() or type(exc).__name__
    return {
        "ok": False,
        "success": False,
        "valid": False,
        "tool": tool_name,
        "error_type": type(exc).__name__,
        "error": msg,
        "hint": "Check VM name/ID, lifecycle action, or resource parameters, then retry.",
    }


def _attach_visual_card(
    report_dict: dict[str, Any],
    *,
    title: str,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Optionally render a VM Fleet & Model-RAM Topology PNG and wrap with `pydantic_ai.ToolReturn`."""
    safe_report = _to_json_safe(report_dict)
    if not render_card and not save_preview_path:
        return safe_report
    card = render_vm_fleet_card(
        safe_report,
        title=title,
        save_preview_path=save_preview_path,
    )
    png_bytes = card.pop("png_bytes")
    enriched = dict(safe_report)
    enriched["visual_fleet_card"] = _to_json_safe(card)
    try:
        from pydantic_ai import BinaryContent, ToolReturn

        light_meta = {
            k: enriched[k]
            for k in ("ok", "vm_id", "state", "exit_code", "reclaimed_ram_mb")
            if k in enriched
        }
        return ToolReturn(
            return_value=enriched,
            content=[BinaryContent(data=png_bytes, media_type="image/png")],
            metadata=light_meta,
        )
    except ImportError:
        return enriched


# ---------------------------------------------------------------------------
# 7 Core Agent Tools
# ---------------------------------------------------------------------------


def vm_run_ephemeral(
    command: str,
    image: str = "python:3.13-alpine",
    cpus: int | float = 1,
    memory_mb: int | float = 512,
    allow_internet_access: bool = False,
    working_dir: str = "/workspace",
    timeout: float = 120.0,
    owner_bento: str = "code-puppy",
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Boot an ephemeral `pydantic-ai-<32hex>` microVM, run an untrusted command in isolation, and destroy the VM on exit."""
    try:
        mgr = get_default_manager()
        rep = mgr.run_ephemeral_sync(
            command,
            image=image,
            cpus=max(1, int(round(float(cpus or 1)))),
            memory_mb=max(64, int(round(float(memory_mb or 512)))),
            allow_internet_access=allow_internet_access,
            working_dir=working_dir,
            timeout=float(timeout or 120.0),
            owner_bento=owner_bento,
        )
        return _attach_visual_card(
            rep.model_dump(),
            title="Ephemeral MicroVM Execution",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_run_ephemeral", exc)


def vm_provision_persistent(
    name: str,
    archetype: str = "durable_db",
    image: str = "postgres:16-alpine",
    cpus: int | float = 1,
    memory_mb: int | float = 512,
    disk_gb: int | float = 16,
    allow_internet_access: bool = True,
    auto_stop_on_cluster_busy: bool = True,
    preset: str = "",
    start_immediately: bool = True,
    owner_bento: str = "vm-vanguard",
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Provision a named persistent microVM (`tanukura-vm-<slug>`) for a durable DB, web service, or single-binary K8s node that survives reboots."""
    try:
        mgr = get_default_manager()
        if preset.strip():
            spec = build_preset_vm_spec(preset, name=name, owner_bento=owner_bento)
        else:
            arch = VmWorkloadArchetype(archetype.strip().lower())
            spec = VmSpec(
                name=name,
                lifecycle=VmLifecycleClass.PERSISTENT,
                archetype=arch,
                image=image,
                resources=VmResourcePolicy(
                    cpus=max(1, int(round(float(cpus or 1)))),
                    memory_mb=max(64, int(round(float(memory_mb or 512)))),
                    disk_gb=max(1, int(round(float(disk_gb or 16)))),
                    allow_internet_access=allow_internet_access,
                    auto_stop_on_cluster_busy=auto_stop_on_cluster_busy,
                ),
                owner_bento=owner_bento,
            )
        rec = mgr.provision_persistent_vm_sync(spec, start_immediately=start_immediately)
        return _attach_visual_card(
            rec.model_dump(),
            title=f"Persistent MicroVM {rec.vm_id}",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_provision_persistent", exc)


def vm_exec_persistent(
    vm_id_or_name: str,
    command: str,
    timeout: float = 120.0,
    stop_after: bool = False,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Execute a command inside a named persistent microVM (auto-starting its virtual disk if stopped, optionally stopping after to free RAM)."""
    try:
        mgr = get_default_manager()
        rep = mgr.exec_in_vm_sync(
            vm_id_or_name,
            command,
            timeout=float(timeout or 120.0),
            stop_after=stop_after,
        )
        return _attach_visual_card(
            rep.model_dump(),
            title=f"Persistent Exec in {rep.vm_id}",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_exec_persistent", exc)


def vm_lifecycle_control(
    action: str = "list",
    vm_id_or_name: str = "",
    force_persistent: bool = False,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """List, start, stop (flushes disk & drops RAM to 0 MB), or destroy a microVM managed by VM Vanguard."""
    try:
        mgr = get_default_manager()
        act = action.strip().lower()
        if act == "list":
            vms = [v.model_dump() for v in mgr.store.list_vms(include_destroyed=False)]
            budget = mgr.get_memory_budget().model_dump()
            payload = {"vms": vms, "memory_budget": budget}
        elif act == "start":
            payload = mgr.start_vm_sync(vm_id_or_name).model_dump()
        elif act == "stop":
            payload = mgr.stop_vm_sync(vm_id_or_name).model_dump()
        elif act == "destroy":
            payload = mgr.destroy_vm_sync(vm_id_or_name, force_persistent=force_persistent)
        else:
            raise ValueError(f"Unknown vm_lifecycle_control action {action!r}; expected list, start, stop, or destroy.")
        return _attach_visual_card(
            payload,
            title=f"VM Lifecycle ({act.upper()})",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_lifecycle_control", exc)


def vm_bootstrap_k8s(
    vm_id_or_name: str,
    distro: str = "k3s",
    acquisition_mode: str = "download_release",
    version: str = "v1.31.4+k3s1",
    source_repo_url: str = "",
    expected_sha256: str = "",
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Bootstrap a 100% open-source Apache-2.0 single-binary Kubernetes node (`k3s` or `k0s`) inside a persistent VM via release download or source build."""
    try:
        mgr = get_default_manager()
        k_distro = K8sDistribution(distro.strip().lower())
        k_mode = BinaryAcquisitionMode(acquisition_mode.strip().lower())
        default_repo = (
            "https://github.com/k0sproject/k0s.git"
            if k_distro == K8sDistribution.K0S
            else "https://github.com/k3s-io/k3s.git"
        )
        spec = SingleBinaryK8sSpec(
            distro=k_distro,
            version=version,
            acquisition_mode=k_mode,
            source_repo_url=source_repo_url or default_repo,
            expected_sha256=expected_sha256,
        )
        res = mgr.bootstrap_single_binary_k8s_sync(vm_id_or_name, k8s_spec=spec)
        return _attach_visual_card(
            res,
            title=f"Apache-2.0 {k_distro.value.upper()} Bootstrap ({k_mode.value})",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_bootstrap_k8s", exc)


def vm_reclaim_model_ram(
    reason: str = "model_load_request",
    only_auto_yieldable: bool = True,
    render_card: bool = False,
    save_preview_path: str | None = None,
) -> Any:
    """Stop running VMs (flushing their disks cleanly to host storage) to reclaim host RAM for local LLM models."""
    try:
        mgr = get_default_manager()
        rep = mgr.reclaim_memory_for_models_sync(reason=reason, only_auto_yieldable=only_auto_yieldable)
        return _attach_visual_card(
            rep.model_dump(),
            title="Model-RAM Reclamation Report",
            render_card=render_card,
            save_preview_path=save_preview_path,
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_reclaim_model_ram", exc)


def vm_ontology_and_standards(standard_id: str | None = None) -> dict[str, Any]:
    """Query the VM Vanguard ontology (lifecycles, archetypes, Apache-2.0 K8s distros) and governing virtualization/OCI/Pydantic-AI standards."""
    try:
        if standard_id:
            spec = get_standard_spec(standard_id)
            if spec is None:
                return {
                    "found": False,
                    "error": f"Unknown standard {standard_id!r}.",
                    "available_standards": sorted(VM_STANDARDS_REGISTRY.keys()),
                }
            return _to_json_safe({"found": True, "standard": spec.to_dict()})
        return _to_json_safe(
            {
                "ontology": {
                    "lifecycles": [e.value for e in VmLifecycleClass],
                    "archetypes": [e.value for e in VmWorkloadArchetype],
                    "power_states": [e.value for e in VmPowerState],
                    "execution_targets": [e.value for e in VmExecutionTarget],
                    "k8s_distributions": [e.value for e in K8sDistribution],
                    "binary_acquisition_modes": [e.value for e in BinaryAcquisitionMode],
                },
                "standards_count": len(VM_STANDARDS_REGISTRY),
                "standards": list_standards(),
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_ontology_and_standards", exc)


TOOL_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "vm_run_ephemeral": vm_run_ephemeral,
    "vm_provision_persistent": vm_provision_persistent,
    "vm_exec_persistent": vm_exec_persistent,
    "vm_lifecycle_control": vm_lifecycle_control,
    "vm_bootstrap_k8s": vm_bootstrap_k8s,
    "vm_reclaim_model_ram": vm_reclaim_model_ram,
    "vm_ontology_and_standards": vm_ontology_and_standards,
}


class _FallbackFunctionToolset:
    """Fallback FunctionToolset when `pydantic_ai` is not installed in the current environment."""

    def __init__(self, *, id: str = "vm_vanguard") -> None:
        self.id = id
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool_plain(
        self,
        *,
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        del metadata

        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            t_name = name or fn.__name__
            self.tools[t_name] = fn
            return fn

        return _decorator


def register_tools_on_target(target: Any) -> dict[str, Callable[..., Any]]:
    """Register all 7 VM Vanguard tools on a `pydantic_ai.Agent` or `FunctionToolset`."""
    registered: dict[str, Callable[..., Any]] = {}
    for name, fn in TOOL_FUNCTIONS.items():
        if name != "vm_ontology_and_standards":
            decorated = target.tool_plain(name=name, metadata={"code_mode_native": True})(fn)
        else:
            decorated = target.tool_plain(name=name)(fn)
        registered[name] = decorated
    return registered


def get_toolset() -> Any:
    """Return a `pydantic_ai.toolsets.FunctionToolset(id='vm_vanguard')` pre-loaded with all 7 VM Vanguard tools."""
    try:
        from pydantic_ai.toolsets import FunctionToolset

        ft: Any = FunctionToolset(id="vm_vanguard")
    except ImportError:
        ft = _FallbackFunctionToolset(id="vm_vanguard")
    register_tools_on_target(ft)
    return ft


# ---------------------------------------------------------------------------
# Slash Command Handler (`/vm`)
# ---------------------------------------------------------------------------


def handle_vm_command(args: Sequence[str]) -> str:
    """Handle `/vm [ontology|list|ephemeral|provision|start|stop|exec|k8s|reclaim]` slash command."""
    if not args:
        return (
            "VM Vanguard MicroVM & SmolvmCliBackend Commands:\n"
            "  /vm ontology [standard_id]        Show VM ontology & governing OCI/SmolVM/CNCF/Pydantic-AI standards\n"
            "  /vm list                          List managed persistent VMs and active vs. saved model RAM\n"
            "  /vm ephemeral <cmd>               Run an untrusted command in an ephemeral microVM (auto-destroyed)\n"
            "  /vm provision <preset> [name]     Provision a persistent VM ('postgres', 'web-service', 'k3s', 'k0s')\n"
            "  /vm start <name>                  Start a persistent VM from its saved virtual disk\n"
            "  /vm stop <name>                   Flush disk & stop a persistent VM (drops host RAM to 0 MB)\n"
            "  /vm exec <name> <cmd>             Execute a command inside a persistent VM\n"
            "  /vm k8s <name> [k3s|k0s] [mode]   Bootstrap Apache-2.0 single-binary K8s (download_release | build_from_source)\n"
            "  /vm reclaim                       Stop yieldable VMs to free maximum RAM for local LLM models"
        )
    sub = args[0].lower()
    if sub in ("ontology", "standards"):
        std_id = args[1] if len(args) > 1 else None
        return json.dumps(vm_ontology_and_standards(std_id), indent=2)
    if sub == "list":
        return json.dumps(vm_lifecycle_control("list"), indent=2)
    if sub == "ephemeral" and len(args) >= 2:
        return json.dumps(vm_run_ephemeral(" ".join(args[1:])), indent=2)
    if sub == "provision" and len(args) >= 2:
        preset = args[1]
        name = args[2] if len(args) >= 3 else preset
        return json.dumps(vm_provision_persistent(name=name, preset=preset), indent=2)
    if sub == "start" and len(args) >= 2:
        return json.dumps(vm_lifecycle_control("start", args[1]), indent=2)
    if sub == "stop" and len(args) >= 2:
        return json.dumps(vm_lifecycle_control("stop", args[1]), indent=2)
    if sub == "exec" and len(args) >= 3:
        return json.dumps(vm_exec_persistent(args[1], " ".join(args[2:])), indent=2)
    if sub == "k8s" and len(args) >= 2:
        distro = args[2] if len(args) >= 3 else "k3s"
        mode = args[3] if len(args) >= 4 else "download_release"
        return json.dumps(vm_bootstrap_k8s(args[1], distro=distro, acquisition_mode=mode), indent=2)
    if sub == "reclaim":
        return json.dumps(vm_reclaim_model_ram(), indent=2)
    return "Invalid `/vm` arguments. Run `/vm` for usage."


# ---------------------------------------------------------------------------
# Code Puppy 0.0.x Compatibility Callbacks
# ---------------------------------------------------------------------------


def register_legacy_callbacks() -> bool:
    """Register VM Vanguard tools and `/vm` command with `code_puppy.callbacks`."""
    try:
        from code_puppy.callbacks import register_callback
    except ImportError:
        return False

    def _register_tools() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for name, fn in TOOL_FUNCTIONS.items():
            is_native = name != "vm_ontology_and_standards"

            def _bind(t_name: str, t_fn: Callable[..., Any], native: bool) -> Callable[[Any], Any]:
                def _reg(target: Any) -> Any:
                    if native:
                        return target.tool_plain(name=t_name, metadata={"code_mode_native": True})(t_fn)
                    return target.tool_plain(name=t_name)(t_fn)

                return _reg

            items.append({"name": name, "register_func": _bind(name, fn, is_native)})
        return items

    def _register_agent_tools(agent_name: str | None = None) -> list[str]:
        del agent_name
        return list(TOOL_NAMES)

    def _load_prompt() -> str:
        return AGENT_SYSTEM_PROMPT

    def _custom_help() -> list[tuple[str, str]]:
        return [
            (
                "vm",
                "狸 SmolVM microVM orchestrator: ephemeral sandboxes, persistent VMs, K3s/K0s & model-RAM reclaim",
            )
        ]

    def _emit_info(text: str) -> None:
        try:
            from code_puppy import messaging

            emit = getattr(messaging, "emit_info", None)
            if callable(emit):
                emit(text)
                return
        except Exception:
            pass
        print(text)

    def _custom_command(command: str, name: str) -> bool | None:
        if name != "vm":
            return None
        try:
            tokens = shlex.split(command) if command.strip() else []
        except ValueError as exc:
            _emit_info(f"Invalid command quoting: {exc}")
            return True
        rest = tokens[1:] if tokens and tokens[0].lstrip("/") == name else tokens
        _emit_info(handle_vm_command(rest))
        return True

    register_callback("register_tools", _register_tools)
    register_callback("register_agent_tools", _register_agent_tools)
    register_callback("load_prompt", _load_prompt)
    register_callback("custom_command_help", _custom_help)
    register_callback("custom_command", _custom_command)
    return True


# ---------------------------------------------------------------------------
# Universal Constructor (UC) Installer (`vm_vanguard.py` in `bento` namespace)
# ---------------------------------------------------------------------------


def install_into_code_puppy(
    target_dir: str | Path | None = None,
    *,
    also_install_plugin_bridge: bool = False,
) -> dict[str, Any]:
    """Generate and install the `vm_vanguard.py` Universal Constructor tool (`bento.vm_vanguard`)."""
    pkg_dir = Path(__file__).resolve().parent
    repo_src = str(pkg_dir.parent)
    workspace_root = pkg_dir.parent.parent.parent
    venv_site = str(workspace_root / ".venv" / "Lib" / "site-packages")

    if target_dir is not None:
        bento_tools_dir = Path(target_dir)
    else:
        bento_tools_dir = Path.home() / ".code_puppy" / "tools" / "bento"

    bento_tools_dir.mkdir(parents=True, exist_ok=True)

    uc_source = f'''from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

TOOL_META = {{
    "name": "vm_vanguard",
    "namespace": "bento",
    "description": (
        "Tanukura Bento microVM orchestrator & Pydantic AI SmolvmCliBackend runtime: run untrusted code in "
        "ephemeral microVMs (auto-destroyed on exit), manage named persistent reboot-surviving VMs for durable "
        "DBs, web services, and Apache-2.0 single-binary Kubernetes (K3s / K0s via release binary or source "
        "build), and reclaim VM RAM for local LLM models."
    ),
    "enabled": True,
    "version": "0.1.0",
    "author": "tanukura",
    "created_at": "2026-11-26T00:00:00",
}}

_VMV_SRC = {repo_src!r}
_VMV_SITE = {venv_site!r}
if _VMV_SRC not in sys.path and Path(_VMV_SRC).exists():
    sys.path.insert(0, _VMV_SRC)
if _VMV_SITE not in sys.path and Path(_VMV_SITE).exists():
    sys.path.append(_VMV_SITE)


def vm_vanguard(
    action: str = "ontology",
    name: str = "",
    command: str = "",
    preset: str = "",
    archetype: str = "durable_db",
    image: str = "python:3.13-alpine",
    cpus: int = 1,
    memory_mb: int = 512,
    allow_internet_access: bool = False,
    k8s_distro: str = "k3s",
    k8s_acquisition_mode: str = "download_release",
    force_persistent: bool = False,
    card_output_path: str = "",
) -> dict[str, Any]:
    """Run any VM Vanguard microVM orchestration, K8s bootstrap, or model-RAM reclamation action.

    Args:
        action: One of "ontology", "list", "ephemeral", "provision", "exec", "start", "stop", "destroy", "k8s", "reclaim".
        name: Persistent VM name/slug (e.g. 'postgres', 'web-service', 'k3s-cluster') or standard ID for 'ontology'.
        command: Shell/argv command to run inside an ephemeral or persistent microVM.
        preset: Optional preset for 'provision' ('postgres', 'web-service', 'k3s', 'k0s').
        archetype: Workload archetype ('agent_sandbox', 'durable_db', 'web_service', 'single_binary_k8s').
        image: OCI image to boot (e.g. 'python:3.13-alpine', 'postgres:16-alpine', 'alpine:3.20').
        cpus: Guest vCPUs.
        memory_mb: Guest RAM ceiling in MiB while running (0 MiB when stopped).
        allow_internet_access: Enable outbound network egress ('--net').
        k8s_distro: Single-binary Apache-2.0 Kubernetes distribution ('k3s' or 'k0s').
        k8s_acquisition_mode: 'download_release' (with SHA-256 verification) or 'build_from_source' (git clone + make).
        force_persistent: Required True to permanently destroy a named persistent VM and its virtual disk.
        card_output_path: Optional PNG path to render a visual VM Fleet & Model-RAM Topology Card.
    """
    from vm_vanguard.code_puppy_plugin import (
        _build_tool_error,
        _to_json_safe,
        vm_bootstrap_k8s,
        vm_exec_persistent,
        vm_lifecycle_control,
        vm_ontology_and_standards,
        vm_provision_persistent,
        vm_reclaim_model_ram,
        vm_run_ephemeral,
    )
    from vm_vanguard.visual_feedback import render_vm_fleet_card

    try:
        act = action.strip().lower()
        result: dict[str, Any]
        if act in ("ontology", "standards"):
            return vm_ontology_and_standards(name or None)
        elif act == "list":
            result = vm_lifecycle_control("list")
        elif act == "ephemeral":
            result = vm_run_ephemeral(
                command or "echo hello-from-ephemeral-smolvm",
                image=image,
                cpus=cpus,
                memory_mb=memory_mb,
                allow_internet_access=allow_internet_access,
            )
        elif act == "provision":
            result = vm_provision_persistent(
                name=name or preset or "default",
                archetype=archetype,
                image=image,
                cpus=cpus,
                memory_mb=memory_mb,
                allow_internet_access=allow_internet_access or bool(preset),
                preset=preset,
            )
        elif act == "exec":
            result = vm_exec_persistent(name, command)
        elif act in ("start", "stop", "destroy"):
            result = vm_lifecycle_control(act, name, force_persistent=force_persistent)
        elif act == "k8s":
            result = vm_bootstrap_k8s(
                name or "k3s-cluster",
                distro=k8s_distro,
                acquisition_mode=k8s_acquisition_mode,
            )
        elif act == "reclaim":
            result = vm_reclaim_model_ram()
        else:
            return {{"ok": False, "error": f"Unknown vm_vanguard action {{action!r}}"}}

        if card_output_path and isinstance(result, dict) and result.get("ok") is not False:
            card = render_vm_fleet_card(result, title=f"VM Vanguard {{act.upper()}}", save_preview_path=card_output_path)
            card.pop("png_bytes", None)
            result["visual_fleet_card"] = _to_json_safe(card)
        return _to_json_safe(result)
    except Exception as exc:  # noqa: BLE001
        return _build_tool_error("vm_vanguard", exc)
'''

    written_files: list[str] = []
    dest_file = bento_tools_dir / "vm_vanguard.py"
    dest_file.write_text(uc_source, encoding="utf-8")
    written_files.append(str(dest_file.resolve()))

    if target_dir is None:
        uc_bento_dir = Path.home() / ".code_puppy" / "plugins" / "universal_constructor" / "bento"
        uc_bento_dir.mkdir(parents=True, exist_ok=True)
        mirror_file = uc_bento_dir / "vm_vanguard.py"
        mirror_file.write_text(uc_source, encoding="utf-8")
        written_files.append(str(mirror_file.resolve()))

    plugin_dir_str: str | None = None
    if also_install_plugin_bridge and target_dir is None:
        plugin_dir = Path.home() / ".code_puppy" / "plugins" / "vm_vanguard"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / "__init__.py").write_text('"""VM Vanguard Code Puppy Plugin."""\n', encoding="utf-8")
        (plugin_dir / "register_callbacks.py").write_text(
            '"""Auto-generated Code Puppy plugin bridge for VM Vanguard."""\n'
            f"import sys\nif {repo_src!r} not in sys.path:\n    sys.path.insert(0, {repo_src!r})\n"
            "from vm_vanguard.code_puppy_plugin import register_legacy_callbacks\nregister_legacy_callbacks()\n",
            encoding="utf-8",
        )
        plugin_dir_str = str(plugin_dir.resolve())

    return {
        "installed": True,
        "tool_name": "vm_vanguard",
        "namespace": "bento",
        "bento_tools_dir": str(bento_tools_dir.resolve()),
        "uc_tools_installed": written_files,
        "plugin_bridge_dir": plugin_dir_str,
    }
