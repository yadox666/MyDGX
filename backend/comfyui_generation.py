"""Supported output controls for the managed visual workflows (not raw node limits)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OutputProfile:
    default_size: tuple[int, int]
    sizes: tuple[tuple[int, int], ...]
    default_frames: int | None = None
    frames: tuple[int, ...] = ()
    fps: int | None = None


@dataclass(frozen=True)
class OutputOverride:
    size: tuple[int, int] | None = None
    frames: int | None = None


IMAGE_PROFILE = OutputProfile((1024, 1024), (
    (768, 768), (768, 1344), (1344, 768), (1024, 1024), (1536, 1536),
))
H3_PROFILE = OutputProfile((960, 544), ((960, 544), (1280, 736)), 124, (124, 175), 24)
IMAGE_MODELS = frozenset({
    "z-image-turbo", "qwen-image-turbo", "qwen-image-uncensored", "ideogram-4.6", "ideogram-4.6-skin-texture",
    "flux3-klein", "flux1-schnell", "moss-image", "moss-image-uncensored",
})
VIDEO_PROFILES = {
    "minimax-h3-10eros": H3_PROFILE,
    "minimax-h3-10eros-ref2va": H3_PROFILE,
    "minimax-h3-extreme-realism": H3_PROFILE,
    "minimax-h3-natural-facial-motion": H3_PROFILE,
    "minimax-h3-continue": H3_PROFILE,
    "ltx-2.5": OutputProfile((1280, 704), ((1024, 576), (1280, 704), (1536, 832)), 121, (97, 121, 145), 24),
    "wan2.1-1.3b": OutputProfile((832, 480), ((768, 448), (832, 480), (960, 544)), 33, (33, 49, 81), 24),
    "wan2.2-t2v-a14b": OutputProfile((1280, 704), ((960, 544), (1280, 704)), 81, (65, 81, 97), 16),
}


def output_profile(kind: str, choice: dict[str, Any]) -> OutputProfile | None:
    model_id = choice.get("base") if choice.get("user") else choice.get("id")
    if kind == "image":
        return IMAGE_PROFILE if model_id in IMAGE_MODELS else None
    return VIDEO_PROFILES.get(model_id) if kind == "video" else None


def preference_key(kind: str, model_id: str) -> str:
    return f"comfyui.generation.{kind}.{model_id}"


def size_id(size: tuple[int, int]) -> str:
    return f"{size[0]}x{size[1]}"


def parse_override(profile: OutputProfile, resolution: str | None, frames: int | None) -> OutputOverride:
    size = None
    if resolution is not None:
        size = next((size for size in profile.sizes if size_id(size) == resolution), None)
        if size is None:
            raise ValueError("Resolución no disponible para este modelo")
    if frames is not None and (type(frames) is not int or frames not in profile.frames):
        raise ValueError("Duración no disponible para este modelo")
    if (
        size and frames and profile.default_frames
        and size[0] * size[1] > profile.default_size[0] * profile.default_size[1]
        and frames > profile.default_frames
    ):
        raise ValueError("Para aumentar la duración, usa la resolución original o una menor")
    return OutputOverride(size, frames)


def stored_override(profile: OutputProfile, raw: str | None) -> OutputOverride:
    if raw:
        try:
            values = json.loads(raw)
            if isinstance(values, dict):
                return parse_override(profile, values.get("resolution"), values.get("frames"))
        except (ValueError, TypeError):
            pass
    return OutputOverride()


def output_report(profile: OutputProfile, raw: str | None) -> dict[str, Any]:
    saved = stored_override(profile, raw)
    return {
        "resolution": size_id(saved.size) if saved.size else None,
        "frames": saved.frames,
        "default_size": profile.default_size,
        "default_frames": profile.default_frames,
        "sizes": profile.sizes,
        "frame_options": profile.frames,
        "fps": profile.fps,
    }
