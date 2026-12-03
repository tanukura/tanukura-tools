"""Zero-dependency Safetensors header inspector (reads first 8-byte len + JSON metadata/tensor keys)."""

from __future__ import annotations

import json
import struct
from pathlib import Path

from pydantic import BaseModel

MAX_SAFETENSORS_HEADER_BYTES = 16 * 1024 * 1024  # 16MB safety cap


class SafetensorsHeaderInfo(BaseModel):
    valid: bool = False
    kind: str = ""  # diffusion_model | checkpoint | lora | vae | text_encoder | controlnet | llm | unknown
    suggested_category: str = ""
    comfy_folder: str = ""  # diffusion_models | checkpoints | loras | vae | text_encoders | controlnet
    dominant_dtype: str = ""  # BF16 | FP16 | FP32 | FP8 | INT8 | FP4
    tensor_count: int = 0
    metadata_arch: str = ""


def inspect_safetensors_header(file_path: Path) -> SafetensorsHeaderInfo:
    """Read ONLY the JSON header of a .safetensors file (<1ms) to classify diffusion/encoder/LoRA/VAE/checkpoint."""
    if not file_path.is_file() or file_path.suffix.lower() != ".safetensors":
        return SafetensorsHeaderInfo(valid=False)
    try:
        with file_path.open("rb") as f:
            len_bytes = f.read(8)
            if len(len_bytes) < 8:
                return SafetensorsHeaderInfo(valid=False)
            header_len = struct.unpack("<Q", len_bytes)[0]
            if header_len == 0 or header_len > MAX_SAFETENSORS_HEADER_BYTES:
                return SafetensorsHeaderInfo(valid=False)
            raw = f.read(header_len)
        header = json.loads(raw.decode("utf-8", errors="ignore"))
        if not isinstance(header, dict):
            return SafetensorsHeaderInfo(valid=False)
    except Exception:
        return SafetensorsHeaderInfo(valid=False)

    meta = header.get("__metadata__") if isinstance(header.get("__metadata__"), dict) else {}
    keys = [k for k in header.keys() if k != "__metadata__"]
    if not keys:
        return SafetensorsHeaderInfo(valid=False)

    # Compute dominant dtype by tensor count (skipping tiny 1D bias/norm/scale tensors when possible)
    dtype_counts: dict[str, int] = {}
    for k in keys[:500]:
        info = header.get(k)
        if not isinstance(info, dict):
            continue
        dt = str(info.get("dtype") or "").upper()
        if dt:
            dtype_counts[dt] = dtype_counts.get(dt, 0) + 1
    dom_raw = max(dtype_counts.items(), key=lambda kv: kv[1])[0] if dtype_counts else ""
    dtype_map = {
        "BF16": "BF16",
        "F16": "FP16",
        "F32": "FP32",
        "F8_E4M3": "FP8",
        "F8_E5M2": "FP8",
        "I8": "INT8",
        "U8": "FP4",
        "I4": "INT4",
    }
    dom_dtype = dtype_map.get(dom_raw, "")

    sample_keys = keys[:400]
    joined = "\n".join(sample_keys).lower()
    meta_str = json.dumps(meta).lower()
    meta_arch = str(meta.get("modelspec.architecture") or meta.get("ss_base_model_version") or "")

    # 1. LoRA / Adapter detection
    if any(tok in joined for tok in ("lora_down", "lora_up", "lora_a.", "lora_b.", "lora_unet_", "lora_te_", ".hada_w1_a", ".lokr_w1")):
        return SafetensorsHeaderInfo(
            valid=True,
            kind="lora",
            suggested_category="loras",
            comfy_folder="loras",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    # 2. ControlNet detection
    if "control_model." in joined or "input_hint_block." in joined or "controlnet_" in joined:
        return SafetensorsHeaderInfo(
            valid=True,
            kind="controlnet",
            suggested_category="controlnet",
            comfy_folder="controlnet",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    # 3. Full bundled Checkpoint (Diffusion + VAE + Text Encoder inside one file)
    has_diff_model = "model.diffusion_model." in joined
    has_vae = "first_stage_model." in joined or ("encoder.conv_in." in joined and "decoder.conv_out." in joined)
    has_cond = "conditioner." in joined or "cond_stage_model." in joined
    if has_diff_model and (has_vae or has_cond):
        cat = "diffusion_sdxl"
        if "sd-v1" in meta_arch.lower() or "sd15" in meta_arch.lower():
            cat = "diffusion_sd15"
        return SafetensorsHeaderInfo(
            valid=True,
            kind="checkpoint",
            suggested_category=cat,
            comfy_folder="checkpoints",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    # 4. Standalone VAE
    if has_vae and not has_diff_model and "transformer_blocks." not in joined and "double_blocks." not in joined:
        return SafetensorsHeaderInfo(
            valid=True,
            kind="vae",
            suggested_category="vae",
            comfy_folder="vae",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    # 5. Standalone Diffusion Model (DiT / UNet / Flux / Z-Image / Anima / Wan / Hunyuan / MiniMax / SD3 / Cosmos)
    dit_markers = (
        "double_blocks.",
        "single_blocks.",
        "joint_blocks.",
        "transformer_blocks.",
        "img_in.",
        "txt_in.",
        "cap_embedder.",
        "x_embedder.",
        "t_embedder.",
        "patch_embedding.",
        "time_embedding.",
        "time_in.",
        "final_layer.",
        "ada_ln",
        "context_embedder.",
        "noise_refiner.",
        "context_refiner.",
        "diffusion_model.",
        "model.diffusion_model.",
        "down_blocks.",
        "up_blocks.",
        "mid_block.",
    )
    if any(m in joined for m in dit_markers):
        name_low = file_path.name.lower()
        if "flux" in name_low or "double_blocks." in joined:
            cat = "diffusion_flux"
        elif any(v in name_low for v in ("wan", "hunyuan", "ltx", "mochi", "cogvideo", "svd", "video")):
            cat = "diffusion_video"
        else:
            cat = "diffusion_models"
        return SafetensorsHeaderInfo(
            valid=True,
            kind="diffusion_model",
            suggested_category=cat,
            comfy_folder="diffusion_models",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    # 6. Text Encoder / CLIP / T5 / Standalone LLM-as-Text-Encoder (e.g. qwen_3_4b.safetensors, t5xxl, clip_l)
    if (
        "text_model.encoder." in joined
        or ("encoder.block." in joined and "shared.weight" in joined)
        or ("model.layers." in joined and "model.embed_tokens." in joined)
        or "transformer.text_model." in joined
    ):
        # Single-file safetensors with model.layers + embed_tokens (no config.json) in diffusion setups is typically a ComfyUI text encoder!
        return SafetensorsHeaderInfo(
            valid=True,
            kind="text_encoder",
            suggested_category="encoders",
            comfy_folder="text_encoders",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    # Check __metadata__ hints if tensor keys were unusual
    if "diffusion" in meta_str or "unet" in meta_str or "flux" in meta_str:
        return SafetensorsHeaderInfo(
            valid=True,
            kind="diffusion_model",
            suggested_category="diffusion_models",
            comfy_folder="diffusion_models",
            dominant_dtype=dom_dtype,
            tensor_count=len(keys),
            metadata_arch=meta_arch,
        )

    return SafetensorsHeaderInfo(
        valid=True,
        kind="unknown",
        suggested_category="",
        comfy_folder="",
        dominant_dtype=dom_dtype,
        tensor_count=len(keys),
        metadata_arch=meta_arch,
    )
