#!/usr/bin/env bash
# Installs or updates one optional component on the DGX, as the service user, with the versions
# pinned in config/components.env. The dashboard runs it as a job; "::progress N text" lines
# report progress. Steps that need root go through the mydgx-components helper.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=lib/language.sh
source "$ROOT/scripts/lib/language.sh"
# shellcheck source=lib/openwebui-wiring.sh
source "$ROOT/scripts/lib/openwebui-wiring.sh"
# shellcheck source=../config/components.env
source "$ROOT/config/components.env"

COMPONENT="${1:-}"
DATA="$HOME/.local/share/mydgx"
HELPER=/usr/local/libexec/mydgx-components

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}
progress() {
  printf '::progress %s %s\n' "$1" "$(pick "$2" "$3")"
}

case "$COMPONENT" in
  openwebui|searxng|rustxng|docling|comfyui|whisper|tts|hashcat|tensorfold|tool-eval-bench|faith|example-skills) ;;
  *) fail "Componente desconocido: ${COMPONENT:-vacío}" "Unknown component: ${COMPONENT:-empty}" ;;
esac
[[ -x "$ROOT/.venv/bin/python" ]] || fail "MyDGX no está instalado en $ROOT." "MyDGX is not installed at $ROOT."

systemd_active() {
  [[ -d /run/systemd/system ]] && systemctl show-environment >/dev/null 2>&1
}
docker_usable() {
  command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1
}
root_helper() {
  [[ -x "$HELPER" ]] ||
    fail "Falta el instalador con permisos de MyDGX; ejecuta una vez un deploy con --repair --interactive." \
      "MyDGX's privileged installer is missing; run a deploy with --repair --interactive once."
  sudo -n "$HELPER" "$1"
}
openwebui_installed() {
  [[ -x "$DATA/open-webui/venv/bin/open-webui" ]]
}
rewire_openwebui() {
  openwebui_installed || return 0
  progress 85 "Conectando Open WebUI con los componentes instalados" "Connecting Open WebUI to the installed components"
  configure_openwebui "$ROOT" "$MYDGX_PIN_OPENWEBUI_VERSION"
  if systemd_active && [[ -f /etc/systemd/system/open-webui.service ]]; then
    sudo -n systemctl restart open-webui
  fi
}
# A new unit is enabled and started; an existing one keeps its state and is only restarted if it was
# running, so an update doesn't bring back a service stopped to free memory.
enable_unit() {
  local existed=0 active=0
  systemd_active || return 0
  [[ ! -f "/etc/systemd/system/$1.service" ]] || existed=1
  systemctl is-active --quiet "$1" && active=1
  root_helper units
  [[ -f "/etc/systemd/system/$1.service" ]] || return 0
  if [[ "$existed" == "0" ]]; then
    sudo -n systemctl enable --now "$1"
  elif [[ "$active" == "1" ]]; then
    sudo -n systemctl restart "$1"
  fi
}

activate_web_reader() {
  root_helper units || return 1
  [[ -f /etc/systemd/system/mydgx-searxng.service ]] || return 0
  [[ -f /etc/systemd/system/mydgx-rustxng.service ]] || return 1
  systemctl is-active --quiet mydgx-searxng || return 0
  sudo -n systemctl restart mydgx-rustxng || return 1
  for _ in {1..20}; do
    if systemctl is-active --quiet mydgx-rustxng &&
       curl --noproxy '*' -fsS --max-time 1 http://127.0.0.1:29483/healthz >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

progress 5 "Preparando $COMPONENT" "Preparing $COMPONENT"
case "$COMPONENT" in
  openwebui)
    progress 15 "Instalando Open WebUI $MYDGX_PIN_OPENWEBUI_VERSION" "Installing Open WebUI $MYDGX_PIN_OPENWEBUI_VERSION"
    fresh_webui=0
    [[ -f "$DATA/open-webui/data/webui.db" ]] || fresh_webui=1
    configure_openwebui "$ROOT" "$MYDGX_PIN_OPENWEBUI_VERSION"
    if systemd_active; then
      progress 80 "Creando el servicio de Open WebUI" "Creating the Open WebUI service"
      root_helper units
      sudo -n systemctl restart open-webui
      # On first install the Functions table is created by Open WebUI, not by the wiring script.
      if [[ "$fresh_webui" == "1" ]]; then
        for _ in {1..120}; do
          curl -fsS --max-time 2 http://127.0.0.1:3000/health >/dev/null 2>&1 && break
          sleep 1
        done
        curl -fsS --max-time 2 http://127.0.0.1:3000/health >/dev/null 2>&1 ||
          fail "Open WebUI no terminó de arrancar." "Open WebUI did not finish starting."
        MYDGX_FORCE_INSTALL=0 configure_openwebui "$ROOT" "$MYDGX_PIN_OPENWEBUI_VERSION"
        sudo -n systemctl restart open-webui
      fi
    fi
    ;;
  searxng)
    mode=native
    docker_usable && mode=container
    progress 15 "Instalando SearXNG ($mode)" "Installing SearXNG ($mode)"
    ./scripts/install-searxng.sh "$DATA/searxng" "$MYDGX_PIN_SEARXNG_IMAGE" "$mode"
    progress 70 "Creando el servicio de SearXNG" "Creating the SearXNG service"
    enable_unit mydgx-searxng
    rewire_openwebui
    ;;
  rustxng)
    systemd_active || fail "El lector web necesita systemd." "The web reader requires systemd."
    previous="$(readlink "$DATA/rustxng/current" || true)"
    progress 15 "Instalando el lector web RustXNG" "Installing the RustXNG web reader"
    bash "$ROOT/scripts/install-rustxng.sh" "$DATA/rustxng"
    progress 70 "Vinculando el lector al interruptor de SearXNG" "Linking the reader to the SearXNG switch"
    if ! activate_web_reader; then
      python3 - "$DATA/rustxng/current" "$previous" <<'PY'
import os
import sys
import tempfile
from pathlib import Path

current = Path(sys.argv[1])
if sys.argv[2]:
    with tempfile.TemporaryDirectory(dir=current.parent) as directory:
        link = Path(directory) / "current"
        link.symlink_to(sys.argv[2], target_is_directory=True)
        os.replace(link, current)
else:
    current.unlink(missing_ok=True)
PY
      if [[ -f /etc/systemd/system/mydgx-rustxng.service ]]; then
        if [[ -n "$previous" ]] && systemctl is-active --quiet mydgx-searxng; then
          sudo -n systemctl restart mydgx-rustxng || true
        else
          root_helper units || true
        fi
      fi
      fail "No se pudo activar el lector web; se conservó la versión anterior." \
        "The web reader could not be activated; the previous installation was preserved."
    fi
    ;;
  docling)
    docker_usable || fail "Docling necesita Docker con acceso para este usuario." "Docling requires Docker access for this user."
    progress 15 "Descargando la imagen de Docling (varios GB)" "Downloading the Docling image (several GB)"
    ./scripts/install-docling.sh install "$DATA/docling" "$MYDGX_PIN_DOCLING_IMAGE"
    progress 70 "Arrancando Docling" "Starting Docling"
    ./scripts/install-docling.sh start "$DATA/docling"
    rewire_openwebui
    ;;
  comfyui)
    progress 15 "Instalando ComfyUI con FLUX.1 Schnell y Wan 2.1 (descarga grande)" "Installing ComfyUI with FLUX.1 Schnell and Wan 2.1 (large download)"
    ./scripts/install-comfyui.sh "$ROOT" "$MYDGX_PIN_COMFYUI_REF" 1
    progress 75 "Creando el servicio de ComfyUI" "Creating the ComfyUI service"
    enable_unit mydgx-comfyui
    rewire_openwebui
    ;;
  whisper)
    systemd_active && docker_usable ||
      fail "Whisper necesita Docker y systemd." "Whisper requires Docker and systemd."
    progress 15 "Construyendo Whisper ($MYDGX_PIN_WHISPER_MODEL) sobre NVIDIA PyTorch" "Building Whisper ($MYDGX_PIN_WHISPER_MODEL) on NVIDIA PyTorch"
    root_helper whisper
    rewire_openwebui
    ;;
  tts)
    systemd_active && docker_usable ||
      fail "La síntesis de voz necesita Docker y systemd." "Speech synthesis requires Docker and systemd."
    progress 15 "Construyendo el runtime de voz CUDA" "Building the CUDA speech runtime"
    root_helper tts
    rewire_openwebui
    ;;
  hashcat)
    progress 15 "Instalando Hashcat $MYDGX_PIN_HASHCAT_VERSION" "Installing Hashcat $MYDGX_PIN_HASHCAT_VERSION"
    MYDGX_HASHCAT_VERSION="$MYDGX_PIN_HASHCAT_VERSION" ./scripts/install-hashcat.sh
    ;;
  tensorfold)
    progress 15 "Instalando TensorFold $MYDGX_PIN_TENSORFOLD_VERSION" "Installing TensorFold $MYDGX_PIN_TENSORFOLD_VERSION"
    MYDGX_TENSORFOLD_VERSION="$MYDGX_PIN_TENSORFOLD_VERSION" ./scripts/install-tensorfold.sh
    ;;
  tool-eval-bench)
    progress 15 "Instalando tool-eval-bench ${MYDGX_PIN_TOOL_EVAL_BENCH_REF:0:12}" "Installing tool-eval-bench ${MYDGX_PIN_TOOL_EVAL_BENCH_REF:0:12}"
    ./scripts/install-tool-eval-bench.sh "$MYDGX_PIN_TOOL_EVAL_BENCH_REF" "$DATA/tool-eval-bench"
    ;;
  faith)
    progress 15 "Instalando FAITH ${MYDGX_PIN_FAITH_REF:0:12}" "Installing FAITH ${MYDGX_PIN_FAITH_REF:0:12}"
    ./scripts/install-faith.sh "$MYDGX_PIN_FAITH_REF" "$DATA/faith"
    ;;
  example-skills)
    progress 20 "Copiando los skills de ejemplo tal como están" "Copying the example skills as they are"
    "$ROOT/.venv/bin/python" -c "from backend.coding_skills import install_example_skills; install_example_skills()"
    ;;
esac
progress 100 "$COMPONENT instalado" "$COMPONENT installed"
