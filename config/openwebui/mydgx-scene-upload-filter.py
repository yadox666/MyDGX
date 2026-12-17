"""
title: MyDGX Scene video upload
author: MyDGX
version: 1.3.1
description: Replays saved Omni images and, unless a newer video follows it, the last drawn image for opening-frame video models, and uses a video uploaded in the current turn as an H3 guide or a Qwen reference frame.
"""

import asyncio
import base64
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel

MODEL = "comfyui-video:minimax-h3-continue"
QWEN_OMNI = "comfyui-image:qwen-image-uncensored"
MAX_BYTES = 64 * 1024 * 1024
VIDEO_TYPES = {".mp4": "video/mp4", ".webm": "video/webm"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
DEMUXERS = {"video/mp4": "mov", "video/webm": "matroska"}
# Keep the provenance marker in sync with backend/qwen_image_continuity.py.
QWEN_RESULT = re.compile(rf"^!\[{re.escape(QWEN_OMNI)}\]\(([^)\s]+)\)[ \t]*$", re.M)
# Keep in sync with _ANY_CHAT_IMAGE in backend/qwen_image_continuity.py: any image a model drew.
DRAWN_RESULT = re.compile(r"^!\[[^\]\n]*\]\(([^)\s]+)\)[ \t]*$", re.M)
LOCAL_IMAGE = re.compile(r"/api/v1/files/([0-9a-f-]{36})/content(?:\?[^#]*)?", re.I)
# Keep the sheet command in sync with backend/visual_chat_commands.py.
VISUAL_COMMAND = re.compile(
    r"^(?:(?:--?|[–—―])(?:help|ayuda)|(?:(?:--|[–—―])(?:enhance|prompter|mejora)\s+)?"
    r"(?:--|[–—―])(?P<sheet>reference-sheet-6b|ficha-personaje-6b|reference-sheet|character-sheet|ficha-personaje))(?=\s|$)", re.I,
)
ATTACHED_FILES = re.compile(r"<attached_files\b[^>]*>.*?</attached_files>", re.I | re.S)
USER_QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)


def _visual_command(message):
    content = (message or {}).get("content")
    if isinstance(content, list):
        content = "\n".join(
            part["text"] for part in content if isinstance(part, dict)
            and part.get("type") == "text" and isinstance(part.get("text"), str)
        )
    text = content.strip() if isinstance(content, str) else ""
    while attached := ATTACHED_FILES.match(text):
        text = text[attached.end():].lstrip()
    if not VISUAL_COMMAND.match(text) and (query := USER_QUERY.search(text)):
        text = query[1].strip()
    return VISUAL_COMMAND.match(text)


def _is_video(item):
    return isinstance(item, dict) and (
        item.get("type") == "video"
        or str(item.get("content_type") or "").casefold().startswith("video/")
        or Path(str(item.get("name") or "")).suffix.casefold() in VIDEO_TYPES
    )


def _read_local_media(path, upload_dir, label):
    try:
        path = Path(path)
        if path.parent.resolve() != Path(upload_dir).resolve():
            raise OSError("Not a local upload")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise OSError("Not a regular upload")
            if info.st_size > MAX_BYTES:
                raise ValueError(f"{label} is larger than 64 MB.")
            data = file.read(MAX_BYTES + 1)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"{label} is not available as a local upload.") from exc
    if len(data) > MAX_BYTES:
        raise ValueError(f"{label} is larger than 64 MB.")
    return data


def _read_local_video(path, upload_dir, mime):
    data = _read_local_media(path, upload_dir, "The source video")
    if not (data[4:8] == b"ftyp" if mime == "video/mp4" else data.startswith(b"\x1a\x45\xdf\xa3")):
        raise ValueError("The source video is not a valid MP4 or WebM file.")
    return data


def _data_url(mime, data):
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _encode_local_video(path, upload_dir, mime):
    return _data_url(mime, _read_local_video(path, upload_dir, mime))


def _first_frame_from_video(path, upload_dir, mime):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ValueError("Using a video as an image reference requires FFmpeg on the DGX.")
    data = _read_local_video(path, upload_dir, mime)
    error = "The first video frame could not be extracted. Try another clip or attach a still image."
    with tempfile.TemporaryDirectory(prefix="mydgx-video-reference-") as directory:
        source = Path(directory) / "source"
        source.write_bytes(data)
        try:
            # Decode from the start; V excludes attached cover art.
            frame = subprocess.check_output(
                [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-f", DEMUXERS[mime],
                 "-threads", "2", "-max_pixels", "16777216", "-i", str(source),
                 "-map", "0:V:0", "-filter_threads", "1",
                 "-vf", "scale=w='min(iw,1024)':h='min(ih,1024)':force_original_aspect_ratio=decrease,setsar=1",
                 "-frames:v", "1", "-threads", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"],
                stderr=subprocess.DEVNULL, timeout=12,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(error) from exc
    if not frame.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(error)
    return _data_url("image/png", frame)


async def _owned_video_source(file_id, user_id):
    # Resolve the original under Open WebUI's own authenticated owner, never a path/URL from the client.
    from open_webui.config import UPLOAD_DIR
    from open_webui.models.files import Files

    record = await Files.get_file_by_id_and_user_id(file_id, user_id)
    if record is None or not record.path:
        raise ValueError("The source video is unavailable. Attach a video from your device.")
    mime = VIDEO_TYPES.get(Path(record.filename).suffix.casefold())
    if not mime:
        raise ValueError("Use an MP4 or WebM as the source video.")
    return record.path, UPLOAD_DIR, mime


async def _owned_video(file_id, user_id):
    return await asyncio.to_thread(_encode_local_video, *await _owned_video_source(file_id, user_id))


async def _owned_frame(file_id, user_id):
    return await asyncio.to_thread(_first_frame_from_video, *await _owned_video_source(file_id, user_id))


def _encode_saved_image(path, upload_dir, mime):
    data = _read_local_media(path, upload_dir, "The previous Omni image")
    valid = {
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    }
    if not valid.get(mime):
        raise ValueError("The previous Omni image is invalid.")
    return _data_url(mime, data)


async def _owned_saved_image(file_id, user_id):
    from open_webui.config import UPLOAD_DIR
    from open_webui.models.files import Files

    record = await Files.get_file_by_id_and_user_id(file_id, user_id)
    if not record or not record.path:
        return None
    mime = IMAGE_TYPES.get(Path(record.filename).suffix.lower())
    if not mime:
        return None
    try:
        return await asyncio.to_thread(_encode_saved_image, record.path, UPLOAD_DIR, mime)
    except ValueError:
        return None


def _latest_omni_result(messages, user_index, pattern=QWEN_RESULT, stop_at_video=False):
    for msg in reversed(messages[:user_index]):
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        content = msg.get("content")
        parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
        for part in reversed(parts):
            text = part.get("text") if isinstance(part, dict) and part.get("type") == "text" else None
            if not isinstance(text, str):
                continue
            match = pattern.search(text)
            video = text.rfind("<video>") if stop_at_video else -1
            # The gateway opens the next clip from a newer video's last frame, not from an older image.
            if video >= 0 and (not match or video > match.start()):
                return None
            if match:
                return msg, part, match
    return None


async def _replay_omni_image(body, user_id, model, gateway_url, pattern=QWEN_RESULT):
    messages = body.get("messages") or []
    user_index = next((i for i in range(len(messages)-1, -1, -1)
                       if isinstance(messages[i], dict) and messages[i].get("role") == "user"), None)
    if user_index is None or not user_id:
        return
    content = messages[user_index].get("content")
    parts = content if isinstance(content, list) else []
    if any(isinstance(part, dict) and part.get("type") == "image_url" for part in parts):
        return  # A new reference always wins.
    result = _latest_omni_result(messages, user_index, pattern, stop_at_video=pattern is DRAWN_RESULT)
    if not result:
        return
    message, part, match = result
    # Never resolve a network URL or a path supplied by the chat. The file lookup enforces ownership.
    local = LOCAL_IMAGE.fullmatch(match[1])
    if not local or not await _uses_local_gateway(model, gateway_url):
        return
    try:
        file_id = str(UUID(local[1]))
    except ValueError:
        return
    if not (data_url := await _owned_saved_image(file_id, user_id)):
        return  # Keep the marker so the gateway can report the missing reference without rendering.
    text = part["text"]
    revised = text[:match.start(1)] + data_url + text[match.end(1):]
    original = message["content"]
    message["content"] = ([{**item, "text": revised} if item is part else item for item in original]
                          if isinstance(original, list) else revised)


def _wants_image_frame(alias, model):
    if alias == QWEN_OMNI:
        return True
    upstream = model.get("openai") if isinstance(model, dict) else None
    caps = upstream.get("capabilities") if isinstance(upstream, dict) else None
    return alias == "comfyui-image" and isinstance(caps, dict) and caps.get("video_reference_frame") is True


def _wants_start_frame(model):
    upstream = model.get("openai") if isinstance(model, dict) else None
    caps = upstream.get("capabilities") if isinstance(upstream, dict) else None
    return isinstance(caps, dict) and caps.get("video_start_frame") is True


async def _uses_local_gateway(model, gateway_url):
    from open_webui.models.config import Config

    target = urlsplit(gateway_url.rstrip("/"))
    if (
        target.scheme != "http" or target.hostname not in {"127.0.0.1", "::1", "localhost"}
        or target.path != "/v1" or target.username or target.password or target.query or target.fragment
    ):
        return False
    idx = model.get("urlIdx") if isinstance(model, dict) else None
    urls = await Config.get("openai.api_base_urls") or []
    return (
        type(idx) is int and 0 <= idx < len(urls)
        and urls[idx].rstrip("/") == gateway_url.rstrip("/")
    )


class Filter:
    class Valves(BaseModel):
        gateway_url: str = "http://127.0.0.1:4000/v1"
        # Extract before Enhance prompt so it sees an ordinary photo attachment.
        priority: int = -10

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body, __user__=None, __metadata__=None, __model__=None):
        if not isinstance(__metadata__, dict) or (
            __metadata__.get("mydgx_translation") is True or __metadata__.get("mydgx_media_script") is True
        ):
            return body
        alias = body.get("model")
        image_frame = _wants_image_frame(alias, __model__)
        if alias != MODEL and not image_frame:
            if _wants_start_frame(__model__):
                # The gateway animates this image only when the turn attaches none and has no --texto.
                await _replay_omni_image(
                    body, (__user__ or {}).get("id"), __model__, self.valves.gateway_url, DRAWN_RESULT,
                )
            return body
        current = __metadata__.get("user_message")
        files = current.get("files") if isinstance(current, dict) else None
        videos = [item for item in files if _is_video(item)] if isinstance(files, list) else []
        message = next((item for item in reversed(body.get("messages") or [])
                        if isinstance(item, dict) and item.get("role") == "user"), None)
        if command := _visual_command(message):
            if command["sheet"] and image_frame and videos:
                raise ValueError("Attach photos, not a video, when generating a reference sheet.")
            return body
        if not videos:
            if image_frame:
                await _replay_omni_image(body, (__user__ or {}).get("id"), __model__, self.valves.gateway_url)
            return body
        if not await _uses_local_gateway(__model__, self.valves.gateway_url):
            raise ValueError("Source videos require the local MyDGX gateway.")
        try:
            ids = {str(UUID(item["id"])) for item in videos}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ValueError("Finish uploading the source video before sending the message.") from exc
        if len(ids) != 1:
            raise ValueError("Attach just one source video per message.")
        file_id = ids.pop()
        user_id = (__user__ or {}).get("id")
        if not user_id:
            raise ValueError("Sign in to use a source video.")
        if message is None:
            return body
        content = message.get("content")
        if isinstance(content, list):
            parts = [part for part in content if not isinstance(part, dict) or part.get("type") != "video_url"]
        else:
            parts = [{"type": "text", "text": content}] if isinstance(content, str) else []
        if image_frame:
            if any(isinstance(part, dict) and part.get("type") == "image_url" for part in parts):
                raise ValueError("For Qwen-Image Omni, attach one source video or one reference photo, not both.")
            url = await _owned_frame(file_id, user_id)
            kind = "image_url"
        else:
            url = await _owned_video(file_id, user_id)
            kind = "video_url"
        message["content"] = [*parts, {"type": kind, kind: {"url": url}}]
        # A video is a generation input, not a document to retrieve. Keep all other files and chat history.
        for container in (body, __metadata__):
            if isinstance(container.get("files"), list):
                container["files"] = [
                    item for item in container["files"]
                    if not isinstance(item, dict) or item.get("id") != file_id
                ]
        return body
