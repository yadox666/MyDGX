#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

ROOT="${1:-}"
GATEWAY_PORT="${2:-4000}"
OPENWEBUI_VERSION="${3:-0.13.4}"
SEARXNG_QUERY_URL="${4:-}"
COMFYUI_WORKFLOW_FILE="${5:-}"
COMFYUI_NODES_FILE="${6:-}"
MYDGX_TOOL_API_KEY="${7:-}"
MYDGX_PORT="${8:-8088}"
DOCLING_URL="${9:-}"
DOCLING_KEY_FILE="${10:-}"
SPEECH_TO_TEXT="${11:-0}"
TEXT_TO_SPEECH="${12:-0}"

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}

[[ -n "$ROOT" && "$ROOT" == /* && -x "$ROOT/.venv/bin/python" ]] ||
  fail "La instalación de MyDGX no está preparada." "The MyDGX installation is not ready."
[[ "$GATEWAY_PORT" =~ ^[0-9]+$ ]] && ((GATEWAY_PORT >= 1 && GATEWAY_PORT <= 65535)) ||
  fail "El puerto del gateway no es válido." "The gateway port is not valid."
[[ -z "$OPENWEBUI_VERSION" || "$OPENWEBUI_VERSION" =~ ^[A-Za-z0-9._+-]+$ ]] ||
  fail "La versión de Open WebUI no es válida." "The Open WebUI version is not valid."
[[ -z "$SEARXNG_QUERY_URL" || "$SEARXNG_QUERY_URL" =~ ^http://127\.0\.0\.1:[0-9]+/search$ ]] ||
  fail "La URL local de SearXNG no es válida." "The local SearXNG URL is not valid."
[[ -z "$COMFYUI_WORKFLOW_FILE" ||
   ( "$COMFYUI_WORKFLOW_FILE" == /* && -f "$COMFYUI_WORKFLOW_FILE" && ! -L "$COMFYUI_WORKFLOW_FILE" ) ]] ||
  fail "El workflow de ComfyUI no es válido." "The ComfyUI workflow is not valid."
[[ -z "$COMFYUI_NODES_FILE" ||
   ( "$COMFYUI_NODES_FILE" == /* && -f "$COMFYUI_NODES_FILE" && ! -L "$COMFYUI_NODES_FILE" ) ]] ||
  fail "El mapa de nodos de ComfyUI no es válido." "The ComfyUI node map is not valid."
[[ -z "$MYDGX_TOOL_API_KEY" || "$MYDGX_TOOL_API_KEY" =~ ^[A-Za-z0-9_-]{32,}$ ]] ||
  fail "La credencial de herramientas no es válida." "The tool credential is not valid."
[[ "$MYDGX_PORT" =~ ^[0-9]+$ ]] && ((MYDGX_PORT >= 1 && MYDGX_PORT <= 65535)) ||
  fail "El puerto de MyDGX no es válido." "The MyDGX port is not valid."
[[ -z "$DOCLING_URL" || "$DOCLING_URL" =~ ^http://127\.0\.0\.1:[0-9]+$ ]] ||
  fail "La URL local de Docling no es válida." "The local Docling URL is not valid."
[[ -z "$DOCLING_URL" || ( "$DOCLING_KEY_FILE" == /* && -f "$DOCLING_KEY_FILE" && ! -L "$DOCLING_KEY_FILE" ) ]] ||
  fail "Falta la clave local de Docling." "The local Docling key is missing."
[[ "$SPEECH_TO_TEXT" =~ ^[01]$ && "$TEXT_TO_SPEECH" =~ ^[01]$ ]] ||
  fail "Los indicadores de voz deben valer 0 o 1." "The speech flags must be 0 or 1."

OPENWEBUI_ROOT="$HOME/.local/share/mydgx/open-webui"
VENV="$OPENWEBUI_ROOT/venv"
DATA_DIR="$OPENWEBUI_ROOT/data"
ENV_FILE="$OPENWEBUI_ROOT/open-webui.env"
mkdir -p "$OPENWEBUI_ROOT" "$DATA_DIR"
chmod 0700 "$OPENWEBUI_ROOT" "$DATA_DIR"

force_install="${MYDGX_FORCE_INSTALL:-0}"
[[ "$force_install" =~ ^[01]$ ]] || fail "MYDGX_FORCE_INSTALL debe valer 0 o 1." "MYDGX_FORCE_INSTALL must be 0 or 1."
fingerprint="$(
  {
    printf 'open-webui=%s\n' "${OPENWEBUI_VERSION:-latest-installed}"
    python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'
  } | sha256sum | cut -d' ' -f1
)"
installed_fingerprint=""
[[ -f "$OPENWEBUI_ROOT/.install-fingerprint" ]] &&
  installed_fingerprint="$(cat "$OPENWEBUI_ROOT/.install-fingerprint")"
install_required=0
if [[ "$force_install" == "1" ||
      ! -x "$VENV/bin/python" ||
      ! -x "$VENV/bin/open-webui" ||
      "$fingerprint" != "$installed_fingerprint" ]]; then
  install_required=1
fi
if [[ "$install_required" == "0" ]] &&
   ! "$VENV/bin/python" -c 'import open_webui' >/dev/null 2>&1; then
  install_required=1
fi

if [[ ! -x "$VENV/bin/python" ]]; then
  python3 -m venv "$VENV"
fi
if [[ "$install_required" == "1" ]]; then
  "$VENV/bin/python" -m pip install --upgrade pip
  package="open-webui"
  [[ -z "$OPENWEBUI_VERSION" ]] || package="open-webui==$OPENWEBUI_VERSION"
  "$VENV/bin/python" -m pip install "$package"
  printf '%s\n' "$fingerprint" >"$OPENWEBUI_ROOT/.install-fingerprint"
else
  say "Open WebUI ya está preparado; se omite la instalación pip." "Open WebUI is already ready; skipping pip install."
fi
[[ -x "$VENV/bin/open-webui" ]] ||
  fail "La instalación no creó el ejecutable open-webui." "The installation did not create the open-webui executable."
"$VENV/bin/python" -c 'import open_webui'

PROMPTER_FILTER_FILE="$ROOT/config/openwebui/mydgx-prompter-filter.py"
[[ -f "$PROMPTER_FILTER_FILE" && ! -L "$PROMPTER_FILTER_FILE" ]] ||
  fail "No se encontró el Filter Enhance prompt de Open WebUI." "The Open WebUI Enhance prompt Filter was not found."
SCENE_UPLOAD_FILTER_FILE="$ROOT/config/openwebui/mydgx-scene-upload-filter.py"
[[ -f "$SCENE_UPLOAD_FILTER_FILE" && ! -L "$SCENE_UPLOAD_FILTER_FILE" ]] ||
  fail "No se encontró el Filter de vídeo de origen de Open WebUI." "The Open WebUI source-video Filter was not found."
TRANSLATE_FILTER_FILE="$ROOT/config/openwebui/mydgx-translate-filter.py"
[[ -f "$TRANSLATE_FILTER_FILE" && ! -L "$TRANSLATE_FILTER_FILE" ]] ||
  fail "No se encontró el Filter de traducción de Open WebUI." "The Open WebUI translation Filter was not found."
MEDIA_SCRIPT_FILTER_FILE="$ROOT/config/openwebui/mydgx-media-script-filter.py"
[[ -f "$MEDIA_SCRIPT_FILTER_FILE" && ! -L "$MEDIA_SCRIPT_FILTER_FILE" ]] ||
  fail "No se encontró el Filter de guiones multimedia de Open WebUI." "The Open WebUI media script Filter was not found."

MYDGX_APP_ENV="$ROOT/.env" PYTHONPATH="$ROOT" "$ROOT/.venv/bin/python" - \
  "$ENV_FILE" \
  "$DATA_DIR" \
  "$GATEWAY_PORT" \
  "$SEARXNG_QUERY_URL" \
  "$COMFYUI_WORKFLOW_FILE" \
  "$COMFYUI_NODES_FILE" \
  "$MYDGX_TOOL_API_KEY" \
  "$MYDGX_PORT" \
  "$DOCLING_URL" \
  "$DOCLING_KEY_FILE" \
  "$SPEECH_TO_TEXT" \
  "$TEXT_TO_SPEECH" \
  "$PROMPTER_FILTER_FILE" \
  "$SCENE_UPLOAD_FILTER_FILE" \
  "$TRANSLATE_FILTER_FILE" \
  "$MEDIA_SCRIPT_FILTER_FILE" <<'PY'
import json
import os
import pathlib
import secrets
import shlex
import sqlite3
import sys
from contextlib import closing

from backend.media_scripts import SIGNING_FILE
from backend.openwebui_prompts import apply_workspace_prompts
from backend.openwebui_suggestions import suggestions_for

# Bump when the chat defaults below change, so existing installs receive them once.
CHAT_DEFAULTS_VERSION = "1"
SUGGESTIONS_VERSION = "2"
WORKSPACE_PROMPTS_VERSION = "1"
# Bump when the image defaults below change.
IMAGE_DEFAULTS_VERSION = "1"
# Bump when the native video defaults below change.
VIDEO_DEFAULTS_VERSION = "1"
# Bump when the document defaults below change.
DOCUMENT_DEFAULTS_VERSION = "1"
# Bump when the audio defaults below change.
AUDIO_DEFAULTS_VERSION = "1"
# Bump when the managed Enhance prompt Filter changes.
PROMPTER_FILTER_VERSION = "21"
PROMPTER_FILTER_ID = "mydgx-prompter"
# Fixed gateway aliases for the resident Whisper and TTS services (AUDIO_STT_ALIAS / AUDIO_TTS_ALIAS in backend/gateway.py).
STT_MODEL = "mydgx-stt"
TTS_MODEL = "mydgx-tts"
TTS_VOICE = "default"
# Open WebUI generates through the gateway alias, so the model chosen in MyDGX → Engines applies here too.
IMAGE_CONNECTION_ID = "mydgx-gateway"
IMAGE_MODEL = "comfyui-image"
LEGACY_IMAGE_MODEL = "flux1-schnell-fp8.safetensors"
VIDEO_CONNECTION_ID = "mydgx-gateway"
VIDEO_MODEL = "comfyui-video"


def json_object(raw: object) -> dict:
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def with_tool_approval(settings: dict) -> dict:
    params = settings.get("params") if isinstance(settings.get("params"), dict) else {}
    return {**settings, "params": {"tool_approval_mode": "ask", **params}}


def with_web_search(metadata: dict) -> dict:
    features = metadata.get("defaultFeatureIds")
    features = [item for item in features if isinstance(item, str)] if isinstance(features, list) else []
    return {**metadata, "defaultFeatureIds": features if "web_search" in features else [*features, "web_search"]}


def apply_chat_defaults(database: pathlib.Path, web_search: bool) -> None:
    """Existing installs keep their saved Admin settings over the environment, so the defaults go into the database."""
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "config" in tables and {"key", "value"} <= {row[1] for row in connection.execute("PRAGMA table_info(config)")}:
            def update(key: str, change) -> None:
                row = connection.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
                if row is not None:
                    connection.execute("UPDATE config SET value=? WHERE key=?", (json.dumps(change(row[0])), key))

            update("chat.tool_permissions.enable", lambda _value: True)
            update("ui.default_interface_settings", lambda value: with_tool_approval(json_object(value)))
            if web_search:
                update("models.default_metadata", lambda value: with_web_search(json_object(value)))
        if "user" in tables and "settings" in {row[1] for row in connection.execute("PRAGMA table_info(user)")}:
            for user_id, raw in connection.execute("SELECT id, settings FROM user").fetchall():
                settings = json_object(raw)
                ui = json_object(settings.get("ui"))
                settings["ui"] = with_tool_approval(ui)
                connection.execute("UPDATE user SET settings=? WHERE id=?", (json.dumps(settings), user_id))
        connection.commit()


def with_prompter_default_filter(metadata: dict) -> dict:
    """New chats start with Enhance prompt selected; users can still disconnect it in the + menu."""
    defaults = metadata.get("defaultFilterIds")
    defaults = [item for item in defaults if isinstance(item, str)] if isinstance(defaults, list) else []
    if PROMPTER_FILTER_ID not in defaults:
        defaults = [*defaults, PROMPTER_FILTER_ID]
    return {**metadata, "defaultFilterIds": defaults}


def with_editable_suggestions(settings: dict) -> dict:
    # Open WebUI would otherwise submit a starter immediately, before the user can attach a photo.
    return {"insertSuggestionPrompt": True, **settings}


def localized_prompt_suggestions(starters: dict) -> dict:
    return {"es": {"suggestion_prompts": starters["es"]}}


def seed_first_run_suggestions(database: pathlib.Path, starters: dict) -> None:
    # Open WebUI imports this on first startup, before seeding its defaults. The localized
    # suggestions have no environment variable; do not overwrite a pending config import.
    try:
        with database.with_name("config.json").open("x", encoding="utf-8") as file:
            json.dump({"ui.prompt_suggestions_i18n": localized_prompt_suggestions(starters)}, file, ensure_ascii=False)
    except FileExistsError:
        pass


def apply_prompt_suggestions(database: pathlib.Path, starters: dict) -> bool:
    with closing(sqlite3.connect(database, timeout=30)) as connection, connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(config)")}
        if not {"key", "value"} <= columns:
            return False
        defaults = connection.execute(
            "SELECT value FROM config WHERE key='ui.default_interface_settings'"
        ).fetchone()
        for key, value in {
            "ui.prompt_suggestions": starters["en"],
            "ui.prompt_suggestions_i18n": localized_prompt_suggestions(starters),
            "ui.default_interface_settings": with_editable_suggestions(json_object(defaults[0] if defaults else None)),
        }.items():
            connection.execute(
                "INSERT INTO config(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
    return True


def upsert_managed_filter(connection, tables, filter_id, name, source, meta, valves, *, preserve_settings=False) -> bool:
    if "function" not in tables:
        return False
    columns = {row[1] for row in connection.execute("PRAGMA table_info(function)")}
    required = {"id", "user_id", "name", "type", "content", "meta", "valves", "is_active", "is_global", "updated_at", "created_at"}
    if not required <= columns:
        return False
    if preserve_settings:
        row = connection.execute("SELECT valves FROM function WHERE id=?", (filter_id,)).fetchone()
        if row:
            valves = {**valves, **json_object(row[0]), "gateway_url": valves["gateway_url"]}
    owner = ""
    if "user" in tables:
        row = connection.execute("SELECT id FROM user WHERE role='admin' ORDER BY created_at ASC LIMIT 1").fetchone()
        if row:
            owner = str(row[0])
    now = int(__import__("time").time())
    connection.execute(
        """
        INSERT INTO function(
            id, user_id, name, type, content, meta, valves, is_active, is_global, updated_at, created_at
        ) VALUES (?, ?, ?, 'filter', ?, ?, ?, 1, 1, ?, ?)
        ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id, name=excluded.name,
            type=excluded.type, content=excluded.content, meta=excluded.meta, valves=excluded.valves,
            is_active=CASE WHEN ? THEN function.is_active ELSE 1 END,
            is_global=CASE WHEN ? THEN function.is_global ELSE 1 END, updated_at=excluded.updated_at
        """,
        (filter_id, owner, name, source, json.dumps(meta, ensure_ascii=False),
         json.dumps(valves, ensure_ascii=False), now, now, preserve_settings, preserve_settings),
    )
    return True


def apply_scene_upload_filter(database: pathlib.Path, gateway_url: str, source: str) -> bool:
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        installed = upsert_managed_filter(
            connection, tables, "mydgx-scene-upload", "MyDGX Scene video upload", source,
            {"description": "Use the last saved Omni image for edits, or a chat video as an H3 guide or Omni reference frame.",
             "manifest": {"mydgx": True, "version": "1.2.3"}},
            {"gateway_url": gateway_url.rstrip("/")},
        )
        connection.commit()
        return installed


def apply_translate_filter(database: pathlib.Path, gateway_url: str, source: str) -> bool:
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        installed = upsert_managed_filter(
            connection, tables, "mydgx-translate", "MyDGX Translate", source,
            {"description": "Handle --translate and --traduce in MyDGX gateway chats.",
             "manifest": {"mydgx": True, "version": "1.0"}},
            {"gateway_url": gateway_url.rstrip("/")},
        )
        connection.commit()
        return installed


def apply_media_script_filter(database: pathlib.Path, gateway_url: str, source: str) -> None:
    with closing(sqlite3.connect(database, timeout=30)) as connection, connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if upsert_managed_filter(
            connection, tables, "mydgx-media-script", "MyDGX Media Scripts", source,
            {"description": "Run numbered image and video prompts in a MyDGX gateway chat.",
             "manifest": {"mydgx": True, "version": "1.0"}},
            {"gateway_url": gateway_url.rstrip("/")},
        ):
            key = pathlib.Path.home() / SIGNING_FILE
            key.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            try:
                fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                if key.is_symlink() or not key.is_file() or key.stat().st_mode & 0o077 or key.stat().st_size != 32:
                    raise ValueError("Invalid local signing file for MyDGX Media Scripts")
            else:
                with os.fdopen(fd, "wb") as file:
                    file.write(secrets.token_bytes(32))


def apply_prompter_filter(database: pathlib.Path, gateway_url: str, source: str) -> bool:
    """Install or refresh the managed Filter that rewrites multimedia prompts via /v1/prompter."""
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        meta = {
            "description": "Enhance multimedia prompts automatically. MyDGX visual chat commands work even when this filter is off: --raw skips it; --enhance, --prompter and --mejora force it for one turn.",
            "manifest": {"mydgx": True, "version": PROMPTER_FILTER_VERSION},
        }
        valves = {
            "enabled": True,
            "target": "auto",
            "preserve_identity": True,
            "show_thinking": True,
            "gateway_url": gateway_url.rstrip("/"),
        }
        if not upsert_managed_filter(
            connection, tables, PROMPTER_FILTER_ID, "MyDGX Enhance prompt", source, meta, valves,
            preserve_settings=True,
        ):
            return False
        # Seed "start enabled in new chats" so toggleable Enhance prompt still defaults ON.
        if "config" in tables and {"key", "value"} <= {
            row[1] for row in connection.execute("PRAGMA table_info(config)")
        }:
            row = connection.execute(
                "SELECT value FROM config WHERE key=?", ("models.default_metadata",)
            ).fetchone()
            if row is not None:
                connection.execute(
                    "UPDATE config SET value=? WHERE key=?",
                    (
                        json.dumps(with_prompter_default_filter(json_object(row[0]))),
                        "models.default_metadata",
                    ),
                )
            else:
                connection.execute(
                    "INSERT INTO config(key, value) VALUES (?, ?)",
                    (
                        "models.default_metadata",
                        json.dumps(with_prompter_default_filter({})),
                    ),
                )
        if "model" in tables and {"id", "meta"} <= {
            row[1] for row in connection.execute("PRAGMA table_info(model)")
        }:
            for model_id, raw_meta in connection.execute("SELECT id, meta FROM model").fetchall():
                connection.execute(
                    "UPDATE model SET meta=? WHERE id=?",
                    (
                        json.dumps(
                            with_prompter_default_filter(json_object(raw_meta)),
                            ensure_ascii=False,
                        ),
                        model_id,
                    ),
                )
        connection.commit()
    print(
        "MyDGX Enhance prompt Filter instalado."
        if os.environ.get("MYDGX_LANGUAGE") == "es"
        else "MyDGX Enhance prompt Filter installed."
    )
    return True


def gateway_image_connection(gateway_url: str) -> dict:
    return {
        "id": IMAGE_CONNECTION_ID,
        "name": "MyDGX",
        "type": "openai",
        "url": gateway_url,
        "key": "",
        "config": {
            "enable": True,
            "capabilities": {"image_generation": True, "image_edit": False},
            "model_ids": [IMAGE_MODEL],
            "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
            "auth_type": "none",
            "headers": {},
            "size": "1024x1024",
            "edit_size": "",
            "steps": None,
            "api_version": "",
            "params": {},
            "endpoint_method": "",
            "workflow": "",
            "nodes": [],
            "edit_workflow": "",
            "edit_nodes": [],
        },
    }


def apply_image_defaults(database: pathlib.Path, gateway_url: str) -> None:
    """Move MyDGX's own FLUX.1 ComfyUI connection to the gateway; connections an admin added stay as they are."""
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "config" not in tables:
            return
        def read(key: str):
            row = connection.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
            try:
                return json.loads(row[0]) if row else None
            except ValueError:
                return None

        def write(key: str, value) -> None:
            connection.execute("UPDATE config SET value=? WHERE key=?", (json.dumps(value), key))

        connections = read("images.connections")
        if isinstance(connections, list):
            ours = [
                item for item in connections
                if isinstance(item, dict) and item.get("type") == "comfyui"
                and str(item.get("url") or "").rstrip("/") == "http://127.0.0.1:8188"
            ]
            for item in ours:
                item.setdefault("config", {})["enable"] = False
            connections = [item for item in connections if not (isinstance(item, dict) and item.get("id") == IMAGE_CONNECTION_ID)]
            connections.append(gateway_image_connection(gateway_url))
            write("images.connections", connections)
            default = str(read("image_generation.default_model") or "")
            if not default or default.endswith(f":{LEGACY_IMAGE_MODEL}") or default.split(":", 1)[0] in {item.get("id") for item in ours}:
                write("image_generation.default_model", f"{IMAGE_CONNECTION_ID}:{IMAGE_MODEL}")
        elif read("image_generation.model") in {LEGACY_IMAGE_MODEL, ""}:
            # Not migrated to connections yet: Open WebUI builds them from these keys on its next start.
            write("image_generation.engine", "openai")
            write("image_generation.model", IMAGE_MODEL)
            write("image_generation.openai.api_base_url", gateway_url)
            write("image_generation.openai.api_key", "")
        connection.commit()


def gateway_video_connection(gateway_url: str) -> dict:
    return {
        "id": VIDEO_CONNECTION_ID,
        "name": "MyDGX",
        "type": "openai",
        "url": gateway_url,
        "key": "",
        "config": {
            "enable": True,
            "model_ids": [VIDEO_MODEL],
            "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
            "provider": "",
            "auth_type": "none",
            "headers": {},
            "size": "",
            "seconds": None,
            "api_version": "",
            "params": {},
        },
    }


def apply_video_defaults(database: pathlib.Path, gateway_url: str) -> None:
    """Add MyDGX's native video connection without replacing administrator-created connections."""
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "config" not in tables:
            return
        columns = {row[1] for row in connection.execute("PRAGMA table_info(config)")}
        if not {"key", "value"} <= columns:
            return

        def read(key: str):
            row = connection.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
            try:
                return json.loads(row[0]) if row else None
            except (TypeError, ValueError):
                return None

        def write(key: str, value) -> None:
            encoded = json.dumps(value)
            if "updated_at" in columns:
                connection.execute(
                    "INSERT INTO config(key, value, updated_at) VALUES(?, ?, CAST(strftime('%s', 'now') AS INTEGER)) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                    (key, encoded),
                )
            else:
                connection.execute(
                    "INSERT INTO config(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, encoded),
                )

        connections = read("videos.connections")
        connections = connections if isinstance(connections, list) else []
        connections = [
            item for item in connections
            if not (isinstance(item, dict) and item.get("id") == VIDEO_CONNECTION_ID)
        ]
        connections.append(gateway_video_connection(gateway_url))
        write("videos.connections", connections)
        write("video_generation.enable", True)
        default = str(read("video_generation.default_model") or "")
        if not default or default.split(":", 1)[0] == VIDEO_CONNECTION_ID:
            write("video_generation.default_model", f"{VIDEO_CONNECTION_ID}:{VIDEO_MODEL}")
        connection.commit()


def env_values(path: pathlib.Path) -> dict:
    values: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                parsed = shlex.split(line, comments=True, posix=True)
            except ValueError:
                continue
            if len(parsed) == 1 and "=" in parsed[0]:
                key, value = parsed[0].split("=", 1)
                values[key.strip()] = value
    return values


# The Spark language chosen in Settings (MYDGX_SPARK_LANGUAGE in MyDGX's .env) wins over the language of
# whoever deploys; it is only the default, users still pick their own in Open WebUI.
SPARK_LANGUAGE = env_values(pathlib.Path(os.environ.get("MYDGX_APP_ENV", ""))).get("MYDGX_SPARK_LANGUAGE", "")
if SPARK_LANGUAGE not in {"es", "en"}:
    SPARK_LANGUAGE = "es" if os.environ.get("MYDGX_LANGUAGE") == "es" else "en"
# Same values as OPENWEBUI_LOCALES and DOCLING_OCR_LANGUAGES in backend/main.py.
OPENWEBUI_LOCALE = {"es": "es-ES", "en": "en-US"}[SPARK_LANGUAGE]
OUR_LOCALES = {"", "es-ES", "en-US"}
LEGACY_DOCLING_URL = "http://docling:5001"
LOCAL_DOCLING_URLS = {"http://127.0.0.1:5001", "http://localhost:5001"}
# Docling's default RapidOCR misreads Spanish digits; forcing OCR would also re-read digital PDFs.
DOCLING_PARAMS = {"ocr_engine": "easyocr", "ocr_lang": {"es": ["es", "en"], "en": ["en"]}[SPARK_LANGUAGE]}


def ours_docling_params(params: object) -> bool:
    languages = params.get("ocr_lang") if isinstance(params, dict) else None
    return (
        isinstance(params, dict) and params.get("ocr_engine") == "easyocr"
        and isinstance(languages, list) and set(languages) <= {"es", "en"}
    )


def apply_locale_default(database: pathlib.Path) -> None:
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "config" not in tables:
            return
        row = connection.execute("SELECT value FROM config WHERE key='ui.default_locale'").fetchone()
        try:
            current = json.loads(row[0]) if row else None
        except (TypeError, ValueError):
            return
        if row is not None and current in OUR_LOCALES:
            connection.execute("UPDATE config SET value=? WHERE key='ui.default_locale'", (json.dumps(OPENWEBUI_LOCALE),))
            connection.commit()


def apply_document_defaults(database: pathlib.Path, docling_url: str, docling_key: str, switch_engine: bool) -> None:
    """Point Open WebUI at the local Docling; an engine or server the admin chose stays as it is."""
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "config" not in tables:
            return

        def read(key: str):
            row = connection.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
            try:
                return json.loads(row[0]) if row else None
            except ValueError:
                return None

        def write(key: str, value) -> None:
            connection.execute("UPDATE config SET value=? WHERE key=?", (json.dumps(value), key))

        engine = str(read("rag.content_extraction_engine") or "")
        current_url = str(read("rag.docling_server_url") or "").rstrip("/")
        ours = current_url in LOCAL_DOCLING_URLS or current_url in {"", LEGACY_DOCLING_URL}
        if docling_url:
            if ours:
                write("rag.docling_server_url", docling_url)
                write("rag.docling_api_key", docling_key)
                params = read("rag.docling_params")
                if not params:
                    write("rag.docling_params", DOCLING_PARAMS)
                elif ours_docling_params(params) and params.get("ocr_lang") != DOCLING_PARAMS["ocr_lang"]:
                    write("rag.docling_params", {**params, "ocr_lang": DOCLING_PARAMS["ocr_lang"]})
                if switch_engine and engine == "":
                    write("rag.content_extraction_engine", "docling")
        elif engine == "docling" and current_url in LOCAL_DOCLING_URLS:
            # Without the container every upload would fail; fall back to the built-in reader.
            write("rag.content_extraction_engine", "")
        connection.commit()


def apply_audio_defaults(
    database: pathlib.Path, gateway_url: str, kind: str, model: str, enabled: bool, first_run: bool, tts_params: dict
) -> None:
    """Point Open WebUI's dictation (stt) or read-aloud (tts) at the gateway; an engine the admin chose stays as it is."""
    with closing(sqlite3.connect(database, timeout=30)) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "config" not in tables:
            return

        def read(key: str):
            row = connection.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
            try:
                return json.loads(row[0]) if row else None
            except ValueError:
                return None

        def write(key: str, value) -> None:
            connection.execute("UPDATE config SET value=? WHERE key=?", (json.dumps(value), key))

        ours = (
            read(f"audio.{kind}.engine") == "openai"
            and str(read(f"audio.{kind}.openai.api_base_url") or "").rstrip("/") == gateway_url
            and read(f"audio.{kind}.model") == model
        )
        if enabled and first_run and str(read(f"audio.{kind}.engine") or "") == "":
            write(f"audio.{kind}.engine", "openai")
            write(f"audio.{kind}.openai.api_base_url", gateway_url)
            write(f"audio.{kind}.openai.api_key", "")
            write(f"audio.{kind}.model", model)
            if kind == "tts":
                write("audio.tts.voice", TTS_VOICE)
                if not read("audio.tts.openai.params"):
                    write("audio.tts.openai.params", tts_params)
        elif enabled and ours and kind == "tts":
            # Read-aloud follows the Spark language; a language other than the two we set is the admin's.
            params = read("audio.tts.openai.params")
            params = params if isinstance(params, dict) else {}
            if params.get("language", "en") in {"es", "en"} and params.get("language") != tts_params["language"]:
                write("audio.tts.openai.params", {**params, "language": tts_params["language"]})
        elif not enabled and ours:
            # Without the service every request would fail; fall back to Open WebUI's own default.
            write(f"audio.{kind}.engine", "")
        connection.commit()


env_path = pathlib.Path(sys.argv[1])
data_dir = pathlib.Path(sys.argv[2])
gateway_port = int(sys.argv[3])
searxng_query_url = sys.argv[4]
comfyui_workflow_file = sys.argv[5]
comfyui_nodes_file = sys.argv[6]
tool_api_key = sys.argv[7]
mydgx_port = int(sys.argv[8])
docling_url = sys.argv[9]
docling_key = pathlib.Path(sys.argv[10]).read_text(encoding="utf-8").strip() if docling_url else ""
speech_to_text = sys.argv[11] == "1"
text_to_speech = sys.argv[12] == "1"
prompter_filter_file = pathlib.Path(sys.argv[13])
scene_upload_filter_file = pathlib.Path(sys.argv[14])
translate_filter_file = pathlib.Path(sys.argv[15])
media_script_filter_file = pathlib.Path(sys.argv[16])
existing = env_values(env_path)
prompter_filter_source = prompter_filter_file.read_text(encoding="utf-8")
scene_upload_filter_source = scene_upload_filter_file.read_text(encoding="utf-8")
translate_filter_source = translate_filter_file.read_text(encoding="utf-8")
media_script_filter_source = media_script_filter_file.read_text(encoding="utf-8")
starters = suggestions_for("global")
secret = existing.get("WEBUI_SECRET_KEY", "").strip()
if not secret:
    secret = secrets.token_urlsafe(48)
values = {**existing, **{
    "HOST": "127.0.0.1",
    "PORT": "3000",
    "DATA_DIR": str(data_dir),
    "ENABLE_OLLAMA_API": "False",
    "ENABLE_OPENAI_API": "True",
    "OPENAI_API_BASE_URL": f"http://127.0.0.1:{gateway_port}/v1",
    "OPENAI_API_KEY": "",
    "ENABLE_OPENAI_API_PASSTHROUGH": "False",
    "ANONYMIZED_TELEMETRY": "False",
    "DO_NOT_TRACK": "True",
    "SCARF_NO_ANALYTICS": "True",
    "WEBUI_SECRET_KEY": secret,
    "ENABLE_TOOL_SERVERS": "True",
    "DEFAULT_PROMPT_SUGGESTIONS": json.dumps(starters["en"], ensure_ascii=False),
    "DEFAULT_INTERFACE_SETTINGS": json.dumps(with_editable_suggestions(json_object(existing.get("DEFAULT_INTERFACE_SETTINGS")))),
}}
if existing.get("DEFAULT_LOCALE", "") in OUR_LOCALES:
    values["DEFAULT_LOCALE"] = OPENWEBUI_LOCALE
if (data_dir / "webui.db").is_file():
    apply_locale_default(data_dir / "webui.db")
search_keys = {
    "ENABLE_WEB_SEARCH",
    "WEB_SEARCH_ENGINE",
    "SEARXNG_QUERY_URL",
    "WEB_SEARCH_RESULT_COUNT",
    "WEB_SEARCH_CONCURRENT_REQUESTS",
    "WEB_LOADER_CONCURRENT_REQUESTS",
}
if searxng_query_url:
    values.update({
        "ENABLE_WEB_SEARCH": "True",
        "WEB_SEARCH_ENGINE": "searxng",
        "SEARXNG_QUERY_URL": searxng_query_url,
        "WEB_SEARCH_RESULT_COUNT": "5",
        "WEB_SEARCH_CONCURRENT_REQUESTS": "5",
        "WEB_LOADER_CONCURRENT_REQUESTS": "5",
    })
else:
    for key in search_keys:
        values.pop(key, None)
image_keys = {
    "ENABLE_IMAGE_GENERATION",
    "IMAGE_GENERATION_ENGINE",
    "IMAGE_GENERATION_MODEL",
    "IMAGE_SIZE",
    "IMAGE_STEPS",
    "COMFYUI_BASE_URL",
    "COMFYUI_API_KEY",
    "COMFYUI_WORKFLOW",
    "COMFYUI_WORKFLOW_NODES",
    "IMAGES_OPENAI_API_BASE_URL",
    "IMAGES_OPENAI_API_KEY",
    "ENABLE_CHAT_RESPONSE_BASE64_IMAGE_URL_CONVERSION",
    "MYDGX_IMAGE_DEFAULTS",
}
if comfyui_workflow_file and comfyui_nodes_file:
    workflow = json.loads(pathlib.Path(comfyui_workflow_file).read_text(encoding="utf-8"))
    nodes = json.loads(pathlib.Path(comfyui_nodes_file).read_text(encoding="utf-8"))
    if not isinstance(workflow, dict) or not isinstance(nodes, list):
        raise SystemExit(
            "La configuración ComfyUI no tiene el formato esperado."
            if os.environ.get("MYDGX_LANGUAGE") == "es"
            else "The ComfyUI configuration does not have the expected format."
        )
    for key in ("COMFYUI_BASE_URL", "COMFYUI_API_KEY", "COMFYUI_WORKFLOW", "COMFYUI_WORKFLOW_NODES", "IMAGE_STEPS"):
        values.pop(key, None)
    values.update({
        "ENABLE_IMAGE_GENERATION": "True",
        "IMAGE_GENERATION_ENGINE": "openai",
        "IMAGE_GENERATION_MODEL": IMAGE_MODEL,
        "IMAGES_OPENAI_API_BASE_URL": f"http://127.0.0.1:{gateway_port}/v1",
        "IMAGES_OPENAI_API_KEY": "",
        "IMAGE_SIZE": "1024x1024",
        # Chatting with the image model returns the image inline; store it as a file, not in the chat JSON.
        "ENABLE_CHAT_RESPONSE_BASE64_IMAGE_URL_CONVERSION": "True",
    })
    database = data_dir / "webui.db"
    if existing.get("MYDGX_IMAGE_DEFAULTS") != IMAGE_DEFAULTS_VERSION and database.is_file():
        apply_image_defaults(database, f"http://127.0.0.1:{gateway_port}/v1")
    values["MYDGX_IMAGE_DEFAULTS"] = IMAGE_DEFAULTS_VERSION
else:
    for key in image_keys:
        values.pop(key, None)
video_keys = {
    "ENABLE_VIDEO_GENERATION",
    "USER_PERMISSIONS_FEATURES_VIDEO_GENERATION",
    "VIDEO_GENERATION_TIMEOUT",
    "MYDGX_VIDEO_DEFAULTS",
}
if comfyui_workflow_file and comfyui_nodes_file:
    values.update({
        "ENABLE_VIDEO_GENERATION": "True",
        "USER_PERMISSIONS_FEATURES_VIDEO_GENERATION": "True",
        "VIDEO_GENERATION_TIMEOUT": "1800",
    })
    database = data_dir / "webui.db"
    if existing.get("MYDGX_VIDEO_DEFAULTS") != VIDEO_DEFAULTS_VERSION and database.is_file():
        apply_video_defaults(database, f"http://127.0.0.1:{gateway_port}/v1")
        values["MYDGX_VIDEO_DEFAULTS"] = VIDEO_DEFAULTS_VERSION
    elif database.is_file():
        values["MYDGX_VIDEO_DEFAULTS"] = VIDEO_DEFAULTS_VERSION
    else:
        # Open WebUI creates the schema on first start; a post-start installer pass applies the connection.
        values.pop("MYDGX_VIDEO_DEFAULTS", None)
else:
    for key in video_keys:
        values.pop(key, None)
if tool_api_key:
    connections = [{
        "url": f"http://127.0.0.1:{mydgx_port}",
        "path": "/api/openwebui/tools/openapi.json",
        "auth_type": "bearer",
        "key": tool_api_key,
        "config": {"enable": True},
        "info": {
            "name": "MyDGX Laboratorio IA",
            "description": "Modelos y trabajos multimedia locales del perfil activo",
        },
    }]
    values["ENABLE_DIRECT_CONNECTIONS"] = "True"
    values["TOOL_SERVER_CONNECTIONS"] = json.dumps(connections, separators=(",", ":"))
else:
    values.pop("ENABLE_DIRECT_CONNECTIONS", None)
    values.pop("TOOL_SERVER_CONNECTIONS", None)
values["ENABLE_TOOL_PERMISSIONS"] = "True"
values["DEFAULT_INTERFACE_SETTINGS"] = json.dumps(
    with_tool_approval(json_object(existing.get("DEFAULT_INTERFACE_SETTINGS"))), separators=(",", ":")
)
if searxng_query_url:
    values["DEFAULT_MODEL_METADATA"] = json.dumps(
        with_web_search(json_object(existing.get("DEFAULT_MODEL_METADATA"))), separators=(",", ":")
    )
database = data_dir / "webui.db"
document_keys = {"CONTENT_EXTRACTION_ENGINE", "DOCLING_SERVER_URL", "DOCLING_API_KEY", "DOCLING_PARAMS", "MYDGX_DOCUMENT_DEFAULTS"}
if database.is_file():
    apply_document_defaults(
        database,
        docling_url,
        docling_key,
        switch_engine=existing.get("MYDGX_DOCUMENT_DEFAULTS") != DOCUMENT_DEFAULTS_VERSION,
    )
if docling_url:
    values.update({
        "CONTENT_EXTRACTION_ENGINE": "docling",
        "DOCLING_SERVER_URL": docling_url,
        "DOCLING_API_KEY": docling_key,
        "DOCLING_PARAMS": json.dumps(DOCLING_PARAMS, separators=(",", ":")),
        "MYDGX_DOCUMENT_DEFAULTS": DOCUMENT_DEFAULTS_VERSION,
    })
else:
    for key in document_keys:
        values.pop(key, None)
if existing.get("MYDGX_CHAT_DEFAULTS") != CHAT_DEFAULTS_VERSION and database.is_file():
    apply_chat_defaults(database, bool(searxng_query_url))
values["MYDGX_CHAT_DEFAULTS"] = CHAT_DEFAULTS_VERSION
if existing.get("MYDGX_OPENWEBUI_SUGGESTIONS") != SUGGESTIONS_VERSION and starters["en"] and starters["es"]:
    if not database.exists():
        seed_first_run_suggestions(database, starters)
    elif apply_prompt_suggestions(database, starters):
        values["MYDGX_OPENWEBUI_SUGGESTIONS"] = SUGGESTIONS_VERSION
gateway_url = f"http://127.0.0.1:{gateway_port}/v1"
if database.is_file():
    apply_scene_upload_filter(database, gateway_url, scene_upload_filter_source)
    apply_translate_filter(database, gateway_url, translate_filter_source)
    apply_media_script_filter(database, gateway_url, media_script_filter_source)
if database.is_file():
    apply_workspace_prompts(database, SPARK_LANGUAGE)
    values["MYDGX_WORKSPACE_PROMPTS"] = WORKSPACE_PROMPTS_VERSION
if database.is_file() and apply_prompter_filter(database, gateway_url, prompter_filter_source):
    # Marker only when the Filter actually landed in webui.db (schema ready).
    values["MYDGX_PROMPTER_FILTER"] = PROMPTER_FILTER_VERSION
else:
    # Open WebUI creates webui.db / function table on first start; deploy rewires afterwards.
    values.pop("MYDGX_PROMPTER_FILTER", None)
# The TTS service speaks English unless told otherwise.
tts_params = {"language": SPARK_LANGUAGE}
audio = (
    ("stt", "MYDGX_STT_DEFAULTS", STT_MODEL, speech_to_text),
    ("tts", "MYDGX_TTS_DEFAULTS", TTS_MODEL, text_to_speech),
)
for kind, marker, model, enabled in audio:
    prefix = f"AUDIO_{kind.upper()}"
    if database.is_file():
        apply_audio_defaults(
            database, gateway_url, kind, model, enabled, existing.get(marker) != AUDIO_DEFAULTS_VERSION, tts_params
        )
    keys = {f"{prefix}_ENGINE", f"{prefix}_OPENAI_API_BASE_URL", f"{prefix}_OPENAI_API_KEY", f"{prefix}_MODEL"}
    if kind == "tts":
        keys |= {"AUDIO_TTS_VOICE", "AUDIO_TTS_OPENAI_PARAMS"}
    if enabled:
        values.update({
            f"{prefix}_ENGINE": "openai",
            f"{prefix}_OPENAI_API_BASE_URL": gateway_url,
            f"{prefix}_OPENAI_API_KEY": "",
            f"{prefix}_MODEL": model,
            marker: AUDIO_DEFAULTS_VERSION,
        })
        if kind == "tts":
            values["AUDIO_TTS_VOICE"] = TTS_VOICE
            values["AUDIO_TTS_OPENAI_PARAMS"] = json.dumps(tts_params, separators=(",", ":"))
    else:
        for key in keys | {marker}:
            values.pop(key, None)
env_path.write_text(
    "".join(f"{key}={shlex.quote(str(value))}\n" for key, value in values.items()),
    encoding="utf-8",
)
PY
chmod 0600 "$ENV_FILE"
say "Open WebUI preparado en $OPENWEBUI_ROOT para el gateway local :$GATEWAY_PORT." "Open WebUI ready at $OPENWEBUI_ROOT for the local gateway :$GATEWAY_PORT."
