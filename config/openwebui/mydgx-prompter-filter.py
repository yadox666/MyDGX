"""
title: MyDGX Enhance prompt
author: MyDGX
version: 1.9.14
description: Rewrites multimedia prompts automatically. MyDGX visual chats also accept --raw, --enhance, --prompter and --mejora for one turn.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import requests
from pydantic import BaseModel, Field

_ATTACHED_FILES = re.compile(
    r"<attached_files\b[^>]*>.*?</attached_files>",
    re.IGNORECASE | re.DOTALL,
)
_FEEDBACK_PREFIX = re.compile(r"^.+ prompt: ", re.MULTILINE)
# macOS and iOS autocorrect "--" into an en or em dash.
_RAW_PREFIX = re.compile(r"^(?:--|\u2013|\u2014|\u2015)raw(?:\s+|$)", re.IGNORECASE)
_FORCE_PREFIX = re.compile(r"^(?:--|[–—―])(?:enhance|prompter|mejora)(?=\s|$)", re.IGNORECASE)
_TRANSLATION_PREFIX = re.compile(r"^(?:--|/|[–—―])(translate|traduce)(?=\s|$)", re.IGNORECASE)
# Keep the sheet command in sync with backend/visual_chat_commands.py.
_VISUAL_COMMAND_PREFIX = re.compile(
    r"^(?:(?:--?|[–—―])(?:help|ayuda)|(?:(?:--|[–—―])(?:enhance|prompter|mejora)\s+)?"
    r"(?:--|[–—―])(?:reference-sheet-6b|ficha-personaje-6b|reference-sheet|character-sheet|ficha-personaje))(?=\s|$)", re.I,
)
_USER_QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
_QWEN_OMNI = "comfyui-image:qwen-image-uncensored"
_QWEN_RESULT = re.compile(
    rf"^!\[{_QWEN_OMNI}\]\((data:image/(?:png|jpe?g|webp);base64,[A-Za-z0-9+/=]+)\)$",
    re.MULTILINE,
)
_IMAGE_RESULT = re.compile(r"!\[comfyui-image[^\]]*\]\(")
_IMAGE_DATA_URL = re.compile(r"data:image/(?:png|jpe?g|webp);base64,[A-Za-z0-9+/=]+")
# Keep in sync with PROMPTER_MAX_IMAGES in backend/prompter.py.
_MAX_IMAGES = 4


class Filter:
    class Valves(BaseModel):
        enabled: bool = Field(default=True, description="Enhance prompts for multimedia models")
        target: str = Field(
            default="auto",
            description="auto | image | video | i2v | audio | edit",
        )
        preserve_identity: bool = Field(
            default=True,
            description="Ask the prompter to keep people/identity unchanged",
        )
        show_thinking: bool = Field(
            default=True,
            description="Show the enhancer model name and the rewritten prompt above the result",
        )
        gateway_url: str = Field(
            default="http://127.0.0.1:4000/v1",
            description="MyDGX OpenAI-compatible gateway base URL",
        )

    class UserValves(BaseModel):
        enabled: bool = Field(default=True, description="Enhance my multimedia prompts")

    def __init__(self) -> None:
        self.valves = self.Valves()
        # Toggleable: disconnecting it in the chat + menu must stop inlet/outlet.
        # Without self.toggle a global filter always runs and the UI switch is cosmetic.
        self.toggle = True

    @staticmethod
    def _user_enabled(user: Any) -> bool:
        # Open WebUI passes a UserValves instance here, not a dict.
        valves = user.get("valves") if isinstance(user, dict) else None
        if isinstance(valves, dict):
            return valves.get("enabled") is not False
        return getattr(valves, "enabled", True) is not False

    @staticmethod
    def _is_multimedia(model: str) -> bool:
        hint = (model or "").casefold()
        needles = (
            "comfyui-image",
            "comfyui-video",
            "image-generation",
            "video",
            "tts",
            "speech",
            "audio",
            "flux",
            "ideogram",
            "wan",
            "ltx",
            "minimax",
        )
        return any(item in hint for item in needles)

    @staticmethod
    def _is_speech_io(model: str) -> bool:
        """TTS/STT read the user text aloud; do not rewrite it into a voice brief."""
        hint = (model or "").casefold()
        speech = (
            "mydgx-tts",
            "mydgx-stt",
            "qwen3-tts",
            "f5-tts",
            "chatterbox",
            "omnivoice",
            "/v1/audio/speech",
            "/v1/audio/transcriptions",
        )
        if any(item in hint for item in speech):
            return True
        if "whisper" in hint and "comfyui" not in hint:
            return True
        return hint.endswith("-tts") or hint.endswith("-stt")

    @staticmethod
    def _instruction_text(text: str) -> str:
        cleaned = _ATTACHED_FILES.sub("", text or "")
        return "\n".join(line for line in cleaned.splitlines() if line.strip()).strip()

    @staticmethod
    def _message_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and item.get("type") in {None, "text"}:
                    text = item.get("text")
                    if isinstance(text, str):
                        parts.append(text)
            return "\n".join(parts)
        return ""

    @classmethod
    def _message_has_image(cls, message: dict[str, Any], raw_text: str) -> bool:
        if _ATTACHED_FILES.search(raw_text or ""):
            return True
        files = message.get("files")
        if isinstance(files, list):
            for item in files:
                if not isinstance(item, dict):
                    continue
                meta = str(
                    item.get("content_type")
                    or item.get("type")
                    or item.get("mime")
                    or item.get("name")
                    or ""
                ).casefold()
                if meta.startswith("image/") or meta.endswith(
                    (".png", ".jpg", ".jpeg", ".webp", ".gif")
                ):
                    return True
        content = message.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") in {
                    "image_url",
                    "input_image",
                    "image",
                    "file",
                }:
                    return True
        return False

    @staticmethod
    def _message_images(message: dict[str, Any] | None) -> list[str]:
        """Inline images on the message; Open WebUI converts uploads to data URLs before filters run."""
        content = (message or {}).get("content")
        images: list[str] = []
        for item in content if isinstance(content, list) else []:
            if not isinstance(item, dict) or item.get("type") != "image_url":
                continue
            data = item.get("image_url")
            url = data.get("url") if isinstance(data, dict) else data
            if isinstance(url, str) and _IMAGE_DATA_URL.fullmatch(url):
                images.append(url)
        return images[:_MAX_IMAGES]

    @classmethod
    def _set_message_text(cls, message: dict[str, Any], text: str) -> None:
        # Only replace the instruction text. Do not re-embed <attached_files> into the
        # prompt string — that pollutes ComfyUI. Open WebUI keeps files on the message.
        content = message.get("content")
        if isinstance(content, list):
            # Open WebUI puts <attached_files> in its own text part before the user's text, and the
            # gateway joins every text part: leaving any of them sends the original prompt along.
            media = [
                item for item in content
                if not (isinstance(item, str) or (isinstance(item, dict) and item.get("type") in {None, "text"}))
            ]
            message["content"] = [{"type": "text", "text": text}, *media]
            return
        message["content"] = text

    @staticmethod
    def _feedback_block(info: dict[str, Any]) -> str:
        prompt = str(info.get("prompt") or "").strip()
        if not prompt:
            return ""
        model = str(info.get("source_model") or "MyDGX").strip() or "MyDGX"
        return f"{model} prompt: {prompt}\n\n"

    @classmethod
    def _already_has_feedback(cls, text: str) -> bool:
        return bool(_FEEDBACK_PREFIX.search(text or ""))

    @classmethod
    def _prepend_text(cls, message: dict[str, Any], prefix: str) -> None:
        if not prefix:
            return
        content = message.get("content")
        if isinstance(content, str):
            if cls._already_has_feedback(content):
                return
            message["content"] = prefix + content
        elif isinstance(content, list):
            text = cls._message_text(content)
            if cls._already_has_feedback(text):
                return
            message["content"] = [{"type": "text", "text": prefix}] + list(content)
        elif content in (None, ""):
            message["content"] = prefix.rstrip()
        for item in message.get("output") or []:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            parts = item.get("content") or []
            if not isinstance(parts, list):
                continue
            already = False
            for part in parts:
                if (
                    isinstance(part, dict)
                    and part.get("type") == "output_text"
                    and cls._already_has_feedback(str(part.get("text") or ""))
                ):
                    already = True
                    break
            if already:
                continue
            item["content"] = [{"type": "output_text", "text": prefix}] + list(parts)

    async def _emit(self, emitter: Any, description: str, *, done: bool) -> None:
        if not emitter:
            return
        try:
            await emitter(
                {
                    "type": "status",
                    "data": {"description": description, "done": done, "hidden": False},
                }
            )
        except Exception:
            return

    async def inlet(
        self,
        body: dict,
        __event_emitter__: Any = None,
        __user__: Optional[dict] = None,
        __metadata__: Optional[dict] = None,
        __model__: Optional[dict] = None,
    ) -> dict:
        if isinstance(__metadata__, dict) and (
            __metadata__.get("mydgx_translation") is True or __metadata__.get("mydgx_media_script") is True
        ):
            return body
        model = str(body.get("model") or "")
        if self._is_speech_io(model) or not self._is_multimedia(model):
            return body

        raw_prompt = ""
        messages = body.get("messages")
        message_index = -1
        user_message: dict[str, Any] | None = None
        if isinstance(messages, list):
            for index in range(len(messages) - 1, -1, -1):
                item = messages[index]
                if isinstance(item, dict) and item.get("role") == "user":
                    raw_prompt = self._message_text(item.get("content")).strip()
                    message_index = index
                    user_message = item
                    break
        if not raw_prompt and isinstance(body.get("prompt"), str):
            raw_prompt = body["prompt"].strip()
        if not raw_prompt:
            return body

        instruction = self._instruction_text(raw_prompt)
        # A command must reach the gateway verbatim, even if this filter runs first.
        explicit = instruction
        if not (_RAW_PREFIX.match(instruction) or _FORCE_PREFIX.match(instruction) or _VISUAL_COMMAND_PREFIX.match(instruction)):
            if match := _USER_QUERY.search(instruction):
                explicit = match[1].strip()
        managed_visual = model.casefold().partition(":")[0] in {"comfyui-image", "comfyui-video"}
        # A forced rewrite runs here so the chat shows its status and prompt. The result goes on as --raw;
        # on any failure the command is forwarded untouched and the gateway rewrites it instead.
        forced = bool(_FORCE_PREFIX.match(explicit)) and managed_visual
        if (
            not instruction or _TRANSLATION_PREFIX.match(instruction) or _VISUAL_COMMAND_PREFIX.match(explicit)
            or (_FORCE_PREFIX.match(explicit) and not forced)
        ):
            return body
        if forced:
            instruction = _FORCE_PREFIX.sub("", explicit, count=1).strip()
            if not instruction:
                return body

        # The gateway consumes --raw for managed visual chats, including when this filter is disconnected.
        if _RAW_PREFIX.match(explicit):
            if managed_visual:
                return body
            verbatim = _RAW_PREFIX.sub("", explicit, count=1).strip()
            if message_index >= 0 and isinstance(body.get("messages"), list):
                message = body["messages"][message_index]
                if isinstance(message, dict):
                    self._set_message_text(message, verbatim)
            if isinstance(body.get("prompt"), str):
                body["prompt"] = verbatim
            return body

        if not forced and (not self.valves.enabled or not self._user_enabled(__user__)):
            return body

        has_image = bool(user_message and self._message_has_image(user_message, raw_prompt))
        images = self._message_images(user_message)
        upstream = (__model__ or {}).get("openai")
        caps = (upstream or {}).get("capabilities") if isinstance(upstream, dict) else None
        is_qwen = model == _QWEN_OMNI or (
            model == "comfyui-image" and isinstance(caps, dict) and caps.get("video_reference_frame") is True
        )
        if not has_image and is_qwen and message_index > 0:
            for item in reversed(messages[:message_index]):
                if not isinstance(item, dict) or item.get("role") != "assistant":
                    continue
                if previous := _QWEN_RESULT.search(self._message_text(item.get("content"))):
                    has_image = True
                    images = [previous[1]]
                    break
        # Open WebUI stores earlier results as file links. Only the gateway can load that picture,
        # and a prompter that cannot see it invents one.
        if forced and is_qwen and not images and message_index > 0 and any(
            isinstance(item, dict) and item.get("role") == "assistant"
            and _IMAGE_RESULT.search(self._message_text(item.get("content")))
            for item in messages[:message_index]
        ):
            return body
        # auto stays auto. The gateway decides edit versus image-to-video from the
        # loaded ComfyUI model. Forcing edit here rewrote video reference frames.
        target = self.valves.target or "auto"

        await self._emit(__event_emitter__, "Enhancing prompt…", done=False)

        base = str(self.valves.gateway_url or "http://127.0.0.1:4000/v1").rstrip("/")
        try:
            response = requests.post(
                f"{base}/prompter",
                json={
                    "input": instruction,
                    "target": target,
                    "model": model,
                    "preserve_identity": bool(self.valves.preserve_identity),
                    "has_reference_image": has_image,
                    "images": images,
                    "language": "en",
                },
                # The Qwen-Image PE reasons for up to a few thousand tokens before it answers.
                timeout=300,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        enhanced = str(payload.get("prompt") or "").strip() if payload.get("enhanced") is not False else ""
        if not enhanced:
            if forced:
                await self._emit(__event_emitter__, "Enhancing prompt in MyDGX…", done=True)
            elif payload.get("enhanced") is False:
                await self._emit(__event_emitter__, "Prompt enhance disabled in MyDGX", done=True)
            else:
                await self._emit(__event_emitter__, "Prompt enhance skipped", done=True)
            return body

        forwarded = f"--raw {enhanced}" if forced else enhanced
        if message_index >= 0 and isinstance(body.get("messages"), list):
            message = body["messages"][message_index]
            if isinstance(message, dict):
                self._set_message_text(message, forwarded)
        if isinstance(body.get("prompt"), str):
            body["prompt"] = forwarded

        if isinstance(__metadata__, dict) and self.valves.show_thinking:
            __metadata__["mydgx_prompter"] = {
                "prompt": enhanced,
                "source_model": str(payload.get("source_model") or ""),
            }

        await self._emit(__event_emitter__, "Prompt enhanced", done=True)
        return body

    async def outlet(
        self,
        body: dict,
        __user__: Optional[dict] = None,
        __metadata__: Optional[dict] = None,
    ) -> dict:
        if not self.valves.show_thinking:
            return body
        info = (__metadata__ or {}).get("mydgx_prompter") if isinstance(__metadata__, dict) else None
        if not isinstance(info, dict):
            return body
        prefix = self._feedback_block(info)
        messages = body.get("messages")
        if not isinstance(messages, list):
            return body
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if isinstance(message, dict) and message.get("role") == "assistant":
                self._prepend_text(message, prefix)
                break
        return body
