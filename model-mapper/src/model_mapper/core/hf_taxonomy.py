"""Hugging Face Hub taxonomy definitions & local metadata extractors (README frontmatter, config.json, GGUF header)."""

from __future__ import annotations

import os
import re
import struct
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

# Complete Hugging Face Tasks taxonomy grouped by domain
HF_TASK_DOMAINS: dict[str, dict[str, Any]] = {
    "Multimodal": {
        "color": "amber",
        "tasks": [
            ("audio-text-to-text", "Audio-Text-to-Text"),
            ("image-text-to-text", "Image-Text-to-Text"),
            ("image-text-to-image", "Image-Text-to-Image"),
            ("image-text-to-video", "Image-Text-to-Video"),
            ("visual-question-answering", "Visual Question Answering"),
            ("document-question-answering", "Document Question Answering"),
            ("video-text-to-text", "Video-Text-to-Text"),
            ("visual-document-retrieval", "Visual Document Retrieval"),
            ("any-to-any", "Any-to-Any"),
        ],
    },
    "Computer Vision": {
        "color": "sky",
        "tasks": [
            ("text-to-image", "Text-to-Image"),
            ("image-to-image", "Image-to-Image"),
            ("image-to-video", "Image-to-Video"),
            ("text-to-video", "Text-to-Video"),
            ("video-to-video", "Video-to-Video"),
            ("image-to-text", "Image-to-Text"),
            ("depth-estimation", "Depth Estimation"),
            ("image-classification", "Image Classification"),
            ("object-detection", "Object Detection"),
            ("image-segmentation", "Image Segmentation"),
            ("unconditional-image-generation", "Unconditional Image Generation"),
            ("video-classification", "Video Classification"),
            ("zero-shot-image-classification", "Zero-Shot Image Classification"),
            ("mask-generation", "Mask Generation"),
            ("zero-shot-object-detection", "Zero-Shot Object Detection"),
            ("text-to-3d", "Text-to-3D"),
            ("image-to-3d", "Image-to-3D"),
            ("image-feature-extraction", "Image Feature Extraction"),
            ("keypoint-detection", "Keypoint Detection"),
        ],
    },
    "Natural Language Processing": {
        "color": "rose",
        "tasks": [
            ("text-generation", "Text Generation"),
            ("feature-extraction", "Feature Extraction"),
            ("sentence-similarity", "Sentence Similarity"),
            ("text-ranking", "Text Ranking"),
            ("text-classification", "Text Classification"),
            ("token-classification", "Token Classification"),
            ("question-answering", "Question Answering"),
            ("table-question-answering", "Table Question Answering"),
            ("zero-shot-classification", "Zero-Shot Classification"),
            ("translation", "Translation"),
            ("summarization", "Summarization"),
            ("fill-mask", "Fill-Mask"),
        ],
    },
    "Audio": {
        "color": "emerald",
        "tasks": [
            ("text-to-speech", "Text-to-Speech"),
            ("text-to-audio", "Text-to-Audio"),
            ("automatic-speech-recognition", "Automatic Speech Recognition"),
            ("audio-to-audio", "Audio-to-Audio"),
            ("audio-classification", "Audio Classification"),
            ("voice-activity-detection", "Voice Activity Detection"),
        ],
    },
    "Tabular": {
        "color": "indigo",
        "tasks": [
            ("tabular-classification", "Tabular Classification"),
            ("tabular-regression", "Tabular Regression"),
            ("time-series-forecasting", "Time Series Forecasting"),
        ],
    },
    "Reinforcement Learning": {
        "color": "yellow",
        "tasks": [
            ("reinforcement-learning", "Reinforcement Learning"),
            ("robotics", "Robotics"),
        ],
    },
    "Other": {
        "color": "violet",
        "tasks": [
            ("graph-ml", "Graph Machine Learning"),
        ],
    },
}

TASK_LOOKUP: dict[str, tuple[str, str]] = {}
for _dom, _info in HF_TASK_DOMAINS.items():
    for _slug, _label in _info["tasks"]:
        TASK_LOOKUP[_slug] = (_label, _dom)

HF_LIBRARIES: list[str] = [
    "Safetensors",
    "Transformers",
    "GGUF",
    "Diffusers",
    "PEFT",
    "PyTorch",
    "ONNX",
    "MLX",
    "sentence-transformers",
    "OpenCLIP",
    "timm",
    "llamafile",
    "OpenVINO",
    "Core ML",
    "TensorFlow",
    "JAX",
    "Keras",
    "Transformers.js",
    "ExecuTorch",
    "NeMo",
    "speechbrain",
    "pyannote.audio",
]

HF_MODEL_TREE: list[str] = [
    "Base",
    "Finetunes",
    "Quantizations",
    "Adapters",
    "Merges",
]

HF_MISC_TAGS: list[str] = [
    "Mixture of Experts",
    "4-bit precision",
    "8-bit precision",
    "custom_code",
    "Merge",
]

HF_LOCAL_APPS: list[str] = [
    "llama.cpp",
    "LM Studio",
    "Ollama",
    "vLLM",
    "SGLang",
    "ComfyUI",
    "SD WebUI (Forge / A1111)",
    "Jan",
    "Docker Model Runner",
    "MLX LM",
    "Unsloth Desktop",
]

ISO_LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "zh": "Chinese",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "ja": "Japanese",
    "ko": "Korean",
    "pt": "Portuguese",
    "it": "Italian",
    "ru": "Russian",
    "ar": "Arabic",
    "hi": "Hindi",
    "tr": "Turkish",
    "th": "Thai",
    "vi": "Vietnamese",
    "pl": "Polish",
    "nl": "Dutch",
    "id": "Indonesian",
    "sv": "Swedish",
    "uk": "Ukrainian",
    "fi": "Finnish",
    "ro": "Romanian",
    "cs": "Czech",
    "fa": "Persian",
    "bn": "Bengali",
    "da": "Danish",
    "el": "Greek",
    "he": "Hebrew",
    "hu": "Hungarian",
    "ta": "Tamil",
    "ms": "Malay",
    "multilingual": "Multilingual",
}

LIBRARY_NORMALIZE: dict[str, str] = {
    "transformers": "Transformers",
    "diffusers": "Diffusers",
    "peft": "PEFT",
    "gguf": "GGUF",
    "safetensors": "Safetensors",
    "pytorch": "PyTorch",
    "onnx": "ONNX",
    "mlx": "MLX",
    "sentence-transformers": "sentence-transformers",
    "open_clip": "OpenCLIP",
    "openclip": "OpenCLIP",
    "timm": "timm",
    "llamafile": "llamafile",
    "openvino": "OpenVINO",
    "coreml": "Core ML",
    "tensorflow": "TensorFlow",
    "jax": "JAX",
    "keras": "Keras",
    "transformers.js": "Transformers.js",
    "executorch": "ExecuTorch",
    "nemo": "NeMo",
    "speechbrain": "speechbrain",
    "pyannote-audio": "pyannote.audio",
    "pyannote.audio": "pyannote.audio",
}


class HFMetadata(BaseModel):
    task: str = "text-generation"
    task_label: str = "Text Generation"
    task_domain: str = "Natural Language Processing"
    libraries: list[str] = Field(default_factory=list)
    model_tree: str = "Base"  # Base | Finetunes | Quantizations | Adapters | Merges
    base_model: str = ""
    license: str = ""
    languages: list[str] = Field(default_factory=list)
    misc_tags: list[str] = Field(default_factory=list)
    compatible_apps: list[str] = Field(default_factory=list)


def get_taxonomy_catalog() -> dict[str, Any]:
    return {
        "task_domains": HF_TASK_DOMAINS,
        "libraries": HF_LIBRARIES,
        "model_tree": HF_MODEL_TREE,
        "misc_tags": HF_MISC_TAGS,
        "apps": HF_LOCAL_APPS,
        "languages": sorted(set(ISO_LANGUAGE_NAMES.values())),
    }


def parse_readme_frontmatter(dir_path: Path) -> dict[str, Any]:
    """Parse YAML frontmatter (--- ... ---) from a local Hugging Face README.md if present."""
    for fname in ("README.md", "readme.md", "MODEL_CARD.md"):
        p = dir_path / fname
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")[:32768]
            m = re.match(r"^\s*---\s*\r?\n(.*?)\r?\n---", text, re.DOTALL)
            if not m:
                return {}
            data = yaml.safe_load(m.group(1))
            if isinstance(data, dict):
                return data
        except Exception:
            return {}
    return {}


# GGUF metadata value type IDs (per ggml/gguf spec)
_GGUF_SCALAR_SIZES = {
    0: 1,  # UINT8
    1: 1,  # INT8
    2: 2,  # UINT16
    3: 2,  # INT16
    4: 4,  # UINT32
    5: 4,  # INT32
    6: 4,  # FLOAT32
    7: 1,  # BOOL
    10: 8,  # UINT64
    11: 8,  # INT64
    12: 8,  # FLOAT64
}


def parse_gguf_header(file_path: Path, max_kv: int = 96) -> dict[str, Any]:
    """Fast, pure-Python GGUF v2/v3 binary header reader (extracts general.* & expert_count)."""
    meta: dict[str, Any] = {}
    if not file_path.is_file() or file_path.suffix.lower() != ".gguf":
        return meta
    try:
        with file_path.open("rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return meta
            version = struct.unpack("<I", f.read(4))[0]
            if version not in (2, 3):
                return meta
            _tensor_count, kv_count = struct.unpack("<QQ", f.read(16))

            def read_str() -> str:
                ln = struct.unpack("<Q", f.read(8))[0]
                if ln > 65536:
                    raise ValueError("string too large")
                return f.read(ln).decode("utf-8", errors="ignore")

            def skip_val(vtype: int) -> Any:
                if vtype == 8:  # STRING
                    return read_str()
                if vtype == 9:  # ARRAY
                    elem_type, arr_len = struct.unpack("<IQ", f.read(12))
                    if arr_len > 2048:
                        raise ValueError("array too large")
                    if elem_type in _GGUF_SCALAR_SIZES:
                        f.seek(_GGUF_SCALAR_SIZES[elem_type] * arr_len, os.SEEK_CUR)
                        return None
                    if elem_type == 8:
                        vals = []
                        for _ in range(arr_len):
                            s = read_str()
                            if len(vals) < 12:
                                vals.append(s)
                        return vals
                    raise ValueError("nested array")
                if vtype in _GGUF_SCALAR_SIZES:
                    raw = f.read(_GGUF_SCALAR_SIZES[vtype])
                    if vtype == 4:
                        return struct.unpack("<I", raw)[0]
                    if vtype == 5:
                        return struct.unpack("<i", raw)[0]
                    if vtype == 7:
                        return bool(raw[0])
                    if vtype == 10:
                        return struct.unpack("<Q", raw)[0]
                    return None
                raise ValueError(f"unknown gguf type {vtype}")

            interesting_prefixes = (
                "general.architecture",
                "general.name",
                "general.basename",
                "general.size_label",
                "general.license",
                "general.languages",
                "general.tags",
                "general.finetune",
                "general.type",
            )
            for _ in range(min(kv_count, max_kv)):
                key = read_str()
                vtype = struct.unpack("<I", f.read(4))[0]
                val = skip_val(vtype)
                if key in interesting_prefixes or key.endswith(".expert_count") or ".vision." in key:
                    if val is not None:
                        meta[key] = val
    except Exception:
        pass
    return meta


def _normalize_languages(raw_lang: Any) -> list[str]:
    if not raw_lang:
        return []
    items = [raw_lang] if isinstance(raw_lang, str) else list(raw_lang) if isinstance(raw_lang, list) else []
    out: list[str] = []
    for item in items:
        code = str(item).strip().lower()
        if not code:
            continue
        label = ISO_LANGUAGE_NAMES.get(code, code.title() if len(code) > 2 else code.upper())
        if label not in out:
            out.append(label)
    return out[:8]


def _normalize_license(raw: Any) -> str:
    if not raw:
        return ""
    val = str(raw).strip().lower()
    if val == "other":
        return "other"
    return val


def _infer_task(
    name: str,
    full_path: str,
    model_format: str,
    suggested_category: str,
    readme: dict[str, Any],
    cfg: dict[str, Any],
    gguf_meta: dict[str, Any],
) -> tuple[str, str, str]:
    # 1. Explicit HF README pipeline_tag is authoritative!
    ptag = str(readme.get("pipeline_tag") or "").strip().lower()
    if ptag in TASK_LOOKUP:
        label, dom = TASK_LOOKUP[ptag]
        return ptag, label, dom

    # 2. Check config.json architectures & vision/audio keys
    archs = " ".join(str(a) for a in (cfg.get("architectures") or [])).lower()
    mtype = str(cfg.get("model_type") or gguf_meta.get("general.architecture") or "").lower()
    has_vision = bool(cfg.get("vision_config") or cfg.get("visual") or any(".vision." in k for k in gguf_meta))
    has_audio = bool(cfg.get("audio_config") or "whisper" in mtype or "speech" in archs)
    low_name = name.lower()
    low_path = full_path.replace("\\", "/").lower()

    if has_vision and ("causallm" in archs or "conditionalgeneration" in archs or "vl" in low_name or "vision" in low_name):
        return "image-text-to-text", *TASK_LOOKUP["image-text-to-text"]
    if has_audio and ("whisper" in mtype or "speech" in archs or "asr" in low_name):
        return "automatic-speech-recognition", *TASK_LOOKUP["automatic-speech-recognition"]
    if any(k in low_name for k in ("tts", "kokoro", "bark", "orpheus", "chatterbox", "f5-tts", "xtts", "dia-")):
        return "text-to-speech", *TASK_LOOKUP["text-to-speech"]
    if any(k in low_name for k in ("whisper", "parakeet", "wav2vec")):
        return "automatic-speech-recognition", *TASK_LOOKUP["automatic-speech-recognition"]
    if any(k in low_name for k in ("audiogen", "musicgen", "stable-audio", "ace-step")):
        return "text-to-audio", *TASK_LOOKUP["text-to-audio"]

    if suggested_category == "diffusion_video" or any(k in low_name for k in ("wan2", "hunyuan", "ltx", "mochi", "cogvideo", "svd")):
        if "i2v" in low_name or "image-to-video" in low_name:
            return "image-to-video", *TASK_LOOKUP["image-to-video"]
        return "text-to-video", *TASK_LOOKUP["text-to-video"]
    if suggested_category in ("diffusion_flux", "diffusion_sdxl", "diffusion_sd15", "loras", "controlnet", "vae"):
        return "text-to-image", *TASK_LOOKUP["text-to-image"]
    if suggested_category == "upscalers":
        return "image-to-image", *TASK_LOOKUP["image-to-image"]
    if suggested_category in ("embeddings", "encoders"):
        return "feature-extraction", *TASK_LOOKUP["feature-extraction"]
    if any(k in low_name for k in ("rerank", "bge-reranker")):
        return "text-ranking", *TASK_LOOKUP["text-ranking"]
    if any(k in low_name for k in ("embed", "bge-", "e5-", "nomic-embed", "mxbai", "gte-")):
        return "feature-extraction", *TASK_LOOKUP["feature-extraction"]
    if "depth" in low_name:
        return "depth-estimation", *TASK_LOOKUP["depth-estimation"]
    if any(k in low_name for k in ("sam2", "segment-anything", "segformer")):
        return "image-segmentation", *TASK_LOOKUP["image-segmentation"]
    if any(k in low_name for k in ("yolo", "detr", "grounding-dino")):
        return "object-detection", *TASK_LOOKUP["object-detection"]
    if any(k in low_name for k in ("vl-", "-vl", "llava", "pixtral", "internvl", "minicpm-v", "qwen2-vl", "qwen2.5-vl", "qwen3-vl")):
        return "image-text-to-text", *TASK_LOOKUP["image-text-to-text"]
    if "causallm" in archs or model_format in ("gguf", "gguf_sharded", "hf_bundle") or "/llm/" in low_path:
        return "text-generation", *TASK_LOOKUP["text-generation"]

    return "text-generation", *TASK_LOOKUP["text-generation"]


def _infer_libraries(
    model_format: str,
    suggested_category: str,
    readme: dict[str, Any],
    cfg: dict[str, Any],
    config_dir: Path | None,
) -> list[str]:
    libs: list[str] = []

    def add(lib: str) -> None:
        norm = LIBRARY_NORMALIZE.get(lib.lower(), lib)
        if norm and norm not in libs:
            libs.append(norm)

    if readme.get("library_name"):
        add(str(readme["library_name"]))

    tags = readme.get("tags") or []
    if isinstance(tags, list):
        for t in tags:
            t_low = str(t).lower()
            if t_low in LIBRARY_NORMALIZE:
                add(t_low)

    if config_dir:
        if (config_dir / "adapter_config.json").is_file():
            add("PEFT")
        if (config_dir / "model_index.json").is_file():
            add("Diffusers")
        if (config_dir / "modules.json").is_file():
            add("sentence-transformers")
        if (config_dir / "config.json").is_file() and "Diffusers" not in libs:
            add("Transformers")
        if any(config_dir.glob("*.safetensors")):
            add("Safetensors")
        elif any(config_dir.glob("*.bin")) or any(config_dir.glob("*.pt")):
            add("PyTorch")
        if "mlx" in config_dir.name.lower():
            add("MLX")

    if model_format in ("gguf", "gguf_sharded"):
        add("GGUF")
    elif model_format == "safetensors":
        add("Safetensors")
        if suggested_category == "loras":
            add("PEFT")
        elif suggested_category.startswith("diffusion_") or suggested_category in ("vae", "controlnet"):
            add("Diffusers")
    elif model_format == "onnx":
        add("ONNX")
    elif model_format == "checkpoint":
        add("PyTorch")

    if cfg.get("architectures") and "Transformers" not in libs and "Diffusers" not in libs:
        add("Transformers")

    return libs


def _infer_model_tree(
    name: str,
    suggested_category: str,
    quant: str,
    readme: dict[str, Any],
    config_dir: Path | None,
    gguf_meta: dict[str, Any],
) -> tuple[str, str]:
    base_raw = readme.get("base_model")
    if isinstance(base_raw, list) and base_raw:
        base_model = str(base_raw[0])
    elif isinstance(base_raw, str):
        base_model = base_raw
    else:
        base_model = str(gguf_meta.get("general.basename") or "")

    rel = str(readme.get("base_model_relation") or "").strip().lower()
    if rel == "adapter":
        return "Adapters", base_model
    if rel == "quantized":
        return "Quantizations", base_model
    if rel == "merge":
        return "Merges", base_model
    if rel == "finetune":
        return "Finetunes", base_model

    if config_dir and (config_dir / "adapter_config.json").is_file():
        return "Adapters", base_model
    if suggested_category == "loras":
        return "Adapters", base_model

    low = name.lower()
    tags_low = {str(t).lower() for t in (readme.get("tags") or [])} if isinstance(readme.get("tags"), list) else set()
    if "merge" in tags_low or "mergekit" in tags_low or "merge" in low:
        return "Merges", base_model

    if quant and quant.upper() not in ("BF16", "FP16", "FP32", "F16", "F32"):
        return "Quantizations", base_model

    if gguf_meta.get("general.finetune") or any(
        tok in low for tok in ("instruct", "chat", "coder", "distill", "dpo", "sft", "rlhf", "uncensored", "abliterated", "it-")
    ):
        return "Finetunes", base_model

    return "Base", base_model


def _infer_misc_tags(
    name: str,
    quant: str,
    model_tree: str,
    readme: dict[str, Any],
    cfg: dict[str, Any],
    gguf_meta: dict[str, Any],
) -> list[str]:
    misc: list[str] = []
    low = name.lower()
    q_up = quant.upper()

    # Mixture of Experts (MoE) detection
    num_experts = (
        cfg.get("num_local_experts")
        or cfg.get("num_experts")
        or cfg.get("n_routed_experts")
        or next((v for k, v in gguf_meta.items() if k.endswith(".expert_count")), 0)
    )
    if (
        (isinstance(num_experts, int) and num_experts > 1)
        or re.search(r"(?:\d+x\d+b|\d+b[-_]a\d+b|\bmoe\b)", low)
        or "moe" in str(cfg.get("model_type") or "").lower()
    ):
        misc.append("Mixture of Experts")

    # 4-bit / 8-bit precision badges
    if any(tok in q_up for tok in ("FP4", "MXFP4", "NVFP4", "NF4", "INT4", "AWQ", "GPTQ", "Q4_", "IQ4_", "4BIT", "W4")):
        misc.append("4-bit precision")
    elif any(tok in q_up for tok in ("FP8", "INT8", "Q8_", "8BIT", "W8")):
        misc.append("8-bit precision")

    if cfg.get("auto_map"):
        misc.append("custom_code")

    if model_tree == "Merges":
        misc.append("Merge")

    return misc


def _infer_compatible_apps(
    model_format: str,
    task_domain: str,
    libraries: list[str],
    suggested_category: str,
) -> list[str]:
    apps: list[str] = []
    lib_set = set(libraries)

    if "GGUF" in lib_set or model_format in ("gguf", "gguf_sharded"):
        apps.extend(["llama.cpp", "LM Studio", "Ollama", "Jan"])
    if "MLX" in lib_set:
        apps.append("MLX LM")
    if "Transformers" in lib_set or model_format == "hf_bundle":
        if task_domain in ("Natural Language Processing", "Multimodal"):
            apps.extend(["vLLM", "SGLang"])
    if (
        "Diffusers" in lib_set
        or suggested_category.startswith("diffusion_")
        or suggested_category in ("loras", "vae", "controlnet", "encoders", "upscalers", "embeddings")
    ):
        apps.append("ComfyUI")
        if suggested_category in ("diffusion_sdxl", "diffusion_sd15", "diffusion_flux", "loras", "vae", "controlnet"):
            apps.append("SD WebUI (Forge / A1111)")

    return apps


def extract_hf_metadata(
    name: str,
    full_path: str,
    model_format: str,
    suggested_category: str,
    quant: str,
    cfg: dict[str, Any] | None = None,
    config_dir: Path | None = None,
    file_path: Path | None = None,
) -> HFMetadata:
    cfg = cfg or {}
    readme = parse_readme_frontmatter(config_dir) if config_dir else {}
    gguf_meta = parse_gguf_header(file_path) if (file_path and model_format in ("gguf", "gguf_sharded")) else {}

    task_slug, task_label, task_domain = _infer_task(
        name, full_path, model_format, suggested_category, readme, cfg, gguf_meta
    )
    libraries = _infer_libraries(model_format, suggested_category, readme, cfg, config_dir)
    model_tree, base_model = _infer_model_tree(
        name, suggested_category, quant, readme, config_dir, gguf_meta
    )
    misc_tags = _infer_misc_tags(name, quant, model_tree, readme, cfg, gguf_meta)

    lic = _normalize_license(readme.get("license_name") or readme.get("license") or gguf_meta.get("general.license"))
    langs = _normalize_languages(readme.get("language") or gguf_meta.get("general.languages"))
    compat = _infer_compatible_apps(model_format, task_domain, libraries, suggested_category)

    return HFMetadata(
        task=task_slug,
        task_label=task_label,
        task_domain=task_domain,
        libraries=libraries,
        model_tree=model_tree,
        base_model=base_model,
        license=lic,
        languages=langs,
        misc_tags=misc_tags,
        compatible_apps=compat,
    )
