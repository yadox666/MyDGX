"""Descriptive fields of the gateway's /v1/models: what each model is and what it can do.

They are only ever added next to the OpenAI fields. `description`, `architecture` and
`supported_parameters` use OpenRouter's names, which several clients already read; everything
else goes in `model_card`. A client that does not know them ignores them.

SECURITY NOTES:
- Local paths, endpoints and the repositories of the user's own ComfyUI models are never published.
- Text from Hugging Face cards is third-party: it is reduced to one plain paragraph and never run.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any

from backend.i18n import push_request_language, reset_request_language
from backend.main import (
    GGUF_FILE_TYPES,
    QUANTIZATION_PATTERN,
    comfyui_choice_uncensored,
    comfyui_model_choice,
    estimated_parameter_counts,
    gguf_arch_value,
    gguf_metadata,
    infer_model_specialties,
    model_card_summary,
    model_gguf_path,
    model_specialty_assignments,
    profile_model_uncensored,
    saved_model_description,
)
from backend.model_cards import MMS_TTS_REPO, SAME_MODEL, benchmark_curated_card, curated_model_card, model_facts, profile_sentences

logger = logging.getLogger("mydgx.gateway")

CACHE_SECONDS = 60
CACHE_LIMIT = 512
DESCRIPTION_LIMIT = 600
LANGUAGE_LIMIT = 40
REPO_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*")
# Quantizations of non-GGUF repositories, which only show in the name.
NAMED_QUANTIZATION = re.compile(r"(?i)(?:^|[._-])(NVFP4|FP8|AWQ|GPTQ|INT4|INT8)(?:[._-]|$)")
SHARD = re.compile(r"-\d{5}-of-(\d{5})\.gguf$", re.IGNORECASE)
# Catalog sentences for whoever installs the model; a client that lists loaded models does not need them.
INSTALL_NOTE = re.compile(
    r"HF_TOKEN|Hugging Face y configura|^Recom(?:endado|mended)\.$|^(?:Añade solo el LoRA|Downloads only|Requiere ComfyUI|Needs ComfyUI"
    r"|Si ya tienes|Si no, solicita|Otherwise, request|Requiere acceso|Requires approved)|\bis installed, only\b|\bare installed, only\b"
)
CONVERSATIONAL = {"chat", "vision"}
# Runtimes whose chat endpoint takes the usual sampling parameters.
SAMPLING_ENGINES = {"llama.cpp", "ollama", "vllm", "sglang", "tensorrt-llm"}

# (es, en), for models without a card of their own.
TASK_DESCRIPTIONS = {
    "chat": ("Modelo de chat y texto.", "Chat and text model."),
    "vision": ("Modelo de chat que entiende imágenes.", "Chat model that understands images."),
    "embeddings": ("Convierte texto en vectores para búsqueda semántica.", "Turns text into vectors for semantic search."),
    "reranking": ("Ordena documentos según su relevancia para una consulta.", "Ranks documents by relevance to a query."),
    "asr": ("Transcribe voz a texto.", "Transcribes speech to text."),
    "tts": ("Convierte texto en voz.", "Turns text into speech."),
    "diarize": ("Separa quién habla en un audio.", "Tells apart who speaks in a recording."),
    "redaction": ("Detecta y oculta datos personales en un texto.", "Finds and masks personal data in text."),
    "image-generation": ("Genera imágenes.", "Generates images."),
    "video-generation": ("Genera vídeo.", "Generates video."),
}

_cache: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}


def _listed(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [value] if value else []
    return [str(item) for item in values if item]


def _without_install_notes(text: str) -> str:
    sentences = re.split(r"(?<=\.)\s+", " ".join(text.split()))
    return " ".join(sentence for sentence in sentences if not INSTALL_NOTE.search(sentence))


def _with_profile(text: str, key: str) -> str:
    """Clients that only read `description` also get the speciality, training data and tool calling."""
    return f"{text} {profile_sentences(key)}".strip() if text else ""


def _license(card: dict[str, Any]) -> str:
    """Hugging Face says "other" and keeps the real name apart."""
    names = _listed(card.get("license"))
    if names == ["other"]:
        names = _listed(card.get("license_name")) or names
    return ", ".join(names)


def _repo(model: dict[str, Any]) -> str:
    if model.get("engine") == "comfyui":
        return ""
    for key in ("model_repo", "model_ref"):
        value = str(model.get(key) or "").strip()
        if REPO_ID.fullmatch(value) and not value.lower().endswith(".gguf"):
            return value
    return ""


def _weights(model: dict[str, Any]) -> dict[str, Any]:
    """Quantization, native context and size read from the local GGUF."""
    path = model_gguf_path(model)
    if path is None:
        return {}
    metadata = gguf_metadata(path)
    name = Path(str(model.get("model_filename") or "")).name or path.name
    match = QUANTIZATION_PATTERN.search(name)
    context = gguf_arch_value(metadata, "context_length")
    shard = SHARD.search(path.name)
    files = path.parent.glob(f"{path.name[:shard.start()]}-*-of-{shard.group(1)}.gguf") if shard else [path]
    return {
        "quantization": match.group(1).upper() if match else GGUF_FILE_TYPES.get(metadata.get("general.file_type")),
        "native_context_length": context if isinstance(context, int) and context > 0 else None,
        "_size": sum(file.stat().st_size for file in files),
    }


def _comfyui_details(model: dict[str, Any], english: bool) -> tuple[str, dict[str, Any]]:
    kind = "video" if model.get("task") == "video-generation" else "image"
    # Managed routes carry the catalog id in model_ref; profiles made from a recipe, in the alias.
    names = (str(model.get(key) or "") for key in ("model_ref", "model_alias"))
    choice = next(filter(None, (comfyui_model_choice(kind, name) for name in names if name)), {})
    text = choice.get("description")
    if isinstance(text, dict):
        text = text.get("en" if english else "es")
    # The catalog is ours and already plain text: Markdown clean-up would eat names such as HF_TOKEN.
    text = _without_install_notes(str(text or ""))
    # Catalog texts sit under a "generate images" heading in the dashboard; here they stand alone.
    purpose = TASK_DESCRIPTIONS["video-generation" if kind == "video" else "image-generation"][1 if english else 0]
    key = f"comfyui:{choice['id']}" if choice.get("id") else ""
    text = f"{purpose} {text}"[:DESCRIPTION_LIMIT] if text else ""
    return _with_profile(text, key), {
        "license": str(choice.get("license") or ""),
        "size_gb": choice.get("size_gb"),
        "uncensored": True if choice and comfyui_choice_uncensored(choice) else None,
        **model_facts(key),
    }


def _hub_details(model: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    repo = _repo(model)
    reference = str(model.get("model_ref") or "")
    source = "ollama" if model.get("engine") == "ollama" else "huggingface"
    curated = (curated_model_card(repo) if repo else None) or benchmark_curated_card(source, reference) or {}
    saved = (saved_model_description(repo) if repo else None) or {}
    card = saved.get("metadata") or {}
    generated = card.get("_mydgx_description_source") == "generated_public_metadata"
    text = str(curated.get("description") or ("" if generated else saved.get("description")) or "")

    weights = _weights(model)
    size = weights.pop("_size", 0)
    if not weights and (match := NAMED_QUANTIZATION.search(repo or reference)):
        weights["quantization"] = match.group(1).upper()
    bases = _listed(card.get("base_model"))[:2]
    names = [repo.split("/")[-1] or reference, str(model.get("model_filename") or "")]
    # A text GGUF has the size of its base. For other runtimes the base may be just one component.
    names += [base.split("/")[-1] for base in bases] if size else []
    parameters, active, estimated = estimated_parameter_counts(
        tuple(names), size, str(weights.get("quantization") or ""),
    )
    languages = _listed(card.get("language"))
    if not languages and MMS_TTS_REPO.fullmatch(repo):
        languages = [repo.rsplit("-", 1)[-1][:3]] if "script" not in repo and "dialect" not in repo else []
    key = repo if repo and model_facts(repo) else f"{source}:{reference}"
    facts = model_facts(key)
    identity = repo or reference
    stored = model_specialty_assignments().get(f"{source}:{identity.casefold()}") or []
    # "general" is also what gets stored when nothing better is known, so a reviewed card beats it.
    specialties = (
        (stored if stored != ["general"] else [])
        or curated.get("specialties") or stored or infer_model_specialties(identity)
    )
    return _with_profile(model_card_summary(text, DESCRIPTION_LIMIT), key), {
        "author": str(curated.get("author") or (repo.split("/")[0] if repo else "")),
        "source": f"https://huggingface.co/{repo}" if repo else "",
        "base_model": ", ".join(bases) or SAME_MODEL.get(repo, ""),
        "license": _license(card),
        "languages": languages if len(languages) <= LANGUAGE_LIMIT else [],
        "specialties": list(specialties or []),
        "parameters_b": parameters,
        "active_parameters_b": active,
        "parameters_estimated": True if estimated and parameters and "parameters_b" not in facts else None,
        **weights,
        "size_gb": round(size / 1e9, 2) if size else None,
        "uncensored": True if profile_model_uncensored(model) else None,
        **facts,
    }


def _supported_parameters(model: dict[str, Any], capabilities: dict[str, bool]) -> list[str]:
    if str(model.get("task") or "chat") not in CONVERSATIONAL or model.get("engine") not in SAMPLING_ENGINES:
        return []
    return [
        "max_tokens", "temperature", "top_p", "stop", "seed",
        *(["tools", "tool_choice"] if capabilities.get("tools") else []),
        *(["reasoning", "reasoning_effort"] if capabilities.get("reasoning") else []),
    ]


def _build(model: dict[str, Any], language: str) -> dict[str, Any]:
    english = language == "en"
    token = push_request_language(language)
    try:
        text, card = _comfyui_details(model, english) if model.get("engine") == "comfyui" else _hub_details(model)
    finally:
        reset_request_language(token)
    fallback = TASK_DESCRIPTIONS.get(str(model.get("task") or "chat"), ("", ""))[1 if english else 0]
    description = text or fallback
    card = {key: value for key, value in card.items() if value or value is False}
    return {
        **({"description": description} if description else {}),
        **({"model_card": card} if card else {}),
    }


def catalog_details(model: dict[str, Any], capabilities: dict[str, bool], language: str) -> dict[str, Any]:
    """Extra keys for one /v1/models entry. A model whose details fail is still listed, without them."""
    inputs = [str(item) for item in model.get("input_modalities") or ["text"]]
    outputs = [str(item) for item in model.get("output_modalities") or ["text"]]
    parameters = _supported_parameters(model, capabilities)
    key = tuple(str(model.get(name) or "") for name in (
        "_profile_id", "engine", "task", "model_repo", "model_ref", "model_filename", "model_file",
    )) + (language,)
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is None or now - cached[0] > CACHE_SECONDS:
        try:
            details = _build(model, language)
        except Exception as exc:
            logger.warning("model details unavailable: %s", type(exc).__name__)
            details = {}
        if len(_cache) >= CACHE_LIMIT:
            _cache.clear()
        cached = _cache[key] = (now, details)
    return {
        **cached[1],
        "architecture": {
            "modality": f"{'+'.join(inputs)}->{'+'.join(outputs)}",
            "input_modalities": inputs,
            "output_modalities": outputs,
        },
        **({"supported_parameters": parameters} if parameters else {}),
    }
