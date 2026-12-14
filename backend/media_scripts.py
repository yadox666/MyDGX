"""Local, sequential image/video projects started from Open WebUI."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any


MAX_STEPS = 8
MAX_REFERENCES = 3
MAX_TEXT = 36_000
PROMPT_LIMIT = 4_000
SIGNING_FILE = Path(".local/share/mydgx/open-webui/.script-signing-key")
SIGNED_PREFIX = "--mydgx-script "
PREVIEW_LABEL = "Media script step"
_SCRIPT = re.compile(r"^(?:--|[–—―])script(?:[ \t]+(.*))?$", re.I)
_STEP = re.compile(r"^(?:--|[–—―])prompt[ \t]*(\d{1,2})(?:[ \t]+(.*))?$", re.I)
_EXPLICIT = {"image": "image", "imagen": "image", "video": "video", "vídeo": "video",
             "continue": "continue", "continuar": "continue"}
_MOTION = re.compile(
    r"\b(?:animate|(?:start|open) (?:on|from) (?:this|the) (?:still|image|frame)|"
    r"(?:anima|animar)|(?:empieza|comienza|parte) (?:desde|con) (?:esta|esa|la) (?:imagen|foto))\b", re.I,
)
_CONTINUE = re.compile(
    r"^(?:continue|extend|contin[uú]a|extiende|prolonga)\b[^.\n]{0,80}"
    r"\b(?:shot|scene|clip|video|vídeo|escena|plano)\b", re.I,
)
_NEW_VIDEO = re.compile(
    r"^(?:create|generate|make|crea|genera|haz)\s+(?:an?\s+|un\s+)?(?:short\s+|corto\s+)?(?:video|vídeo|clip)\b", re.I,
)
_IMAGE = re.compile(
    r"^(?:(?:change|edit|keep|remove|replace|add|retouch|refine|adjust|crop|"
    r"cambia|edita|quita|elimina|sustituye|añade|retoca|ajusta|recorta|mant[eé]n)\b|"
    r"(?:create|generate|make|crea|genera|haz)\s+(?:an?\s+|una?\s+)?"
    r"(?:image|picture|still|portrait|photo|imagen|foto|retrato)\b)", re.I,
)
_ID = re.compile(r"[A-Za-z0-9._:-]{1,160}")
MIME_SUFFIX = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "video/mp4": "mp4", "video/webm": "webm"}
IMAGE_MIMES = frozenset(mime for mime in MIME_SUFFIX if mime.startswith("image/"))
_ASSET = re.compile(r"(?:ref|step)-[0-9a-f]{32}\.(?:png|jpg|webp|mp4|webm)")
ALIASES = {
    "image": "comfyui-image:qwen-image-uncensored",
    "animate": "comfyui-video:minimax-h3-10eros",
    "video": "comfyui-video:minimax-h3-continue",
    "continue": "comfyui-video:minimax-h3-continue",
}


class ScriptError(ValueError):
    """A message safe to display in the chat."""


def looks_like_command(text: str) -> bool:
    first = text.split("\n", 1)[0].strip()
    return bool(_SCRIPT.fullmatch(first) or _STEP.fullmatch(first))


@dataclass(frozen=True)
class Command:
    action: str
    title: str = ""
    steps: tuple[dict[str, Any], ...] = ()
    number: int | None = None


def parse(text: str) -> Command:
    if not text.strip() or len(text) > MAX_TEXT:
        raise ScriptError("The script is empty or too long.")
    lines = text.strip().splitlines()
    header = _SCRIPT.fullmatch(lines[0].strip())
    if header:
        title = (header[1] or "").strip()
        fields = title.split(maxsplit=1)
        action, arg = (fields + ["", ""])[:2]
        if action.casefold() in {"run", "status", "retry", "show", "cancel"}:
            action = action.casefold()
            if any(line.strip() for line in lines[1:]) or (
                arg and (action not in {"show", "run"} or not re.fullmatch(r"[1-8]", arg.strip()))
            ) or (action == "show" and not arg):
                raise ScriptError("Use `--script run`, `--script status`, `--script retry`, `--script cancel` or `--script show 2`.")
            return Command(action, number=int(arg) if arg else None)
        if not title or len(title) > 120 or len(title.splitlines()) != 1:
            raise ScriptError("Start with `--script My project`, optionally followed by numbered prompts.")
        lines = lines[1:]
    else:
        title = ""
        if not _STEP.fullmatch(lines[0].strip()):
            raise ScriptError("Start with `--script My project` or a numbered `--prompt1`.")
    groups: list[tuple[int, str, list[str]]] = []
    for line in lines:
        if match := _STEP.fullmatch(line.strip()):
            groups.append((int(match[1]), match[2] or "", []))
        elif groups:
            groups[-1][2].append(line)
        elif line.strip():
            raise ScriptError("Put instructions after a numbered prompt, for example `--prompt1 Create a portrait`.")
    steps = []
    for number, first, rest in groups:
        clean = first.strip()
        fields = clean.split(maxsplit=1)
        hint, extra = (fields + ["", ""])[:2]
        # A lower-case hint is optional; leave natural sentences such as “Continue the shot” intact.
        kind = _EXPLICIT.get(hint, "")
        if kind:
            clean = extra
        prompt = "\n".join([clean, *rest]).strip()
        if number not in range(1, MAX_STEPS + 1) or not prompt or len(prompt) > PROMPT_LIMIT:
            raise ScriptError(f"Use steps 1–{MAX_STEPS}, each with a prompt of up to {PROMPT_LIMIT} characters.")
        steps.append({"number": number, "hint": kind, "prompt": prompt})
    if len({step["number"] for step in steps}) != len(steps):
        raise ScriptError("Give each prompt a different number.")
    return Command("new" if header else "update", title, tuple(steps))


def plan(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not steps:
        raise ScriptError("Add at least one numbered prompt first.")
    previous = ""
    result = []
    for number, step in enumerate(sorted(steps, key=lambda item: item["number"]), 1):
        if step["number"] != number:
            raise ScriptError(f"Add the missing `--prompt{number}` before running.")
        hint, text = step["hint"], step["prompt"]
        if hint == "continue" or (not hint and _CONTINUE.search(text)):
            if previous not in {"video", "animate", "continue"}:
                raise ScriptError(f"Step {number} needs a preceding video to continue.")
            kind = "continue"
        elif hint == "video" or (not hint and (_MOTION.search(text) or _NEW_VIDEO.search(text))):
            kind = "animate" if previous == "image" else "video"
            if not hint and _MOTION.search(text) and previous != "image":
                raise ScriptError(f"Step {number} asks to animate a still. Add an image step before it, or use `--prompt{number} video …` to start a new video.")
        elif hint == "image" or not previous or (previous == "image" and _IMAGE.search(text)):
            kind = "image"
        else:
            raise ScriptError(f"Is step {number} an `image`, `video` or `continue`? Add that word after `--prompt{number}` and run again.")
        result.append({**step, "kind": kind})
        previous = kind
    return result


def read_signed(token: str, images: list[str], key: bytes, now: float | None = None) -> dict[str, Any]:
    try:
        encoded, sep, signature = token.partition(".")
        if not sep or len(encoded) > MAX_TEXT * 6 or not re.fullmatch("[0-9a-f]{64}", signature):
            raise ValueError
        expected = hmac.new(key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        if len(key) != 32 or not hmac.compare_digest(expected, signature):
            raise ValueError
        values = json.loads(base64.b64decode(encoded, altchars=b"-_", validate=True))
        if not isinstance(values, dict) or type(values.get("time")) is not int:
            raise ValueError
        if abs((time.time() if now is None else now) - values["time"]) > 120:
            raise ValueError
        if any(not isinstance(values.get(field), str) or not _ID.fullmatch(values[field])
               for field in ("owner", "chat", "turn")):
            raise ValueError
        if not isinstance(values.get("text"), str) or len(values["text"]) > MAX_TEXT:
            raise ValueError
        models = values.get("models")
        if not isinstance(models, list) or len(models) > 3 or any(
            not isinstance(alias, str) or alias not in ALIASES.values() for alias in models
        ):
            raise ValueError
        if len(images) > MAX_REFERENCES or values.get("images") != [
            hashlib.sha256(url.encode("utf-8")).hexdigest() for url in images
        ]:
            raise ValueError
        return values
    except (ValueError, TypeError, binascii.Error, UnicodeError) as exc:
        raise ScriptError("The script request could not be verified. Send it again from a MyDGX chat.") from exc


class Store:
    """One current project per user/chat; prior projects and completed renders stay on disk."""

    def __init__(self, db: Any, directory: Path):
        self.db = db
        self.directory = directory

    def initialize(self) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS media_scripts (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                    owner TEXT NOT NULL, chat TEXT NOT NULL,
                    status TEXT NOT NULL, document TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS media_scripts_chat ON media_scripts(owner,chat,seq);
                CREATE INDEX IF NOT EXISTS media_scripts_queue ON media_scripts(status,seq);
                CREATE TABLE IF NOT EXISTS media_script_turns (
                    owner TEXT NOT NULL, chat TEXT NOT NULL, turn TEXT NOT NULL, script TEXT NOT NULL,
                    PRIMARY KEY(owner,chat,turn)
                );
            """)

    @contextmanager
    def write(self):
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    @staticmethod
    def record(row) -> dict[str, Any] | None:
        return {**json.loads(row["document"]), "id": row["id"], "status": row["status"]} if row else None

    def current(self, conn, owner: str, chat: str):
        return self.record(conn.execute(
            "SELECT id,status,document FROM media_scripts WHERE owner=? AND chat=? ORDER BY seq DESC LIMIT 1",
            (owner, chat),
        ).fetchone())

    def load(self, conn, script_id: str):
        return self.record(conn.execute("SELECT id,status,document FROM media_scripts WHERE id=?", (script_id,)).fetchone())

    def save(self, conn, script: dict[str, Any]) -> None:
        document = {key: value for key, value in script.items() if key not in {"id", "status"}}
        conn.execute("UPDATE media_scripts SET status=?,document=? WHERE id=?",
                     (script["status"], json.dumps(document, ensure_ascii=False), script["id"]))

    def asset(self, script_id: str, mime: str, data: bytes, *, reference: bool = False) -> str:
        folder = self.directory / str(uuid.UUID(script_id))
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        filename = f"{'ref' if reference else 'step'}-{uuid.uuid4().hex}.{MIME_SUFFIX[mime]}"
        # A filename is recorded only after the entire private file has been written.
        with open(folder / filename, "xb", opener=_private_file) as file:
            file.write(data)
        return filename

    def read(self, script_id: str, filename: str) -> tuple[str, bytes]:
        if not _ASSET.fullmatch(filename):
            raise ScriptError("The script media is unavailable.")
        mime = next(mime for mime, suffix in MIME_SUFFIX.items() if filename.endswith(f".{suffix}"))
        try:
            return mime, (self.directory / str(uuid.UUID(script_id)) / filename).read_bytes()
        except OSError as exc:
            raise ScriptError("The script media is unavailable. Reattach the source or rerender the step.") from exc

    def apply(self, owner: str, chat: str, turn: str, command: Command,
              references: tuple[tuple[str, bytes], ...], check_routes) -> tuple[dict[str, Any] | None, str]:
        with self.write() as conn:
            current = self.current(conn, owner, chat)
            if references and command.action != "new":
                raise ScriptError("Attach the reference photos to the `--script` message.")
            if command.action in {"status", "show"}:
                return current, ""
            seen = conn.execute(
                "SELECT script FROM media_script_turns WHERE owner=? AND chat=? AND turn=?", (owner, chat, turn),
            ).fetchone()
            if seen:
                return self.load(conn, seen["script"]), ""
            if current and current["status"] in {"queued", "running"}:
                if command.action != "cancel":
                    raise ScriptError("A script is already running here. Use `--script status` or `--script cancel`.")
                current["stop"] = True
                if current["status"] == "queued":
                    current["status"] = "paused"
                script = current
            elif command.action == "new":
                script_id = str(uuid.uuid4())
                assets = [self.asset(script_id, mime, content, reference=True) for mime, content in references]
                script = {
                    "id": script_id, "status": "draft", "title": command.title, "references": assets,
                    "steps": list(command.steps), "outputs": {}, "stop": False, "error": "",
                }
                conn.execute("INSERT INTO media_scripts(id,owner,chat,status,document) VALUES(?,?,?,?,?)",
                             (script_id, owner, chat, "draft", "{}"))
            elif current is None:
                raise ScriptError("Start a project with `--script My project` first.")
            else:
                script = current
                if command.action == "cancel":
                    raise ScriptError("There is no queued or running script to cancel.")
                if command.action == "update":
                    steps = {step["number"]: step for step in script["steps"]}
                    changed = []
                    for step in command.steps:
                        old = steps.get(step["number"], {})
                        if any(old.get(key) != value for key, value in step.items()):
                            changed.append(step["number"])
                            steps[step["number"]] = step
                    if changed:
                        # The plan is linear: changing a step also invalidates its downstream results.
                        script["steps"] = [step for _, step in sorted(steps.items())]
                        script["outputs"] = {key: value for key, value in script["outputs"].items() if int(key) < min(changed)}
                        script.update(status="draft", error="", stop=False)

            error = ""
            if command.action in {"run", "retry"} or (command.action == "new" and command.steps):
                try:
                    steps = plan(script["steps"])
                    pending = [step for step in steps if str(step["number"]) not in script["outputs"]]
                    limit = command.number or len(steps)
                    if limit > len(steps):
                        raise ScriptError(f"This script only has {len(steps)} steps.")
                    check_routes([step for step in pending if step["number"] <= limit])
                    script["steps"] = steps
                    if any(step["number"] <= limit for step in pending):
                        script.update(status="queued", limit=limit, stop=False, error="")
                    elif not pending:
                        script.update(status="complete", error="", stop=False)
                    else:
                        raise ScriptError("That step is already complete. Use `--script run` to continue.")
                except ScriptError as exc:
                    error = str(exc)
                    script["error"] = error
            self.save(conn, script)
            conn.execute("INSERT INTO media_script_turns(owner,chat,turn,script) VALUES(?,?,?,?)",
                         (owner, chat, turn, script["id"]))
            return script, error

    def claim(self) -> dict[str, Any] | None:
        # Idle polling only reads; recheck while holding the write lock before claiming.
        with closing(self.db.connect()) as conn:
            if not conn.execute("SELECT 1 FROM media_scripts WHERE status='queued' LIMIT 1").fetchone():
                return None
        with self.write() as conn:
            script = self.record(conn.execute(
                "SELECT id,status,document FROM media_scripts WHERE status='queued' ORDER BY seq LIMIT 1",
            ).fetchone())
            if script:
                script["status"] = "running"
                self.save(conn, script)
            return script

    def get(self, script_id: str) -> dict[str, Any]:
        with closing(self.db.connect()) as conn:
            return self.load(conn, script_id)

    def pause(self, script_id: str) -> dict[str, Any]:
        with self.write() as conn:
            script = self.load(conn, script_id)
            script.update(status="paused", stop=False)
            self.save(conn, script)
            return script

    def finish_step(self, script_id: str, number: int, filename: str) -> dict[str, Any]:
        with self.write() as conn:
            script = self.load(conn, script_id)
            script["outputs"][str(number)] = filename
            if len(script["outputs"]) == len(script["steps"]):
                script["status"] = "complete"
            elif script["stop"] or number >= script["limit"]:
                script["status"] = "paused"
                script["stop"] = False
            self.save(conn, script)
            return script

    def fail(self, script_id: str, error: str) -> None:
        with self.write() as conn:
            script = self.load(conn, script_id)
            script.update(status="failed", error=error)
            self.save(conn, script)

    def recover(self) -> None:
        with self.write() as conn:
            for row in conn.execute("SELECT id,status,document FROM media_scripts WHERE status='running'").fetchall():
                script = self.record(row)
                script.update(status="failed", error="The gateway restarted. Use `--script retry` to resume from the last saved step.")
                self.save(conn, script)


def _private_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def status_text(script: dict[str, Any] | None, error: str = "") -> str:
    if not script:
        return "No script in this chat yet. Send `--script My project` to start."
    count = len(script["outputs"])
    title = re.sub(r"([\\`*_{}\[\]()<>!&#|~])", r"\\\1", script["title"])
    lines = [f"**Media script: {title}** — {script['status']}, {count}/{len(script['steps'])} rendered."]
    for step in script["steps"]:
        number = step["number"]
        kind = step.get("kind") or step.get("hint") or "unplanned"
        link = f" — `--script show {number}`" if str(number) in script["outputs"] else ""
        lines.append(f"- Step {number}: {kind}{link}")
    detail = error or script.get("error")
    if detail:
        lines.append(detail)
    if script["status"] == "draft" and not detail:
        lines.append("Add numbered prompts, then send `--script run`.")
    elif script["status"] == "paused":
        lines.append("Send `--script run` to continue.")
    elif script["status"] in {"queued", "running"}:
        lines.append("Stopping after the current render." if script["stop"]
                     else "You can close the chat. Use `--script status` to check progress.")
    return "\n\n".join([lines[0], "\n".join(lines[1:])]).strip()
