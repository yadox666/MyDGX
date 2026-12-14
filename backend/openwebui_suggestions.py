"""Editable, localized starter prompts for managed Open WebUI installs."""

from __future__ import annotations

import json
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Any


CATALOG = Path(__file__).resolve().parents[1] / "config" / "openwebui" / "suggestions.json"
LOCALES = ("en", "es")
MANAGED_STARTERS = "mydgx_suggestion_defaults"
STARTERS_FIELD = "suggestion_prompts"


@lru_cache(maxsize=1)
def suggestion_catalog() -> dict[str, Any]:
    try:
        catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return catalog if isinstance(catalog, dict) else {}


def suggestions_for(key: str) -> dict[str, list[dict[str, Any]]]:
    catalog = suggestion_catalog()
    entries = catalog.get(key, [])
    if key not in {"global", "commands"}:
        entries = [*entries, *catalog.get("commands", [])]
    return {
        locale: [
            {"title": [title, detail], "content": prompt}
            for entry in entries
            for title, detail, prompt in [entry[locale]]
        ]
        for locale in LOCALES
    }


def model_suggestion_info(model: dict[str, Any]) -> dict[str, Any]:
    if model.get("_profile_id") != "managed-comfyui":
        return {}
    key = "minimax-h3-continue" if model.get("_scene_continuity") else str(model.get("model_ref") or "")
    if key not in suggestion_catalog():
        key = str(model.get("task") or "")
    suggestions = suggestions_for(key)
    if not suggestions["en"]:
        return {}
    return {"info": {"meta": {
        STARTERS_FIELD: suggestions["en"],
        "i18n": {"es": {STARTERS_FIELD: suggestions["es"]}},
    }}}


def _fingerprint(value: Any) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _starter_fields(meta: dict[str, Any]) -> tuple[dict, dict, dict]:
    translations = meta.get("i18n")
    translations = dict(translations) if isinstance(translations, dict) else {}
    spanish = translations.get("es")
    spanish = dict(spanish) if isinstance(spanish, dict) else {}
    owned = meta.get(MANAGED_STARTERS)
    return translations, spanish, dict(owned) if isinstance(owned, dict) else {}


def sync_model_suggestions(meta: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """Share starters through Open WebUI's saved model, without replacing an admin's edits."""
    meta = dict(meta)
    translations, spanish, owned = _starter_fields(meta)
    for locale, fields, desired in (
        ("en", meta, defaults.get(STARTERS_FIELD)),
        ("es", spanish, defaults.get("i18n", {}).get("es", {}).get(STARTERS_FIELD)),
    ):
        existing = fields.get(STARTERS_FIELD)
        if desired is not None and (existing is None or owned.get(locale) == _fingerprint(existing)):
            fields[STARTERS_FIELD] = desired
            owned[locale] = _fingerprint(desired)
        else:
            owned.pop(locale, None)
    if spanish:
        translations["es"] = spanish
        meta["i18n"] = translations
    if owned:
        meta[MANAGED_STARTERS] = owned
    else:
        meta.pop(MANAGED_STARTERS, None)
    return meta


def without_managed_model_suggestions(meta: dict[str, Any]) -> dict[str, Any]:
    """Ignore starter fields we wrote when detecting whether the model was customized."""
    meta = dict(meta)
    translations, spanish, owned = _starter_fields(meta)
    meta.pop(MANAGED_STARTERS, None)
    for locale, fields in (("en", meta), ("es", spanish)):
        if locale in owned and owned[locale] == _fingerprint(fields.get(STARTERS_FIELD)):
            fields.pop(STARTERS_FIELD, None)
    if spanish:
        translations["es"] = spanish
    elif "es" in owned:
        translations.pop("es", None)
    if translations:
        meta["i18n"] = translations
    elif "es" in owned:
        meta.pop("i18n", None)
    return meta
