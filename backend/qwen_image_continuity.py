"""Reference routing for the bundled Qwen-Image Omni image editor."""

import re
from typing import Any


MODEL_ID = "qwen-image-uncensored"
ALIAS = f"comfyui-image:{MODEL_ID}"
EDIT_WORKFLOW = "qwen-image-2.1-uncensored-edit-api.json"
MAX_REFERENCES = 3
_CHAT_IMAGE = re.compile(
    rf"^!\[{re.escape(ALIAS)}\]\(([^)\s]+)\)[ \t]*$",
    re.MULTILINE,
)
_INLINE_IMAGE = re.compile(r"data:image/(?:png|jpe?g|webp);base64,[A-Za-z0-9+/=]+")
# Open WebUI stores generated images as its own files; only its filter can read them back.
_STORED_IMAGE = re.compile(r"/api/v1/files/[0-9a-f-]{36}/content(?:\?[^#\s]*)?", re.IGNORECASE)


def is_model(model: dict[str, Any]) -> bool:
    return (
        model.get("model_ref") == MODEL_ID
        and (model.get("comfyui") or {}).get("image_workflow") == EDIT_WORKFLOW
    )


def previous_image(messages: Any) -> str:
    """Find the newest Qwen result, even if its stored URL still needs hydration."""
    if not isinstance(messages, list):
        return ""
    started = False
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "user":
            started = True
        elif started and role == "assistant":
            content = message.get("content")
            parts = (
                [part["text"] for part in content if isinstance(part, dict)
                 and part.get("type") == "text" and isinstance(part.get("text"), str)]
                if isinstance(content, list) else [content]
            )
            for text in reversed(parts):
                if isinstance(text, str) and (image := _CHAT_IMAGE.search(text)):
                    return image[1]
    return ""


def is_inline_image(source: str) -> bool:
    return bool(_INLINE_IMAGE.fullmatch(source))


def is_stored_image(source: str) -> bool:
    return bool(_STORED_IMAGE.fullmatch(source))


def add_references(workflow: dict[str, Any], names: list[str]) -> None:
    """Add the remaining reference slots; the first image is already wired by the stock graph."""
    encoder = next(node for node in workflow.values() if node["class_type"] == "TextEncodeQwenImage21")
    next_id = max(int(node_id) for node_id in workflow) + 1
    for slot, filename in enumerate(names, start=2):
        node_id = str(next_id)
        next_id += 1
        workflow[node_id] = {"class_type": "LoadImage", "inputs": {"image": filename}}
        encoder["inputs"][f"images.image_{slot}"] = [node_id, 0]
