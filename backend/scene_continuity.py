"""Opt-in local H3 clip continuation, using only the media in the current chat branch."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.media_scripts import PREVIEW_LABEL, looks_like_command

MODEL_ID = "minimax-h3-continue"
BASE_ID = "minimax-h3-10eros-ref2va"
NAME = "MiniMax H3 · Continuar escena"
ALIAS = f"comfyui-video:{MODEL_ID}"
BASE_ALIAS = f"comfyui-video:{BASE_ID}"
ENCODER_SIZE = 27_141_342_152
ENCODER = {
    "repo": "Comfy-Org/MiniMax-H3",
    "revision": "4b53a35191437de05370da548e59aeabe2a5a09a",
    "filename": "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    "folder": "text_encoders",
    "sha256": "bc2ced0fbea64757fa9acddccfc0b3f4819d1dcf1da6c124d690d368be283923",
    "size_bytes": ENCODER_SIZE,
}
MAX_REFERENCES = 3
FPS = 24
OVERLAP = 22  # H3 guide batches must use 17k + 5 frames.
_VIDEO = re.compile(r"(?:\A|\n)<video>\s*(data:video/(?:mp4|webm);base64,[A-Za-z0-9+/=]+)\s*</video>(?=\s|$)")
# A drawn image as the gateway replies with it: a markdown image on its own line.
_DRAWN_IMAGE = re.compile(r"^!\[[^\]\n]*\]\(([^)\s]+)\)[ \t]*$", re.MULTILINE)
LAST_FRAME_MAX_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class SceneInputs:
    references: tuple[tuple[str, bytes], ...]
    overlap: bytes


def uploaded_source(messages: Any) -> str:
    """Only explicit video parts on the current user turn can replace the prior clip."""
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if not isinstance(content, list):
            return ""
        videos = [part for part in content if isinstance(part, dict) and part.get("type") == "video_url"]
        if not videos:
            return ""
        if len(videos) > 1:
            raise HTTPException(400, "Adjunta un solo vídeo de origen")
        video = videos[0].get("video_url")
        url = video.get("url") if isinstance(video, dict) else None
        if not isinstance(url, str) or not url.startswith(("data:video/mp4;base64,", "data:video/webm;base64,")):
            raise HTTPException(400, "Adjunta un archivo MP4 o WebM; no se descargan vídeos por URL")
        return url
    return ""


def chat_media(messages: Any) -> tuple[tuple[str, ...], str]:
    """Take the latest assistant clip and latest user reference set before the current turn ends."""
    if not isinstance(messages, list):
        return (), ""
    images: tuple[str, ...] = ()
    clip = ""
    started = False
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        role, content = message.get("role"), message.get("content")
        parts = [content] if isinstance(content, str) else (
            [part.get("text") for part in content if isinstance(part, dict) and part.get("type") == "text"]
            if isinstance(content, list) else []
        )
        if role == "user":
            started = True
            if any(isinstance(text, str) and looks_like_command(text) for text in parts):
                continue
            if not images and isinstance(content, list):
                urls = (
                    part["image_url"].get("url") for part in content
                    if isinstance(part, dict) and part.get("type") == "image_url"
                    and isinstance(part.get("image_url"), dict)
                )
                images = tuple(dict.fromkeys(url for url in urls if isinstance(url, str) and url))
        elif started and role == "assistant" and not clip:
            for text in reversed(parts):
                if isinstance(text, str) and not text.lstrip().startswith(f"{PREVIEW_LABEL} ") and (match := _VIDEO.search(text)):
                    clip = match[1]
                    break
        if images and clip:
            break
    return images, clip


def latest_visual(messages: Any) -> tuple[str, str]:
    """Newest picture before the current turn: ("video", clip), ("image", url) or ("", "")."""
    if not isinstance(messages, list):
        return "", ""
    started = False
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        role, content = message.get("role"), message.get("content")
        if role == "user":
            if started and isinstance(content, list):
                urls = [
                    part["image_url"].get("url") for part in content
                    if isinstance(part, dict) and part.get("type") == "image_url"
                    and isinstance(part.get("image_url"), dict)
                ]
                if urls := [url for url in urls if isinstance(url, str) and url]:
                    return "image", urls[-1]
            started = True
        elif started and role == "assistant":
            parts = [content] if isinstance(content, str) else (
                [part.get("text") for part in content if isinstance(part, dict) and part.get("type") == "text"]
                if isinstance(content, list) else []
            )
            for text in reversed(parts):
                if not isinstance(text, str) or text.lstrip().startswith(f"{PREVIEW_LABEL} "):
                    continue
                found = [
                    (match.start(), kind, match[1])
                    for kind, pattern in (("video", _VIDEO), ("image", _DRAWN_IMAGE))
                    for match in pattern.finditer(text)
                ]
                if found:
                    _, kind, url = max(found)
                    return kind, url
    return "", ""


def last_frame(mime: str, clip: bytes) -> bytes:
    """The final frame of a clip as a PNG, to open the next clip where this one ends."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(503, "Continuar desde un vídeo requiere FFmpeg en el DGX")
    if mime == "video/mp4" and clip[4:8] == b"ftyp":
        demuxer = "mov"
    elif mime == "video/webm" and clip.startswith(b"\x1a\x45\xdf\xa3"):
        demuxer = "matroska"
    else:
        raise HTTPException(415, "El vídeo anterior no es un MP4 o WebM válido")
    try:
        with tempfile.TemporaryDirectory(prefix="mydgx-frame-") as directory:
            source = Path(directory) / "source"
            frame = Path(directory) / "last.png"
            source.write_bytes(clip)
            # -update keeps overwriting one image, so the file ends up holding the final frame.
            result = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-v", "warning", "-protocol_whitelist", "file", "-f", demuxer,
                    "-threads", "2", "-max_pixels", "4194304", "-sseof", "-1", "-i", str(source),
                    "-map", "0:v:0", "-an", "-sn", "-dn", "-update", "1", "-c:v", "png", "-f", "image2",
                    str(frame),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
            )
            if b"Cannot use -sseof" in result.stderr:
                raise HTTPException(422, "El vídeo anterior no indica su duración; adjunta la imagen de partida")
            data = frame.read_bytes()
            if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) <= LAST_FRAME_MAX_BYTES:
                return data
    except (OSError, subprocess.SubprocessError):
        pass
    raise HTTPException(422, "No se pudo extraer el último fotograma del vídeo anterior; adjunta la imagen de partida")


def prepare_overlap(mime: str, clip: bytes, size: tuple[int, int] = (960, 544)) -> bytes:
    """Decode a short tail to a local 24-fps guide with its soundtrack, if present."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(503, "Continuar escena requiere FFmpeg en el DGX")
    if mime == "video/mp4" and clip[4:8] == b"ftyp":
        demuxer = "mov"
    elif mime == "video/webm" and clip.startswith(b"\x1a\x45\xdf\xa3"):
        demuxer = "matroska"
    else:
        raise HTTPException(415, "El clip anterior no es un MP4 o WebM válido")
    duration = str(OVERLAP / FPS)
    width, height = size
    try:
        with tempfile.TemporaryDirectory(prefix="mydgx-scene-") as directory:
            source = Path(directory) / "source"
            tail = Path(directory) / "tail.mp4"
            source.write_bytes(clip)
            result = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-v", "warning", "-progress", "pipe:1", "-nostats",
                    "-protocol_whitelist", "file", "-f", demuxer,
                    "-threads", "2", "-max_pixels", "4194304", "-sseof", "-3", "-t", "3", "-i", str(source),
                    "-t", duration, "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
                    "-filter_threads", "1",
                    "-vf", (
                        f"fps={FPS},scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,reverse,trim=end_frame={OVERLAP},reverse"
                    ),
                    "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-af", f"areverse,atrim=duration={duration},areverse,asetpts=N/SR/TB",
                    "-c:a", "aac", "-ar", "32000", "-ac", "2",
                    "-fs", "8388608", str(tail),
                ],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
            )
            # FFmpeg can silently ignore -sseof on streaming files with no duration.
            if b"Cannot use -sseof" in result.stderr:
                raise HTTPException(422, "El vídeo no indica su duración; vuelve a exportarlo como MP4 o WebM")
            counts = re.findall(rb"(?m)^frame=(\d+)$", result.stdout)
            if counts and int(counts[-1]) == OVERLAP and tail.stat().st_size < 8 * 1024 * 1024:
                return tail.read_bytes()
    except (OSError, subprocess.SubprocessError):
        pass
    raise HTTPException(422, "No se pudo extraer el final del clip anterior; prueba con otro clip")


def wire_workflow(workflow: dict[str, Any], names: list[str], tail: str) -> dict[str, Any]:
    """Extend the stock Ref2VA text graph without changing any of the published graphs."""
    ref_id, ref = next((key, node) for key, node in workflow.items() if node["class_type"] == "MiniMaxH3ReferenceToVideo")
    _, guider = next((key, node) for key, node in workflow.items() if node["class_type"] == "BasicGuider")
    _, output = next((key, node) for key, node in workflow.items() if node["class_type"] == "CreateVideo")

    def add(kind: str, **inputs: Any) -> list:
        key = str(max(int(key) for key in workflow) + 1)
        workflow[key] = {"class_type": kind, "inputs": inputs}
        return [key, 0]

    inputs = ref["inputs"]
    # The community encoder in the stock graph quantizes visual.pos_embed to INT8.
    # The official encoder keeps its vision tower in BF16, avoiding DynamicVRAM's embedding-cast bug.
    workflow[inputs["clip"][0]]["inputs"]["clip_name"] = Path(ENCODER["filename"]).name
    for index, name in enumerate(names):
        inputs[f"ref_images.ref_image_{index}"] = add("LoadImage", image=name)
    if names:
        tags = ", ".join(f"<Picture {index + 1}>" for index in range(len(names)))
        inputs["prompt"] += f"\nThese are identity and wardrobe references: {tags}."
    if tail:
        inputs["prompt"] += "\nContinue the same shot from the opening motion. Keep the character, wardrobe, camera and environment consistent unless the request changes them."
        frames = add("GetVideoComponents", video=add("LoadVideo", file=tail))
        guider["inputs"]["conditioning"] = add(
            "MiniMaxH3AddGuide", positive=[ref_id, 0], latent=[ref_id, 1],
            frame_idx=0, vae=inputs["vae"], image=frames, audio_vae=inputs["audio_vae"], audio=[frames[0], 1],
        )
        # Return only new frames/audio; the original clip already contains the overlapping prefix.
        original_length = inputs["length"]
        inputs["length"] += ((OVERLAP + 16) // 17) * 17
        output["inputs"]["images"] = add(
            "ImageFromBatch", image=output["inputs"]["images"], batch_index=OVERLAP, length=original_length,
        )
        output["inputs"]["audio"] = add(
            "TrimAudioDuration", audio=output["inputs"]["audio"],
            start_index=OVERLAP / FPS, duration=original_length / FPS,
        )
    return workflow


if __name__ == "__main__":
    from backend.main import comfyui_file_target, install_comfyui_file

    installed = comfyui_file_target(ENCODER)
    if not installed.is_file() or installed.stat().st_size != ENCODER_SIZE:
        installed = install_comfyui_file(ENCODER)
    print(f"MiniMax H3 continuity encoder: {installed.name}")
