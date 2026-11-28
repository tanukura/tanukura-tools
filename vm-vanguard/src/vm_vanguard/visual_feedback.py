"""Visual Fleet & Memory Topology Card PNG Renderer for Tanukura VM Vanguard (`vm-vanguard`).

Renders a high-contrast dark-zinc diagnostic sheet (`BinaryContent` PNG) displaying:
- Active vs. Stopped (0 MB RAM) microVMs across ephemeral and persistent lifecycles
- Host RAM allocated to running VMs vs. reclaimed/saved for local LLM models
- Apache-2.0 Single-Binary Kubernetes (`k3s` / `k0s`) node status & acquisition mode
- Cross-Bento Event Bus telemetry (`vm.*` <-> `cluster.busy`)
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def render_vm_fleet_card(
    report_data: dict[str, Any],
    *,
    title: str = "VM Vanguard Fleet & Model-RAM Topology",
    save_preview_path: str | Path | None = None,
    width: int = 960,
    height: int = 560,
) -> dict[str, Any]:
    """Render a dark-zinc Tanukura Bento visual diagnostic card PNG for VM Vanguard operations."""
    img = Image.new("RGBA", (width, height), (15, 15, 20, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    # Header bar
    draw.rectangle([0, 0, width, 58], fill=(24, 24, 32, 255))
    draw.rectangle([0, 56, width, 58], fill=(186, 47, 29, 255))  # Tanukura seal crimson accent
    draw.text((22, 14), f"TANUKURA · VM VANGUARD // {title.upper()}", fill=(244, 244, 246, 255), font=font)
    draw.text(
        (22, 34),
        "SmolvmCliBackend Universal Runtime · Ephemeral Agent Sandboxes · Persistent DB/Web/K3s/K0s VMs",
        fill=(161, 161, 170, 255),
        font=font,
    )

    # Extract summary fields from either a fleet overview, execution report, or memory budget
    vms = report_data.get("vms", [])
    if not vms and "vm_id" in report_data:
        vms = [report_data]
    budget = report_data.get("memory_budget") or report_data

    active_ram = int(budget.get("active_allocated_ram_mb", report_data.get("memory_allocated_mb", 0)) or 0)
    saved_ram = int(
        budget.get("saved_stopped_ram_mb", 0)
        or budget.get("reclaimed_ram_mb", 0)
        or report_data.get("memory_freed_mb", 0)
        or 0
    )
    running_cnt = int(budget.get("running_vm_count", sum(1 for v in vms if v.get("state") == "running")) or 0)
    stopped_cnt = int(budget.get("stopped_persistent_vm_count", sum(1 for v in vms if v.get("state") == "stopped")) or 0)

    # Top 3 KPI cards
    cards = [
        ("ACTIVE VM RAM", f"{active_ram} MiB", f"{running_cnt} running microVM(s)", (16, 185, 129, 255)),
        ("FREED FOR MODELS", f"{saved_ram} MiB", f"{stopped_cnt} stopped @ 0 MiB RAM", (14, 165, 233, 255)),
        ("ISOLATION BOUNDARY", "SmolVM Kernel", "10 MiB Output Cap · Zero Daemon", (168, 85, 247, 255)),
    ]
    card_w = (width - 64) // 3
    for idx, (label, big_val, sub_val, color) in enumerate(cards):
        x0 = 20 + idx * (card_w + 12)
        y0 = 74
        draw.rounded_rectangle([x0, y0, x0 + card_w, y0 + 86], radius=8, fill=(28, 28, 38, 255), outline=color, width=2)
        draw.text((x0 + 14, y0 + 12), label, fill=(161, 161, 170, 255), font=font)
        draw.text((x0 + 14, y0 + 34), big_val, fill=color, font=font)
        draw.text((x0 + 14, y0 + 58), sub_val, fill=(212, 212, 216, 255), font=font)

    # Memory Allocation Bar
    bar_x0, bar_y0, bar_x1, bar_y1 = 20, 176, width - 20, 206
    draw.rounded_rectangle([bar_x0, bar_y0, bar_x1, bar_y1], radius=6, fill=(32, 32, 44, 255), outline=(63, 63, 70, 255))
    total_cap = max(active_ram + saved_ram, 2048)
    act_w = int(((bar_x1 - bar_x0) * min(active_ram, total_cap)) / total_cap)
    sav_w = int(((bar_x1 - bar_x0) * min(saved_ram, total_cap - min(active_ram, total_cap))) / total_cap)
    if act_w > 0:
        draw.rounded_rectangle([bar_x0, bar_y0, bar_x0 + act_w, bar_y1], radius=6, fill=(16, 185, 129, 220))
    if sav_w > 0:
        draw.rounded_rectangle([bar_x0 + act_w, bar_y0, bar_x0 + act_w + sav_w, bar_y1], radius=6, fill=(14, 165, 233, 200))
    draw.text(
        (bar_x0 + 12, bar_y0 + 9),
        f"RAM Bar: {active_ram} MiB Active VMs (Emerald) | {saved_ram} MiB Reclaimed/Saved on Disk for Local LLM Models (Cyan)",
        fill=(250, 250, 252, 255),
        font=font,
    )

    # VM Fleet Table
    table_y = 224
    draw.text((22, table_y), "MANAGED MICROVMS (EPHEMERAL & NAMED PERSISTENT)", fill=(228, 228, 231, 255), font=font)
    row_y = table_y + 24

    if not vms:
        draw.rounded_rectangle(
            [20, row_y, width - 20, row_y + 68],
            radius=8,
            fill=(24, 24, 34, 255),
            outline=(63, 63, 70, 255),
        )
        draw.text(
            (36, row_y + 26),
            "No persistent VMs currently active — 100% of host RAM is free for local LLM models.",
            fill=(161, 161, 170, 255),
            font=font,
        )
        row_y += 80
    else:
        for vm in vms[:5]:
            vm_id = str(vm.get("vm_id", "unknown"))
            lifecycle = str(vm.get("lifecycle", "persistent")).upper()
            archetype = str(vm.get("archetype", "agent_sandbox"))
            state = str(vm.get("state", vm.get("state_after", "stopped"))).upper()
            image = str(vm.get("image", "python:3.13-alpine"))
            res = vm.get("resources") or {}
            mem_mb = res.get("memory_mb", vm.get("memory_allocated_mb", 512))
            owner = str(vm.get("owner_bento", "vm-vanguard"))

            state_color = (16, 185, 129, 255) if state == "RUNNING" else (14, 165, 233, 255)
            if state == "DESTROYED":
                state_color = (244, 63, 94, 255)

            draw.rounded_rectangle(
                [20, row_y, width - 20, row_y + 46],
                radius=6,
                fill=(26, 26, 36, 255),
                outline=(52, 52, 66, 255),
            )
            draw.rectangle([20, row_y, 28, row_y + 46], fill=state_color)
            draw.text(
                (38, row_y + 8),
                f"{vm_id}  [{lifecycle}]  archetype={archetype}  owner={owner}",
                fill=(244, 244, 246, 255),
                font=font,
            )
            ram_note = f"{mem_mb} MiB active" if state == "RUNNING" else f"0 MiB active ({mem_mb} MiB disk-saved)"
            draw.text(
                (38, row_y + 26),
                f"state={state}  |  image={image}  |  RAM={ram_note}",
                fill=state_color,
                font=font,
            )
            row_y += 54

    # Footer: Bento Mesh & Apache-2.0 Single-Binary K8s status
    footer_y = height - 48
    draw.rectangle([0, footer_y, width, height], fill=(22, 22, 30, 255))
    draw.text(
        (22, footer_y + 16),
        "Bento Mesh: :8775 <-> bento-hub (:8760) · model-mapper (:8761) · pr-proctor (:8765) · stream-steward (:8770) | CNCF K3s/K0s (Apache-2.0)",
        fill=(161, 161, 170, 255),
        font=font,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    saved_path_str: str | None = None
    if save_preview_path:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        saved_path_str = str(out_p.resolve())

    return {
        "width": width,
        "height": height,
        "byte_size": len(png_bytes),
        "preview_path": saved_path_str,
        "png_bytes": png_bytes,
    }
