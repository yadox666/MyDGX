"""Gateway commands for help and reference-based character turnaround sheets."""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend import qwen_image_continuity, scene_continuity


# Keep the sheet command in sync with both managed Open WebUI filters.
FORCE = r"(?:--|[–—―])(?:enhance|prompter|mejora)"
SHEET = r"(?:--|[–—―])(?P<sheet>reference-sheet-6b|ficha-personaje-6b|reference-sheet|character-sheet|ficha-personaje)"
PREFIX = re.compile(rf"^(?:(?:--?|[–—―])(?P<help>help|ayuda)|(?:{FORCE}\s+)?{SHEET})(?=\s|$)", re.I)
FORCE_PREFIX = re.compile(rf"^{FORCE}(?=\s|$)", re.I)
ATTACHED_FILES = re.compile(r"<attached_files\b[^>]*>.*?</attached_files>", re.I | re.S)
USER_QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
CHARACTER = re.compile(r"^(?:character|personaje)\s*:\s*", re.I)
SHEET_SIZE = (1536, 864)
SHEET_SIZES = {"turnaround": SHEET_SIZE, "6b": (1280, 1280)}
IDEOGRAM_EDIT = "ideogram-4.6-edit-api.json"
IDEOGRAM_EDITS = frozenset({IDEOGRAM_EDIT, "ideogram-4.6-skin-texture-edit-api.json"})
SHEET_WORKFLOWS = frozenset({qwen_image_continuity.EDIT_WORKFLOW, *IDEOGRAM_EDITS})


def parse(text: str) -> tuple[str, str, str] | None:
    text = text.strip()
    while attached := ATTACHED_FILES.match(text):
        text = text[attached.end():].lstrip()
    if not PREFIX.match(text) and (query := USER_QUERY.search(text)):
        text = query[1].strip()
    if match := PREFIX.match(text):
        name = (match["help"] or match["sheet"]).lower()
        description = text[match.end():].strip()
        if match["sheet"]:
            # The sheet owns the turn; a redundant prompter flag is not a character detail.
            return ("sheet", name, FORCE_PREFIX.sub("", description, count=1).lstrip())
        return ("help", name, description)
    return None


def sheet_layout(name: str) -> str:
    return "6b" if name.lower().endswith("-6b") else "turnaround"


def sheet_size(layout: bool | str) -> tuple[int, int]:
    """`True` is the original four-view sheet; a string names a layout from SHEET_SIZES."""
    return SHEET_SIZES.get(layout, SHEET_SIZE) if isinstance(layout, str) else SHEET_SIZE


def sheet_reference_limit(model: dict[str, Any]) -> int:
    workflow = (model.get("comfyui") or {}).get("image_workflow")
    if workflow not in SHEET_WORKFLOWS:
        return 0
    return qwen_image_continuity.MAX_REFERENCES if qwen_image_continuity.is_model(model) else 1


def sheet_prompt(description: str, reference_count: int, layout: str = "turnaround") -> str:
    description = CHARACTER.sub("", description, count=1).strip()
    identity = (
        "Show the exact same person in the attached image."
        if reference_count == 1 else
        "Show the exact same person as in Image 1. The other photos show that same person's "
        "appearance from other angles; use them only to clarify identity and details."
    )
    appearance = (
        f"Character specification (overrides the reference outfit, accessories, or expression where requested; "
        f"preserve the person's identity): {description}"
        if description else
        "Preserve the reference outfit and its construction. If it is a swimsuit, keep its straps visible "
        "in the back view. Use a neutral catalog expression and no additional accessories."
    )
    if layout == "6b":
        return f"""Create a photorealistic character reference sheet for image and video generation. {identity}

Use a square canvas divided into a grid of six equal panels, three columns by two rows, separated by thin straight white gutters. Every panel uses the same plain medium-gray studio backdrop. Each column shows one viewing angle; the bottom panel is a close-up of the figure above it.

Top row, full body from the crown of the head to the soles of the feet, at the same scale and on a shared floor line:
1. Front view: face, shoulders, hips, and feet point directly toward the camera.
2. Exact side profile: nose and toes point toward the left edge of the image. Keep the head and torso aligned in profile.
3. Straight back view: face and body point directly away from the camera, with shoulders level.

Bottom row, close-up from the top of the head to mid-chest, with the head at the same size in all three panels:
4. Front close-up: face straight toward the camera, eyes looking into the lens.
5. Side profile close-up facing the left edge of the image, matching panel 2.
6. Back close-up showing the back of the head, the hair, and the shoulders, matching panel 3.

Use the same relaxed standing pose in every full-body view, with arms naturally at the sides and weight evenly distributed. Keep facial features, body proportions, skin tone, hairline, hair length and texture, and outfit construction consistent across all six panels.
{appearance}

Use soft, even studio lighting, natural skin texture, and minimal perspective distortion. Neutral studio catalog photography. No text, labels, numbers, logos, props, cropped feet in the top row, or pose changes."""
    return f"""Create a photorealistic full-body character turnaround sheet for image and video generation. {identity}

Show four evenly spaced views across a single 16:9 canvas. Use one continuous pale gray studio backdrop and floor, with no visible panel dividers. Arrange the four views from left to right without overlapping them:
1. Straight front view: face, shoulders, hips, and feet point directly toward the camera.
2. Exact side profile: nose and toes point toward the left edge of the image. Keep the head and torso aligned in profile.
3. Front three-quarter view: rotate the entire body about 45 degrees toward the right edge of the image, with the face turned in the same direction. Both eyes remain visible.
4. Straight back view: face and body point directly away from the camera, with shoulders level.

Use the same relaxed standing pose in every view, with arms naturally at the sides and weight evenly distributed. Show each figure from the crown of the head to the soles of the feet, at the same scale, with a shared floor line and clear space between silhouettes. Keep facial features, body proportions, skin tone, hair length and texture, and outfit construction consistent across all four views.
{appearance}

Use soft, even studio lighting, subtle contact shadows beneath the feet, natural skin texture, and minimal perspective distortion. Neutral studio catalog photography. No text, labels, borders, logos, props, cropped feet, or pose changes."""


# The catalog is informational: a workflow can be listed here without being installed or active.
# Keep one entry per shipped image/video recipe. A test checks coverage against the manifests.
IMAGE_HELP = {
    "qwen-image-uncensored": (
        "0–3 fotos: la primera fija la identidad o la edición; las demás aportan ángulos. Sin adjuntos, reedita su última imagen en la rama del chat. Alternativa: un vídeo solo, del que toma el primer fotograma.",
        "0–3 photos: the first anchors identity or the edit; the others add angles. With no upload it edits its latest image in the chat branch. Alternatively, upload one video alone to use its first frame.",
    ),
    "ideogram-4.6": (
        "0–1 foto para editar una composición; útil para carteles y tipografía. No reutiliza automáticamente imágenes anteriores.",
        "0–1 photo for layout edits; good for posters and typography. No automatic reuse of prior images.",
    ),
    "ideogram-4.6-skin-texture": (
        "0–1 foto. Retratos con textura natural de piel; el perfil añade `skntxtr`. Con foto, edita esa imagen con el LoRA más suave. No reutiliza automáticamente imágenes anteriores.",
        "0–1 photo. Portraits with natural skin texture; the profile adds `skntxtr`. With a photo it edits that image with a lighter LoRA. No automatic reuse of prior images.",
    ),
    "z-image-turbo": ("Solo texto. Bocetos rápidos de sujetos y composición.", "Text only. Quick subject and composition drafts."),
    "qwen-image-turbo": ("Solo texto. Composiciones con detalle; usa Omni para editar.", "Text only. Detailed compositions; use Omni to edit."),
    "moss-image": ("Solo texto. Diseños con texto e infografías.", "Text only. Text-heavy layouts and infographics."),
    "moss-image-uncensored": ("Solo texto. Retrato fotográfico; no conserva identidad con adjuntos.", "Text only. Photographic portraits; no attachment-based identity."),
    "flux3-klein": ("Solo texto. Estilo, iluminación y dirección artística.", "Text only. Style, lighting and art direction."),
    "flux1-schnell": ("Solo texto. Pruebas rápidas de composición.", "Text only. Fast composition drafts."),
}
VIDEO_HELP = {
    "ltx-2.5": ("0–1 imagen como fotograma inicial; movimiento y audio.", "0–1 image as the opening frame; motion and audio."),
    "minimax-h3-10eros": ("0–1 imagen como fotograma inicial; también genera desde texto.", "0–1 image as the opening frame; also generates from text."),
    "minimax-h3-10eros-ref2va": (
        "0–2 fotos: `Picture 1` para la persona y `Picture 2` para el lugar. No usa vídeos de referencia ni continúa el chat.",
        "0–2 photos: `Picture 1` for the person, `Picture 2` for the location. No reference video or automatic continuation.",
    ),
    "minimax-h3-extreme-realism": ("0–1 imagen inicial; variante LoRA para planos realistas.", "0–1 opening still; LoRA variant for realistic shots."),
    "minimax-h3-natural-facial-motion": (
        "0–1 imagen como fotograma inicial. LoRA para mirada y parpadeos en primeros planos; sin vídeo de referencia ni continuación automática.",
        "0–1 image as the opening frame. LoRA for gaze and blinking in close-ups; no reference video or automatic continuation.",
    ),
    "wan2.1-1.3b": ("Solo texto, sin audio. Bocetos rápidos de movimiento.", "Text only, no audio. Quick motion sketches."),
    "wan2.2-t2v-a14b": ("Solo texto, sin audio. Más pesado que Wan 2.1.", "Text only, no audio. Heavier than Wan 2.1."),
}
COMMAND_HELP = (
    ("`--help` / `-ayuda`", "Muestra esta guía sin llamar al modelo.", "Show this guide without calling the model."),
    ("`--raw <prompt>`", "Genera con el texto tal cual, sin mejorarlo.", "Render the prompt as written, without enhancement."),
    ("`--enhance` / `--prompter` / `--mejora <prompt>`", "Fuerza la mejora del prompt para este turno.", "Force prompt enhancement for this turn."),
    ("`--texto` / `--text <prompt>`", "En un modelo de vídeo con fotograma inicial, genera solo desde el texto. Sin esta opción ni foto adjunta, parte de lo último del chat: la última imagen o el último fotograma del vídeo anterior.", "On an opening-frame video model, render from the text alone. Without it or an attached photo, it starts from the newest visual in the chat: the last image or the previous clip's last frame."),
    ("`--translate` / `--traduce <texto>` (`/translate`, `/traduce`)", "Detecta español o inglés y traduce al otro idioma sin generar medios.", "Detect Spanish or English and translate to the other language without rendering."),
    ("`--reference-sheet` / `--character-sheet` / `--ficha-personaje`", "Genera una ficha 16:9 con cuatro vistas sin usar el prompter. Adjunta 1–3 fotos en Omni o 1 en Ideogram. Opcional: `personaje: …`.", "Render a four-view 16:9 sheet without the prompter. Attach 1–3 photos in Omni or one in Ideogram. Optional: `character: …`."),
    ("`--reference-sheet-6b` / `--ficha-personaje-6b`", "Ficha cuadrada de seis paneles: arriba, cuerpo entero de frente, perfil y espalda; abajo, primeros planos de esos tres ángulos. Mismas fotos y `personaje: …` que la ficha normal.", "Square six-panel sheet: full-body front, profile and back on top, close-ups of those three angles below. Same photos and `character: …` as the regular sheet."),
    ("`--script <título>` + `--prompt1` … `--prompt8`", "En un chat guardado, encadena imágenes y vídeos. Adjunta las fotos originales al mensaje `--script`.", "In a saved chat, chain images and clips. Attach the original photos to the `--script` message."),
    ("`--script run [N]`, `--script status`, `--script retry`, `--script show N`, `--script cancel`", "Ejecuta, consulta, reintenta, muestra un paso o pausa el proyecto.", "Run, check status, retry, show a step, or pause the project."),
)


@lru_cache(maxsize=1)
def catalog_names() -> dict[str, str]:
    directory = Path(__file__).resolve().parent.parent / "config" / "comfyui"
    names = {}
    for kind in ("image", "video"):
        try:
            catalog = json.loads((directory / f"{kind}-models.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        names.update((model["id"], model["name"]) for model in catalog["models"])
    return names


def help_text(language: str) -> str:
    es = language == "es"
    names = catalog_names()
    lines = ["## Comandos de MyDGX" if es else "## MyDGX commands"]
    lines.extend(f"- {command}: {spanish if es else english}" for command, spanish, english in COMMAND_HELP)
    lines += ["", "## Modelos visuales" if es else "## Visual models"]
    lines.append(
        "Estos son los workflows de MyDGX; en el selector verás los instalados y activos."
        if es else "These are the MyDGX workflows; the picker shows the installed, active ones."
    )
    for heading, items in (("Imagen" if es else "Image", IMAGE_HELP), ("Vídeo" if es else "Video", VIDEO_HELP)):
        lines += ["", f"### {heading}"]
        lines.extend(f"- **{names.get(model, model)}:** {details[0 if es else 1]}" for model, details in items.items())
    lines.append(
        "- **MiniMax H3 · Continuar escena:** 0–3 fotos de identidad y un vídeo opcional como guía temporal. "
        "Sin nuevo vídeo, reutiliza el último clip compatible de la rama. Requiere Ref2VA y su encoder opcional."
        if es else
        f"- **{scene_continuity.NAME}:** 0–3 identity photos and one optional video as a motion guide. "
        "Without a new clip it reuses the latest compatible clip in the branch. Requires Ref2VA and its optional encoder."
    )
    lines += ["", (
        "Para animar una ficha, recorta una sola vista y adjúntala como fotograma inicial; no animes la ficha entera."
        if es else "To animate a sheet, crop one view and attach it as the opening frame; don't animate the full sheet."
    )]
    return "\n".join(lines)
