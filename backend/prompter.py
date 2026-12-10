"""Prompt enhancer for image / video / audio models via the strongest loaded chat LLM."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import HTTPException

from backend.main import (
    assistant_model_candidates,
    assistant_parameter_size_b,
    assistant_profile_model,
    call_assistant_model,
    gateway_model_full_name,
    running_profile_models,
    running_profiles,
    settings,
)

PROMPTER_TARGETS = frozenset({"image", "video", "audio", "edit"})
PROMPTER_MAX_INPUT_CHARS = 8000
_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)

PROMPTER_SYSTEM = {
    "image": (
        "You write English prompts for text-to-image models (Flux, Ideogram, SD, etc.). "
        "Keep subject identity when asked. Be concrete about scene, lighting, composition, and style. "
        "Do not invent brand logos or readable UI text unless the user asked for text in the image."
    ),
    "video": (
        "You write English prompts for text-to-video / image-to-video models. "
        "Describe subject, motion, camera, pacing, and atmosphere. Keep identity when asked. "
        "Avoid shot lists longer than needed; prefer one coherent cinematic sentence block."
    ),
    "audio": (
        "You write English prompts for speech / sound generation. "
        "Describe voice, tone, pacing, language, and ambience clearly. Keep the user's intent."
    ),
    "edit": (
        "You write English edit prompts for reference-image editors (Ideogram edit, img2img, inpaint). "
        "A reference image is already attached; do not invent a new scene from scratch. "
        "Split the request into: (1) what must change, (2) what must stay. "
        "The changed part must be described as a visible redesign, not a tiny cleanup. "
        "Never lock attributes that belong to the requested change "
        "(no 'keep the same style/size/color/position/wording' for the thing being edited). "
        "Only preserve unrelated elements (for example people, pose, camera, or background when the user did not ask about them). "
        "Avoid whole-image freeze phrases such as 'exactly identical' or 'leave everything unchanged'. "
        "Do not turn a local edit into a generic whole-image sharpen/denoise. "
        "Do not render the user's instruction words into the picture unless they clearly ask to write that text."
    ),
}


def infer_prompter_target(model: str = "", explicit: str = "") -> str:
    chosen = str(explicit or "").strip().casefold()
    if chosen in PROMPTER_TARGETS:
        return chosen
    if chosen in {"auto", ""}:
        hint = str(model or "").casefold()
        if "edit" in hint or "inpaint" in hint:
            return "edit"
        if "video" in hint or "wan" in hint or "ltx" in hint or "minimax" in hint:
            return "video"
        if "tts" in hint or "speech" in hint or "audio" in hint or "whisper" in hint:
            return "audio"
        return "image"
    raise HTTPException(status_code=400, detail="target must be image, video, audio, edit, or auto")


def strongest_loaded_chat_candidate() -> str | None:
    """Largest loaded chat/vision model by name size hint; None if nothing is loaded."""
    best: tuple[float, str] | None = None
    for profile in running_profiles():
        for model in running_profile_models(profile):
            if model.get("task", "chat") not in {"chat", "vision"}:
                continue
            evidence = f"{model.get('name', '')} {model.get('model_ref', '')}"
            size = assistant_parameter_size_b(evidence) or 0.0
            candidate = f"profile:{profile['id']}:{model['id']}"
            if best is None or size > best[0]:
                best = (size, candidate)
    return best[1] if best else None


async def resolve_prompter_candidate(requested: str | None = None) -> str:
    explicit = str(requested or "").strip()
    if explicit:
        return explicit
    loaded = strongest_loaded_chat_candidate()
    if loaded:
        return loaded
    candidates = await assistant_model_candidates(None)
    if not candidates:
        raise HTTPException(
            status_code=503,
            detail="No hay un modelo de texto cargado ni un assistant/llama disponible para el prompter",
        )
    return candidates[0]


def parse_prompter_json(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    if not text:
        raise HTTPException(status_code=502, detail="El modelo del prompter no devolvió texto")
    fenced = _JSON_FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise HTTPException(status_code=502, detail="El modelo del prompter no devolvió JSON válido") from None
        try:
            payload = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=502, detail="El modelo del prompter no devolvió JSON válido") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="El modelo del prompter no devolvió un objeto JSON")
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=502, detail="El JSON del prompter no incluye prompt")
    negative = str(payload.get("negative_prompt") or payload.get("negative") or "").strip()
    notes = str(payload.get("notes") or "").strip()
    return {"prompt": prompt, "negative_prompt": negative, "notes": notes}


def build_prompter_messages(
    *,
    user_input: str,
    target: str,
    model: str,
    preserve_identity: bool,
    language: str,
    has_reference_image: bool = False,
) -> list[dict[str, Any]]:
    if target == "edit" or has_reference_image:
        identity = (
            "Preserve people/identity cues only when unrelated to the requested change; "
            "never preserve the attributes being edited."
            if preserve_identity
            else "Identity preservation is not required unless the user asked for it."
        )
    elif preserve_identity:
        identity = "Preserve the exact same people, faces, ages, clothing, and identity cues."
    else:
        identity = "Identity preservation is not required unless the user asked for it."
    lang = "English" if str(language or "en").casefold().startswith("en") else str(language or "en")
    system = (
        f"{PROMPTER_SYSTEM[target]} {identity} "
        f"Reply with a single JSON object only, keys: prompt, negative_prompt, notes. "
        f"prompt must be in {lang}."
    )
    reference = (
        "A reference image is attached. Write an EDIT prompt whose changed region is obvious in the result. "
        "Do not restate the current look of the edited attributes as something to keep.\n"
        if has_reference_image or target == "edit"
        else ""
    )
    user = (
        f"Target modality: {target}\n"
        f"Downstream model hint: {model or 'unspecified'}\n"
        f"{reference}"
        f"User request:\n{user_input}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


async def enhance_prompt(
    *,
    user_input: str,
    target: str = "auto",
    model: str = "",
    preserve_identity: bool = True,
    language: str = "en",
    llm: str | None = None,
    has_reference_image: bool = False,
) -> dict[str, Any]:
    if not settings.gateway_prompter_enabled:
        raise HTTPException(status_code=403, detail="El prompter del gateway está desactivado")
    text = str(user_input or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="input es obligatorio")
    if len(text) > PROMPTER_MAX_INPUT_CHARS:
        raise HTTPException(status_code=400, detail="input demasiado largo")
    if has_reference_image and str(target or "").strip().casefold() in {"", "auto"}:
        target = "edit"
    resolved_target = infer_prompter_target(model, target)
    candidate = await resolve_prompter_candidate(llm)
    messages = build_prompter_messages(
        user_input=text,
        target=resolved_target,
        model=model,
        preserve_identity=bool(preserve_identity),
        language=language,
        has_reference_image=bool(has_reference_image),
    )
    try:
        message, used = await call_assistant_model(candidate, messages, tools_enabled=False)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — surface provider failures as gateway errors
        raise HTTPException(status_code=502, detail=f"El modelo del prompter falló: {type(exc).__name__}") from exc
    parsed = parse_prompter_json(str(message.get("content") or ""))
    display = str(used or "").strip()
    if candidate.startswith("profile:"):
        profile_model = assistant_profile_model(candidate)
        if profile_model:
            display = gateway_model_full_name(profile_model) or str(profile_model.get("name") or display)
    return {
        "prompt": parsed["prompt"],
        "negative_prompt": parsed["negative_prompt"],
        "notes": parsed["notes"],
        "target": resolved_target,
        "source_model": display or used,
        "source_candidate": candidate,
        "input": text,
    }
