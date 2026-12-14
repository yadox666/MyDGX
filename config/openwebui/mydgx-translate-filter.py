"""
title: MyDGX Translate
author: MyDGX
version: 1.0.0
description: Sends --translate and --traduce turns to the MyDGX gateway without invoking chat tools or prompt enhancement.
"""

import re

from pydantic import BaseModel

# Standalone Open WebUI plugin; keep this prefix in sync with backend/prompter.py.
TRANSLATION_PREFIX = re.compile(r"^(?:--|/|[–—―])(translate|traduce)(?=\s|$)", re.IGNORECASE)


def _translation_text(messages):
    if not isinstance(messages, list):
        return None
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") in ("system", "developer"):
            continue
        if message.get("role") != "user":
            return None
        content = message.get("content")
        if isinstance(content, list):
            content = "\n".join(
                part["text"] for part in content if isinstance(part, dict)
                and part.get("type") == "text" and isinstance(part.get("text"), str)
            )
        text = content.strip() if isinstance(content, str) else ""
        return text if TRANSLATION_PREFIX.match(text) else None
    return None


async def _uses_local_gateway(model, request, gateway_url):
    from open_webui.models.config import Config

    models = request.app.state.MODELS if request is not None else {}
    seen = set()
    while isinstance(model, dict):
        base_id = (model.get("info") or {}).get("base_model_id")
        if not isinstance(base_id, str) or not base_id:
            break
        if base_id in seen:
            return False
        seen.add(base_id)
        model = models.get(base_id)
    if not isinstance(model, dict) or model.get("owned_by") != "openai" or model.get("pipe"):
        return False
    index = model.get("urlIdx")
    urls = await Config.get("openai.api_base_urls") or []
    return (
        type(index) is int and 0 <= index < len(urls)
        and urls[index].rstrip("/") == gateway_url.rstrip("/")
    )


class Filter:
    class Valves(BaseModel):
        gateway_url: str = "http://127.0.0.1:4000/v1"
        # Before the source-video and Enhance prompt filters.
        priority: int = -20

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body, __metadata__=None, __model__=None, __request__=None):
        text = _translation_text(body.get("messages"))
        if text is None:
            return body
        if not await _uses_local_gateway(__model__, __request__, self.valves.gateway_url):
            raise ValueError("Translation commands require a model connected to the MyDGX gateway.")

        # Only the outgoing request changes. Open WebUI retains the original chat history.
        body["messages"] = [{"role": "user", "content": text}]
        for key in ("files", "features", "tool_ids", "tools", "tool_choice", "terminal_id", "skill_ids"):
            body.pop(key, None)
        if isinstance(__metadata__, dict):
            __metadata__["mydgx_translation"] = True
            __metadata__.pop("files", None)
        return body
