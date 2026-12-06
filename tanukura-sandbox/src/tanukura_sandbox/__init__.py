"""Minimal standalone rootless Podman Linux `/sandbox` with durable leases and graceful shutdowns."""

from __future__ import annotations

from tanukura_sandbox.runner import (
    DEFAULT_GRACE_S,
    DEFAULT_IMAGE,
    MANAGED_LABEL,
    PodmanBackend,
    SandboxRunResult,
    build_sandbox_image,
    cleanup_orphans,
    detect_podman_backend,
    doctor_report,
    graceful_stop_container,
    list_managed_containers,
    run_sandbox,
    stop_all_managed,
    to_wsl_path,
)

__version__ = "0.1.0"

__all__ = [
    "DEFAULT_GRACE_S",
    "DEFAULT_IMAGE",
    "MANAGED_LABEL",
    "PodmanBackend",
    "SandboxRunResult",
    "__version__",
    "build_sandbox_image",
    "cleanup_orphans",
    "detect_podman_backend",
    "doctor_report",
    "graceful_stop_container",
    "list_managed_containers",
    "run_sandbox",
    "stop_all_managed",
    "to_wsl_path",
]
