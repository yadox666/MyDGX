"""
title: MyDGX Media Scripts
author: MyDGX
version: 1.0.0
description: Routes numbered media scripts to the local MyDGX gateway using the signed Open WebUI user and chat.
"""

import base64
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel

# Standalone Open WebUI plugin; keep the command envelope in sync with backend/media_scripts.py.
COMMAND = re.compile(r"^(?:--|[–—―])(?:script(?=\s|$)|prompt[ \t]*\d{1,2}(?=\s|$))", re.I)
ATTACHED_FILES = re.compile(r"\A\s*<attached_files>.*?</attached_files>\s*", re.S)
IMAGE_PREFIXES = ("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")
SIGNING_FILE = ".local/share/mydgx/open-webui/.script-signing-key"
MAX_TEXT = 36_000
RENDER_MODELS = (
    "comfyui-image:qwen-image-uncensored",
    "comfyui-video:minimax-h3-10eros",
    "comfyui-video:minimax-h3-continue",
)


async def _uses_local_gateway(model, request, gateway_url):
    from open_webui.models.config import Config

    url = urlsplit(gateway_url.rstrip("/"))
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1", "localhost"} or (
        url.username or url.password or url.path != "/v1" or url.query or url.fragment
    ):
        return False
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
    return type(index) is int and 0 <= index < len(urls) and urls[index].rstrip("/") == gateway_url.rstrip("/")


async def _permitted_models(owner):
    from fastapi import HTTPException
    from open_webui.models.models import Models
    from open_webui.models.users import Users
    from open_webui.utils.access_control import check_model_access

    user = await Users.get_user_by_id(owner)
    if user is None:
        raise ValueError("Sign in to run a media script.")
    allowed = []
    for alias in RENDER_MODELS:
        try:
            await check_model_access(user, await Models.get_model_by_id(alias))
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
        else:
            allowed.append(alias)
    return allowed


class Filter:
    class Valves(BaseModel):
        gateway_url: str = "http://127.0.0.1:4000/v1"
        priority: int = -30

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body, __user__=None, __metadata__=None, __model__=None, __request__=None):
        messages = body.get("messages") or []
        latest = next((msg for msg in reversed(messages) if isinstance(msg, dict)
                       and msg.get("role") not in {"system", "developer"}), {})
        if latest.get("role") != "user":
            return body
        content = latest.get("content")
        parts = [part for part in content if isinstance(part, dict)] if isinstance(content, list) else []
        text = (content if isinstance(content, str) else "\n".join(
            part["text"] for part in parts if part.get("type") == "text" and isinstance(part.get("text"), str)
        )).strip()
        text = ATTACHED_FILES.sub("", text, count=1)
        if not COMMAND.match(text):
            return body
        if not await _uses_local_gateway(__model__, __request__, self.valves.gateway_url):
            raise ValueError("Media scripts require a model connected to the local MyDGX gateway.")

        # Source identity from authenticated plugin context, not the OpenAI request body.
        metadata = __metadata__ or {}
        owner, chat = (__user__ or {}).get("id"), metadata.get("chat_id")
        user_message = metadata.get("user_message") or {}
        turn = metadata.get("user_message_id") or user_message.get("id")
        from open_webui.models.chats import Chats

        if not owner or not chat or not turn or not await Chats.get_chat_by_id_and_user_id(chat, owner):
            raise ValueError("Send media scripts in a saved chat you own.")
        files = user_message.get("files") or []
        if any(isinstance(item, dict) and (
            item.get("type") in {"video", "audio"}
            or str(item.get("content_type") or "").lower().startswith(("video/", "audio/"))
            or Path(str(item.get("name") or "")).suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"}
        ) for item in files) or any(part.get("type") not in {"text", "image_url"} for part in parts):
            raise ValueError("Attach only reference photos to a media script.")
        images = [part.get("image_url") or {} for part in parts if part.get("type") == "image_url"]
        urls = [image.get("url") if isinstance(image, dict) else None for image in images]
        if len(urls) > 3 or any(not isinstance(url, str) or not url.startswith(IMAGE_PREFIXES) for url in urls):
            raise ValueError("Attach up to three PNG, JPEG or WebP photos directly to the chat.")
        if not urls and files:
            raise ValueError("The attachments were not available as photos. Try attaching PNG, JPEG or WebP files again.")
        if len(text) > MAX_TEXT:
            raise ValueError("The media script is too long.")

        try:
            key = (Path.home() / SIGNING_FILE).read_bytes()
        except OSError as exc:
            raise ValueError("Media scripts are not configured on this DGX.") from exc
        if len(key) != 32:
            raise ValueError("Media scripts are not configured on this DGX.")
        is_script = re.match(r"^(?:--|[–—―])script(?=\s|$)", text, re.I)
        control_only = re.match(r"^(?:--|[–—―])script\s+(?:status|show|cancel)(?=\s|$)", text, re.I)
        models = await _permitted_models(owner) if is_script and not control_only else []
        envelope = {"owner": owner, "chat": chat, "turn": turn, "time": int(time.time()), "text": text, "models": models,
                    "images": [hashlib.sha256(url.encode()).hexdigest() for url in urls]}
        encoded = base64.urlsafe_b64encode(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode())
        signature = hmac.new(key, encoded, hashlib.sha256).hexdigest()
        command = f"--mydgx-script {encoded.decode()}.{signature}"
        body["messages"] = [{"role": "user", "content": (
            [{"type": "text", "text": command}, *[
                {"type": "image_url", "image_url": {"url": url}} for url in urls
            ]] if urls else command
        )}]
        # A script handles this turn in the gateway. Do not start RAG, prompt enhancement or model tools.
        for key in ("files", "features", "tool_ids", "tool_choice", "terminal_id", "skill_ids"):
            body.pop(key, None)
            metadata.pop(key, None)
        body["tools"] = []
        # Open WebUI snapshots explicit tools before calling filters. Keep legacy tool selection
        # from running its own completion even on models configured for legacy tools.
        metadata["params"] = {**(metadata.get("params") or {}), "function_calling": "native"}
        metadata["include_file_context"] = False
        metadata["mydgx_media_script"] = True
        return body
