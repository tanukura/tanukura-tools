"""Model root family, model version, variant group, parameter size, quantization, and vault classifier."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from model_mapper.core.hf_taxonomy import extract_hf_metadata
from model_mapper.core.safetensors_meta import inspect_safetensors_header

# Regex for sharded weight filenames
SHARD_RE = re.compile(
    r"^(?P<prefix>.+?)-(?P<idx>\d{4,5})-of-(?P<total>\d{4,5})(?P<ext>\.[^.]+)$",
    re.IGNORECASE,
)

# Canonical quantization precision order: GREATEST -> LEAST
QUANT_ORDER: list[str] = [
    "FP32",
    "BF16",
    "FP16",
    "FP8",
    "Q8_0",
    "INT8",
    "Q6_K",
    "Q5_K_M",
    "Q5_K_S",
    "Q5_0",
    "NVFP4",
    "MXFP4",
    "Q4_K_M",
    "Q4_K_S",
    "IQ4_NL",
    "IQ4_XS",
    "AWQ",
    "GPTQ",
    "NF4",
    "Q4_0",
    "INT4",
    "Q3_K_L",
    "Q3_K_M",
    "Q3_K_S",
    "IQ3_M",
    "IQ3_S",
    "IQ3_XS",
    "IQ3_XXS",
    "Q2_K",
    "IQ2_M",
    "IQ2_S",
    "IQ2_XS",
    "IQ2_XXS",
    "BitNet b1.58",
    "IQ1_M",
    "IQ1_S",
]

_QUANT_RANK_MAP: dict[str, float] = {q.upper(): float(i) for i, q in enumerate(QUANT_ORDER)}
# Close aliases / unsloth dynamic variants mapped seamlessly to their exact precision tier
_QUANT_RANK_ALIASES: dict[str, float] = {
    "F32": 0.0,
    "FLOAT32": 0.0,
    "BFLOAT16": 1.0,
    "F16": 2.0,
    "FLOAT16": 2.0,
    "FP8_E4M3": 3.0,
    "FP8_E4M3FN": 3.0,
    "FP8_E5M2": 3.1,
    "Q8_K_XL": 3.8,
    "Q8_K": 3.9,
    "W8A8": 5.0,
    "W8A16": 5.1,
    "BNB8": 5.2,
    "Q6_K_XL": 5.9,
    "Q5_K_XL": 6.8,
    "Q5_K_L": 6.9,
    "Q5_K": 7.5,
    "FP4": 10.5,
    "Q4_K_XL": 11.8,
    "Q4_K_L": 11.9,
    "Q4_K": 12.5,
    "EXL3": 15.8,
    "EXL2": 15.9,
    "W4A16": 16.5,
    "BNB4": 18.1,
    "Q3_K_XL": 20.9,
    "Q3_K": 22.5,
    "Q2_K_XL": 27.8,
    "Q2_K_L": 27.9,
    "Q2_K_S": 28.1,
    "B1.58": 33.0,
    "BITNET": 33.0,
    "TQ2_0": 33.1,
    "TQ1_0": 33.2,
}


def quant_rank(quant: str) -> float:
    """Return numeric precision rank (lower = greater precision; unknown sorts at end)."""
    if not quant:
        return 999.0
    up = quant.strip().upper()
    if up in _QUANT_RANK_MAP:
        return _QUANT_RANK_MAP[up]
    if up in _QUANT_RANK_ALIASES:
        return _QUANT_RANK_ALIASES[up]
    # Prefix checks for parameterized quants like AWQ-4BIT, GPTQ-4BIT, FP8_E4M3, etc.
    for base in ("FP8", "AWQ", "GPTQ", "EXL2", "EXL3", "NF4", "NVFP4", "MXFP4", "INT8", "INT4", "BITNET"):
        if up.startswith(base):
            return _QUANT_RANK_MAP.get(base, _QUANT_RANK_ALIASES.get(base, 500.0))
    return 900.0


def canonical_quant_bucket(quant: str) -> str:
    """Map a quant label to its canonical matrix column bucket (or itself if custom)."""
    if not quant:
        return ""
    up = quant.strip().upper()
    if up in _QUANT_RANK_MAP:
        return QUANT_ORDER[int(_QUANT_RANK_MAP[up])]
    if up.startswith("FP8"):
        return "FP8"
    if up in ("F32", "FLOAT32"):
        return "FP32"
    if up in ("BFLOAT16",):
        return "BF16"
    if up in ("F16", "FLOAT16"):
        return "FP16"
    if up in ("B1.58", "BITNET", "BITNET B1.58", "TQ1_0", "TQ2_0"):
        return "BitNet b1.58"
    if up.startswith("AWQ"):
        return "AWQ"
    if up.startswith("GPTQ"):
        return "GPTQ"
    if up.startswith("Q8_"):
        return "Q8_0"
    if up.startswith("Q6_K"):
        return "Q6_K"
    if up.startswith("Q5_K_M") or up in ("Q5_K_XL", "Q5_K_L", "Q5_K"):
        return "Q5_K_M"
    if up.startswith("Q4_K_M") or up in ("Q4_K_XL", "Q4_K_L", "Q4_K"):
        return "Q4_K_M"
    if up.startswith("Q3_K_L") or up == "Q3_K_XL":
        return "Q3_K_L"
    if up.startswith("Q2_K"):
        return "Q2_K"
    if up == "FP4":
        return "NVFP4"
    return quant


# Quantization detection patterns (most specific first)
QUANT_PATTERNS: list[tuple[re.Pattern[str], str | None]] = [
    (re.compile(r"(?<![A-Za-z0-9])(bitnet[-_ ]?b?1\.58|b1\.58)(?![A-Za-z0-9])", re.IGNORECASE), "BitNet b1.58"),
    (re.compile(r"(?<![A-Za-z0-9])(IQ[1-4]_(?:XXS|XS|S|M|NL))(?![A-Za-z0-9])", re.IGNORECASE), None),
    (re.compile(r"(?<![A-Za-z0-9])(Q[2-8]_K(?:_(?:XXS|XS|S|M|L|XL))?)(?![A-Za-z0-9])", re.IGNORECASE), None),
    (re.compile(r"(?<![A-Za-z0-9])(Q[2-8]_[01])(?![A-Za-z0-9])", re.IGNORECASE), None),
    (re.compile(r"(?<![A-Za-z0-9])(TQ[12]_0)(?![A-Za-z0-9])", re.IGNORECASE), "BitNet b1.58"),
    (re.compile(r"(?<![A-Za-z0-9])(NVFP4|MXFP4|FP4)(?![A-Za-z0-9])", re.IGNORECASE), None),
    (re.compile(r"(?<![A-Za-z0-9])(FP8(?:_E4M3(?:FN)?|_E5M2)?)(?![A-Za-z0-9])", re.IGNORECASE), None),
    (re.compile(r"(?<![A-Za-z0-9])(F8_E4M3|F8_E5M2)(?![A-Za-z0-9])", re.IGNORECASE), "FP8"),
    (re.compile(r"(?<![A-Za-z0-9])(AWQ|GPTQ|EXL3|EXL2|NF4|INT4|INT8|W4A16|W8A8|W8A16|BNB4|BNB8)(?![A-Za-z0-9])", re.IGNORECASE), None),
    (re.compile(r"(?<![A-Za-z0-9])(BF16|BFLOAT16)(?![A-Za-z0-9])", re.IGNORECASE), "BF16"),
    (re.compile(r"(?<![A-Za-z0-9])(FP16|F16|FLOAT16)(?![A-Za-z0-9])", re.IGNORECASE), "FP16"),
    (re.compile(r"(?<![A-Za-z0-9])(FP32|F32|FLOAT32)(?![A-Za-z0-9])", re.IGNORECASE), "FP32"),
]

PARAM_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?[xX]\d+(?:\.\d+)?[BM]|\d+(?:\.\d+)?[BM](?:[-_]A\d+(?:\.\d+)?[BM])?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# Unified Root Family + Model Version extraction rules:
# Every rule returns (root_family, version_pattern) so Qwen 2, 2.5, 3, 3.5, 3-5-Moe, qwen3vl ALL live under "Qwen"!
_FAMILY_VERSION_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bgpt[-_ ]?oss\b", re.IGNORECASE), "GPT-OSS"),
    (re.compile(r"\bqwen\b|qwen[-_ ]?\d", re.IGNORECASE), "Qwen"),
    (re.compile(r"\bgemma\b|gemma[-_ ]?\d", re.IGNORECASE), "Gemma"),
    (re.compile(r"\bllama\b|llama[-_ ]?\d", re.IGNORECASE), "Llama"),
    (re.compile(r"\bdeepseek\b", re.IGNORECASE), "DeepSeek"),
    (re.compile(r"\bglm\b|glm[-_ ]?\d", re.IGNORECASE), "GLM"),
    (re.compile(r"\bolmo\b|olmo[-_ ]?\d", re.IGNORECASE), "OLMo"),
    (re.compile(r"\bmellum\b|mellum[-_ ]?\d", re.IGNORECASE), "Mellum"),
    (re.compile(r"\bminimax\b", re.IGNORECASE), "MiniMax"),
    (re.compile(r"\bbailing\b", re.IGNORECASE), "Bailing"),
    (re.compile(r"\bphi[-_ ]?\d|\bphi\b", re.IGNORECASE), "Phi"),
    (re.compile(r"\bmistral\b|\bmixtral\b|\bdevstral\b|\bcodestral\b|\bpixtral\b|\bmagistral\b", re.IGNORECASE), "Mistral"),
    (re.compile(r"\bcommand[-_ ]?r\b", re.IGNORECASE), "Command-R"),
    (re.compile(r"\byi[-_ ]?\d", re.IGNORECASE), "Yi"),
    (re.compile(r"\bstarcoder\b", re.IGNORECASE), "StarCoder"),
    (re.compile(r"\bgranite\b", re.IGNORECASE), "Granite"),
    (re.compile(r"\bflux\b|flux\.?\d", re.IGNORECASE), "Flux"),
    (re.compile(r"\bwan[-_ ]?\d|\bwan\b", re.IGNORECASE), "Wan"),
    (re.compile(r"\bhunyuan\b", re.IGNORECASE), "Hunyuan"),
    (re.compile(r"\bltx[-_ ]?video|\bltxv\b|\bltx[-_ ]?\d", re.IGNORECASE), "LTX"),
    (re.compile(r"\bchroma\b", re.IGNORECASE), "Chroma"),
    (re.compile(r"\bz[-_ ]?image\b", re.IGNORECASE), "Z-Image"),
    (re.compile(r"\bsdxl\b|\bpony\b|\billustrious\b|\bsd[-_ ]?3(?:\.5)?\b|\bsd[-_ ]?1\.?5\b|\bv1-5\b", re.IGNORECASE), "Stable Diffusion"),
    (re.compile(r"\bt5xxl|\bumt5|\bclip[-_ ]?[lg]|\bsiglip\b", re.IGNORECASE), "Text Encoders"),
    (re.compile(r"\bcontrolnet|\bcontrol[-_ ]", re.IGNORECASE), "ControlNet"),
    (re.compile(r"\brealesrgan|\besrgan|\bultrasharp|\bupscal", re.IGNORECASE), "Upscalers"),
    (re.compile(r"\bwhisper\b", re.IGNORECASE), "Whisper"),
    (re.compile(r"\bnomic|\bbge[-_ ]|\be5[-_ ]|\bmxbai|\bjina[-_ ]embed", re.IGNORECASE), "Embeddings"),
]


class ParsedModelInfo(BaseModel):
    family: str  # Root family bucket (e.g. "Qwen", "Gemma", "Llama")
    model_version: str  # Sub-generation / version (e.g. "Qwen 3.5", "Qwen 3", "Gemma 4")
    variant_group: str  # Quant-stripped logical model variant (e.g. "Qwen3.5-4B")
    variant: str
    display_name: str
    param_size: str = ""
    quant: str = ""
    quant_canonical: str = ""
    quant_rank: float = 999.0
    quant_source: str = ""  # "name" | "config.json" | ""
    architecture: str = ""
    model_format: str = "safetensors"
    suggested_category: str = "llm_safetensors"
    organized_rel_path: str = ""
    # Hugging Face Hub Taxonomy fields
    task: str = "text-generation"
    task_label: str = "Text Generation"
    task_domain: str = "Natural Language Processing"
    libraries: list[str] = Field(default_factory=list)
    model_tree: str = "Base"
    base_model: str = ""
    license: str = ""
    languages: list[str] = Field(default_factory=list)
    misc_tags: list[str] = Field(default_factory=list)
    compatible_apps: list[str] = Field(default_factory=list)


def read_hf_config_meta(dir_path: Path) -> dict[str, Any]:
    cfg_path = dir_path / "config.json"
    if not cfg_path.is_file():
        return {}
    try:
        raw = cfg_path.read_text(encoding="utf-8", errors="ignore")[:65536]
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def extract_quant_from_config(cfg: dict[str, Any]) -> str:
    if not cfg:
        return ""
    qcfg = cfg.get("quantization_config")
    if isinstance(qcfg, dict):
        method = str(qcfg.get("quant_method") or "").strip().upper()
        qalgo = str(qcfg.get("quant_algo") or "").strip().upper()
        blob = json.dumps(qcfg).lower()
        if "nvfp4" in blob or qalgo == "NVFP4":
            return "NVFP4"
        if method == "MXFP4" or "mxfp4" in blob:
            return "MXFP4"
        if method in ("FP8", "FINEGRAINED_FP8", "F8") or qalgo == "FP8":
            return "FP8"
        if method in ("AWQ", "GPTQ", "EXL2", "EXL3", "MARLIN", "HQQ", "AQLM"):
            return method
        if method == "BITSANDBYTES":
            if qcfg.get("load_in_4bit"):
                return str(qcfg.get("bnb_4bit_quant_type") or "NF4").upper()
            if qcfg.get("load_in_8bit"):
                return "INT8"
        if method == "COMPRESSED-TENSORS":
            if "nvfp4" in blob:
                return "NVFP4"
            if "fp4" in blob:
                return "MXFP4"
            if "fp8" in blob:
                return "FP8"
            if "int4" in blob or "4bit" in blob:
                return "INT4"
            if "int8" in blob or "8bit" in blob:
                return "INT8"
        if method == "MODELOPT":
            if "nvfp4" in blob or "fp4" in blob:
                return "NVFP4"
            if "fp8" in blob:
                return "FP8"
        if method:
            return method
    dtype = str(cfg.get("torch_dtype") or cfg.get("dtype") or "").lower()
    if dtype == "bfloat16":
        return "BF16"
    if dtype == "float16":
        return "FP16"
    if dtype == "float32":
        return "FP32"
    if dtype in ("float8_e4m3fn", "float8_e5m2"):
        return "FP8"
    return ""


def detect_quant(text: str, cfg: dict[str, Any] | None = None) -> tuple[str, str]:
    for pattern, normalized in QUANT_PATTERNS:
        m = pattern.search(text)
        if m:
            raw = normalized if normalized else m.group(1).upper()
            if raw.startswith("FP8_"):
                raw = "FP8"
            return raw, "name"
    if cfg:
        q = extract_quant_from_config(cfg)
        if q:
            return q, "config.json"
    return "", ""


def detect_param_size(text: str) -> str:
    m = PARAM_RE.search(text)
    if not m:
        return ""
    return m.group(1).upper().replace("_", "-")


def detect_family_and_version(name: str, cfg: dict[str, Any] | None = None) -> tuple[str, str]:
    """
    Resolve both the unified Root Family (e.g. 'Qwen', 'Gemma', 'Llama')
    and the Model Version / Generation (e.g. 'Qwen 3.5', 'Qwen 3', 'Gemma 4').
    """
    mtype = str((cfg or {}).get("model_type") or "").strip()
    combined = f"{name} {mtype}".strip()

    # 1. Identify unified root family
    family = ""
    for pat, label in _FAMILY_VERSION_RULES:
        if pat.search(name):
            family = label
            break
    if not family and mtype:
        for pat, label in _FAMILY_VERSION_RULES:
            if pat.search(mtype):
                family = label
                break

    if not family:
        # Clean fallback: take first alphabetical word token and title-case it nicely
        cleaned = re.sub(r"\.[^.]+$", "", name)
        m_word = re.match(r"^([A-Za-z][A-Za-z0-9]*)", cleaned)
        if m_word:
            tok = m_word.group(1)
            # Strip trailing version digits from fallback token (e.g. "Mellum2" -> "Mellum")
            base_word = re.sub(r"\d+$", "", tok) or tok
            family = base_word.capitalize() if base_word.islower() else base_word
        else:
            family = "Other"

    # 2. Extract normalized Model Version under that root family
    ver = _extract_version_for_family(family, name, combined)
    return family, ver


def _extract_version_for_family(family: str, name: str, combined: str) -> str:
    low = combined.lower()

    if family == "Qwen":
        # Match Qwen3.5 / Qwen3-5 / qwen3_5 / Qwen2.5 / Qwen3 / qwen-3 / Qwen2
        if re.search(r"qwen[-_ ]?3[._-]5", low):
            return "Qwen 3.5"
        if re.search(r"qwen[-_ ]?3(?:[-_ ]?vl)?(?![._-]5|\d)", low):
            if "vl" in low:
                return "Qwen 3 VL"
            return "Qwen 3"
        if re.search(r"qwen[-_ ]?2[._-]5", low):
            if "vl" in low:
                return "Qwen 2.5 VL"
            return "Qwen 2.5"
        if re.search(r"qwen[-_ ]?2(?![._-]5|\d)", low):
            return "Qwen 2"
        if re.search(r"qwen[-_ ]?1[._-]5", low):
            return "Qwen 1.5"
        return "Qwen"

    if family == "Gemma":
        m = re.search(r"gemma[-_ ]?(\d+(?:[._]\d+)?)", low)
        if m:
            return f"Gemma {m.group(1).replace('_', '.')}"
        return "Gemma"

    if family == "Llama":
        m = re.search(r"llama[-_ ]?(\d+(?:[._]\d+)?)", low)
        if m:
            return f"Llama {m.group(1).replace('_', '.')}"
        return "Llama"

    if family == "DeepSeek":
        if re.search(r"deepseek[-_ ]?r1", low):
            return "DeepSeek R1"
        m = re.search(r"deepseek[-_ ]?v(\d+(?:[._]\d+)?)", low)
        if m:
            return f"DeepSeek V{m.group(1).replace('_', '.')}"
        return "DeepSeek"

    if family == "GLM":
        m = re.search(r"glm[-_ ]?(\d+(?:[._]\d+)?)", low)
        if m:
            return f"GLM {m.group(1).replace('_', '.')}"
        return "GLM"

    if family == "OLMo":
        m = re.search(r"olmo[-_ ]?(\d+(?:[._]\d+)?)", low)
        if m:
            return f"OLMo {m.group(1).replace('_', '.')}"
        return "OLMo"

    if family == "Mellum":
        m = re.search(r"mellum[-_ ]?(\d+(?:[._-]\d+)?)", low)
        if m:
            return f"Mellum {m.group(1).replace('_', '.').replace('-', '.')}"
        return "Mellum"

    if family == "Phi":
        m = re.search(r"phi[-_ ]?(\d+(?:[._]\d+)?)", low)
        if m:
            return f"Phi {m.group(1).replace('_', '.')}"
        return "Phi"

    if family == "Mistral":
        for sub, label in (
            ("mixtral", "Mixtral"),
            ("devstral", "Devstral"),
            ("codestral", "Codestral"),
            ("pixtral", "Pixtral"),
            ("magistral", "Magistral"),
            ("mistral-small", "Mistral Small"),
            ("mistral-nemo", "Mistral Nemo"),
            ("mistral-large", "Mistral Large"),
        ):
            if sub in low:
                return label
        return "Mistral"

    if family == "Flux":
        if re.search(r"flux[-_ .]?2", low):
            return "Flux 2"
        if re.search(r"flux[-_ .]?1", low):
            return "Flux 1"
        return "Flux"

    if family == "Wan":
        m = re.search(r"wan[-_ ]?(\d+(?:[._]\d+)?)", low)
        if m:
            return f"Wan {m.group(1).replace('_', '.')}"
        return "Wan"

    if family == "Stable Diffusion":
        if "pony" in low:
            return "SDXL Pony"
        if "illustrious" in low:
            return "SDXL Illustrious"
        if "sdxl" in low:
            return "SDXL"
        if re.search(r"sd[-_ ]?3[._]?5", low):
            return "SD 3.5"
        if re.search(r"sd[-_ ]?3", low):
            return "SD 3"
        if re.search(r"sd[-_ ]?1\.?5|v1-5", low):
            return "SD 1.5"
        return "Stable Diffusion"

    if family == "GPT-OSS":
        return "GPT-OSS"

    # Generic version extraction: e.g. "<Family> 2.1" if name has "<family>-2.1" or "<family>2-1"
    m_gen = re.search(rf"{re.escape(family.lower())}[-_ ]?(\d+(?:[._]\d+)?)", name.lower())
    if m_gen:
        return f"{family} {m_gen.group(1).replace('_', '.')}"
    return family


# public-api: https://tanukura.dev/model-mapper/api#detect_family
def detect_family(name: str, cfg: dict[str, Any] | None = None) -> str:
    fam, _ = detect_family_and_version(name, cfg=cfg)
    return fam


def extract_variant_group(name: str, quant: str) -> str:
    """
    Strip extension, shard suffix, and trailing quantization/precision tokens
    so multiple quants of the same model (e.g. Qwen3.5-4B-Q8_0.gguf and Qwen3.5-4B-Q4_K_M.gguf)
    group cleanly into ONE Variant bucket ('Qwen3.5-4B')!
    """
    stem = re.sub(
        r"\.(?:safetensors|gguf|ckpt|pt|pth|bin|onnx|sft|ggml)$",
        "",
        name,
        flags=re.IGNORECASE,
    )
    stem = re.sub(r"-\d{4,5}-of-\d{4,5}$", "", stem)

    # Strip known quant tokens from the variant name (e.g. -Q4_K_M, -Q8_0, -FP8, -NVFP4, -BF16, -AWQ, -i1-Q4_K_S)
    cleaned = stem
    for pat, _ in QUANT_PATTERNS:
        cleaned = re.sub(rf"[-_. ]+{pat.pattern}(?=$|[-_. ])", "", cleaned, flags=re.IGNORECASE)
    # Strip trailing GGUF imatrix markers like `-i1` or `-imat` if left dangling
    cleaned = re.sub(r"[-_. ]+(?:i1|imat|imatrix|gguf)$", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip("-_. ")
    return cleaned or stem


def extract_variant(name: str, family: str, quant: str) -> str:
    vg = extract_variant_group(name, quant)
    fam_tokens = re.escape(family).replace(r"\ ", r"[-_ ]?")
    stripped = re.sub(rf"^{fam_tokens}[-_ ]*", "", vg, flags=re.IGNORECASE).strip("-_ ")
    return stripped or vg


def _safe_folder_segment(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "-", text).strip(" .")
    return cleaned or "Other"


def suggest_category_smart(
    name: str,
    full_path: str,
    model_format: str,
    cfg: dict[str, Any] | None = None,
) -> str:
    low_name = name.lower()
    low_path = full_path.replace("\\", "/").lower()

    if model_format in ("gguf", "gguf_sharded"):
        return "gguf"

    if model_format == "hf_bundle":
        mtype = str((cfg or {}).get("model_type") or "").lower()
        archs = " ".join(str(a) for a in ((cfg or {}).get("architectures") or [])).lower()
        if any(k in low_name for k in ("flux", "sdxl", "wan2", "hunyuan", "ltx")):
            if "flux" in low_name:
                return "diffusion_flux"
            if any(k in low_name for k in ("wan", "hunyuan", "ltx")):
                return "diffusion_video"
            return "diffusion_sdxl"
        if any(k in mtype or k in archs for k in ("clip", "t5", "siglip")):
            return "encoders"
        if any(k in low_name for k in ("embed", "bge", "e5-", "nomic")):
            return "embeddings"
        return "llm_safetensors"

    if any(tok in low_path for tok in ("/lora/", "/loras/", "lora")):
        return "loras"
    if any(tok in low_path for tok in ("/vae/", "_vae", "-vae", ".vae.")):
        return "vae"
    if any(tok in low_path for tok in ("/controlnet/", "controlnet", "control_")):
        return "controlnet"
    if any(tok in low_path for tok in ("/clip/", "/text_encoders/", "t5xxl", "clip_l", "clip_g", "umt5")):
        return "encoders"
    if any(tok in low_path for tok in ("/upscale", "/esrgan/", "realesrgan", "ultrasharp")):
        return "upscalers"
    if any(tok in low_path for tok in ("/embeddings/", "embedding")):
        return "embeddings"
    if any(tok in low_path for tok in ("/diffusion_models/", "/unet/")):
        if "flux" in low_name:
            return "diffusion_flux"
        if any(tok in low_name for tok in ("wan2", "hunyuan", "ltx", "mochi", "cogvideo", "svd")):
            return "diffusion_video"
        return "diffusion_models"
    if any(tok in low_name for tok in ("wan2", "hunyuan", "ltx", "mochi", "cogvideo", "svd")):
        return "diffusion_video"
    if "flux" in low_name:
        return "diffusion_flux"
    if any(tok in low_name for tok in ("sd15", "v1-5", "sd_1.5")):
        return "diffusion_sd15"
    if any(tok in low_name for tok in ("sdxl", "pony", "illustrious", "juggernaut")):
        return "diffusion_sdxl"
    if model_format in ("safetensors", "checkpoint"):
        return "diffusion_models" if model_format == "safetensors" else "diffusion_sdxl"
    return "gguf"


def classify_model(
    name: str,
    full_path: str,
    model_format: str,
    categories: dict[str, str],
    config_dir: Path | None = None,
    file_path: Path | None = None,
) -> ParsedModelInfo:
    cfg = read_hf_config_meta(config_dir) if config_dir else {}
    st_info = (
        inspect_safetensors_header(file_path)
        if (file_path and model_format == "safetensors")
        else None
    )
    family, model_version = detect_family_and_version(name, cfg=cfg)
    quant, quant_source = detect_quant(name, cfg=cfg)
    if not quant and st_info and st_info.valid and st_info.dominant_dtype:
        quant = st_info.dominant_dtype
        quant_source = "safetensors_header"
    q_canon = canonical_quant_bucket(quant)
    q_rank = quant_rank(quant)
    param_size = detect_param_size(name)
    variant_group = extract_variant_group(name, quant)
    variant = extract_variant(name, family, quant)

    arch = ""
    if cfg:
        archs = cfg.get("architectures")
        if isinstance(archs, list) and archs:
            arch = str(archs[0])
        elif cfg.get("model_type"):
            arch = str(cfg.get("model_type"))
    elif st_info and st_info.valid:
        arch = st_info.metadata_arch or st_info.kind

    cat = suggest_category_smart(name, full_path, model_format, cfg=cfg)
    # Override generic single-file safetensors guess with actual tensor-header inspection!
    if st_info and st_info.valid and st_info.suggested_category:
        cat = st_info.suggested_category
    hf = extract_hf_metadata(
        name=name,
        full_path=full_path,
        model_format=model_format,
        suggested_category=cat,
        quant=quant,
        cfg=cfg,
        config_dir=config_dir,
        file_path=file_path,
    )

    if model_format == "hf_bundle":
        if hf.task_domain == "Audio":
            cat = "audio"
        elif hf.task_domain == "Multimodal":
            cat = "multimodal"

    cat_rel = categories.get(cat)
    if not cat_rel:
        cat_rel = "llm/safetensors" if cat == "llm_safetensors" else cat

    fam_seg = _safe_folder_segment(family)
    if model_format == "hf_bundle":
        organized = f"{cat_rel.rstrip('/')}/{fam_seg}/{_safe_folder_segment(name)}"
    elif cat in ("gguf", "llm_safetensors", "multimodal", "audio"):
        organized = f"{cat_rel.rstrip('/')}/{fam_seg}/{name}"
    else:
        organized = f"{cat_rel.rstrip('/')}/{name}"

    return ParsedModelInfo(
        family=family,
        model_version=model_version,
        variant_group=variant_group,
        variant=variant,
        display_name=name,
        param_size=param_size,
        quant=quant,
        quant_canonical=q_canon,
        quant_rank=q_rank,
        quant_source=quant_source,
        architecture=arch,
        model_format=model_format,
        suggested_category=cat,
        organized_rel_path=organized,
        task=hf.task,
        task_label=hf.task_label,
        task_domain=hf.task_domain,
        libraries=hf.libraries,
        model_tree=hf.model_tree,
        base_model=hf.base_model,
        license=hf.license,
        languages=hf.languages,
        misc_tags=hf.misc_tags,
        compatible_apps=hf.compatible_apps,
    )
