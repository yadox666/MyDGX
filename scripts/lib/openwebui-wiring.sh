# shellcheck shell=bash
# configure_openwebui ROOT VERSION: (re)installs Open WebUI and points it at the components that are
# installed right now (SearXNG, ComfyUI, Docling, Whisper, TTS). Shared by deploy-from-tray.sh and
# install-component.sh so both wire the same set; run from ROOT as the service user.
configure_openwebui() {
  local root="$1" version="$2" data="$HOME/.local/share/mydgx"
  local gateway_port mydgx_port tool_api_key
  local searxng_query_url="" comfyui_workflow="" comfyui_nodes="" docling_url="" docling_key=""
  local speech_to_text=0 text_to_speech=0

  gateway_port="$("$root/.venv/bin/python" -c 'from backend.main import db, gateway_runtime_config; db.initialize(); print(gateway_runtime_config()["port"])')"
  mydgx_port="$("$root/.venv/bin/python" -c 'from backend.main import settings; print(settings.port)')"
  if [[ -f "$data/searxng/enabled" && -f "$data/searxng/settings.yml" && -f "$data/searxng/image" ]]; then
    searxng_query_url="http://127.0.0.1:8888/search"
  fi
  if [[ -f "$data/comfyui/enabled" && -f "$data/comfyui/comfyui.env" ]]; then
    comfyui_workflow="$root/config/comfyui/image-workflow-api.json"
    comfyui_nodes="$root/config/comfyui/image-workflow-nodes.json"
  fi
  if [[ -f "$data/docling/enabled" && -f "$data/docling/.api-key" ]]; then
    docling_url="http://127.0.0.1:5001"
    docling_key="$data/docling/.api-key"
  fi
  # Same check the dashboard uses to call these components installed.
  [[ -f /etc/systemd/system/mydgx-whisper.service ]] && speech_to_text=1
  [[ -f /etc/systemd/system/mydgx-tts.service ]] && text_to_speech=1
  tool_api_key="$(
    "$root/.venv/bin/python" - "$root/.env" <<'PY'
import pathlib
import re
import secrets
import sys

path = pathlib.Path(sys.argv[1])
lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
key = ""
for line in lines:
    if line.startswith("OPENWEBUI_TOOL_API_KEY="):
        key = line.split("=", 1)[1].strip().strip("'\"")
        break
if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", key):
    key = secrets.token_urlsafe(48)
output = [line for line in lines if not line.startswith("OPENWEBUI_TOOL_API_KEY=")]
output.append(f"OPENWEBUI_TOOL_API_KEY={key}")
temporary = path.with_suffix(".new")
temporary.write_text("\n".join(output) + "\n", encoding="utf-8")
temporary.chmod(0o600)
temporary.replace(path)
print(key)
PY
  )"
  "$root/scripts/install-openwebui.sh" \
    "$root" \
    "$gateway_port" \
    "$version" \
    "$searxng_query_url" \
    "$comfyui_workflow" \
    "$comfyui_nodes" \
    "$tool_api_key" \
    "$mydgx_port" \
    "$docling_url" \
    "$docling_key" \
    "$speech_to_text" \
    "$text_to_speech"
}
