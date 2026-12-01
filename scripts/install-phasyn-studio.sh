#!/usr/bin/env bash
# Installs or updates Phasyn Studio (https://github.com/phasyn/phasyn-studio) for the service user.
# Phasyn's own installer runs with --services foreground --no-start: MyDGX runs it as mydgx-phasyn
# (start.sh serve-phasyn). uv, pnpm, Python, caches and data stay inside ROOT, because that unit
# hides the rest of the home folder. Model weights are never downloaded here: their licenses
# (MiniMax H3, Qwen-Image) must be read and accepted by the user in Phasyn → Components.
set -euo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

ROOT="${1:-$HOME/.local/share/mydgx/phasyn-studio}"
REF="${2:-}"
UV_VERSION="${3:-}"
REPO="https://github.com/phasyn/phasyn-studio.git"
CONTROLLER_PORT="${MYDGX_PHASYN_PORT:-8380}"
NODE_PORT="${MYDGX_PHASYN_NODE_PORT:-8390}"
MIN_NODE="22.22.2"

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}

[[ "$ROOT" == /* && "$ROOT" =~ ^/[A-Za-z0-9._/-]+$ ]] || fail "Ruta de Phasyn Studio inválida." "Invalid Phasyn Studio path."
[[ "$REF" =~ ^[0-9a-f]{40}$ ]] || fail "La revisión de Phasyn Studio debe ser un commit completo." "The Phasyn Studio revision must be a full commit."
[[ "$UV_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Versión de uv inválida." "Invalid uv version."
for port in "$CONTROLLER_PORT" "$NODE_PORT"; do
  [[ "$port" =~ ^[0-9]+$ ]] && ((port >= 1024 && port <= 65535)) ||
    fail "Puerto de Phasyn Studio inválido: $port" "Invalid Phasyn Studio port: $port"
done
[[ "$CONTROLLER_PORT" != "$NODE_PORT" ]] || fail "Los puertos de Phasyn Studio deben ser distintos." "Phasyn Studio ports must differ."
[[ "$(uname -s)" == "Linux" ]] || fail "Phasyn Studio solo funciona en Linux." "Phasyn Studio runs on Linux only."
for tool in git python3 node corepack ffmpeg ffprobe; do
  command -v "$tool" >/dev/null 2>&1 ||
    fail "Phasyn Studio necesita $tool; instálalo con un deploy --repair." "Phasyn Studio requires $tool; install it with a --repair deploy."
done
node_version="$(node --version | tr -d 'v')"
[[ "$(printf '%s\n%s\n' "$MIN_NODE" "$node_version" | sort -V | head -n 1)" == "$MIN_NODE" ]] ||
  fail "Phasyn Studio necesita Node.js $MIN_NODE o posterior (hay $node_version)." \
    "Phasyn Studio requires Node.js $MIN_NODE or newer (found $node_version)."

SRC="$ROOT/src"
DATA="$ROOT/data"
TOOLS="$ROOT/tools"
CACHE="$ROOT/cache"
export UV_CACHE_DIR="$CACHE/uv" UV_PYTHON_INSTALL_DIR="$TOOLS/python" UV_NO_PROGRESS=1 \
  COREPACK_HOME="$TOOLS/corepack" COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
  npm_config_store_dir="$CACHE/pnpm-store" pnpm_config_store_dir="$CACHE/pnpm-store" \
  XDG_CACHE_HOME="$CACHE" XDG_DATA_HOME="$CACHE/data" HF_HOME="$CACHE/huggingface" \
  PATH="$TOOLS/bin:$PATH"
mkdir -p "$ROOT" "$DATA" "$TOOLS/bin" "$CACHE"
chmod 0700 "$ROOT"

fingerprint="$(
  {
    printf 'ref=%s\nuv=%s\ncontroller=%s\nnode=%s\n' "$REF" "$UV_VERSION" "$CONTROLLER_PORT" "$NODE_PORT"
    sha256sum "${BASH_SOURCE[0]}" | cut -d' ' -f1
  } | sha256sum | cut -d' ' -f1
)"
if [[ "${MYDGX_FORCE_INSTALL:-0}" != "1" &&
      -x "$SRC/.venv/bin/phasyn-studio" &&
      -f "$DATA/config/controller.json" &&
      "$(cat "$ROOT/.install-fingerprint" 2>/dev/null)" == "$fingerprint" ]]; then
  touch "$ROOT/enabled"
  say "Phasyn Studio ya está instalado y al día; se omite la reinstalación." "Phasyn Studio is already installed and up to date; skipping reinstall."
  exit 0
fi

if [[ "$("$TOOLS/venv/bin/uv" --version 2>/dev/null | awk '{print $2}')" != "$UV_VERSION" ]]; then
  say "Instalando uv $UV_VERSION en $TOOLS" "Installing uv $UV_VERSION into $TOOLS"
  rm -rf -- "$TOOLS/venv"
  python3 -m venv "$TOOLS/venv"
  "$TOOLS/venv/bin/python" -m pip install -q --disable-pip-version-check "uv==$UV_VERSION"
fi
ln -sfn ../venv/bin/uv "$TOOLS/bin/uv"
# pnpm comes from Corepack, at the version the checkout's packageManager field pins.
corepack enable --install-directory "$TOOLS/bin" pnpm

if [[ ! -d "$SRC/.git" ]]; then
  say "Descargando Phasyn Studio" "Downloading Phasyn Studio"
  git clone --quiet --filter=blob:none --no-checkout "$REPO" "$SRC"
fi
[[ "$(git -C "$SRC" remote get-url origin)" == "$REPO" ]] ||
  fail "$SRC no es una copia de $REPO." "$SRC is not a checkout of $REPO."
git -C "$SRC" cat-file -e "$REF^{commit}" 2>/dev/null || git -C "$SRC" fetch --quiet origin "$REF"
git -C "$SRC" checkout --quiet --detach "$REF"

say "Instalando Phasyn Studio $(git -C "$SRC" rev-parse --short HEAD) (entornos GPU de varios GB; tarda varios minutos)" \
  "Installing Phasyn Studio $(git -C "$SRC" rev-parse --short HEAD) (GPU environments of several GB; takes several minutes)"
status=0
(
  cd "$SRC"
  ./install.sh --yes --json --services foreground --no-start \
    --data-dir "$DATA" --controller-port "$CONTROLLER_PORT" --node-port "$NODE_PORT"
) >"$ROOT/install-report.json" || status=$?
# 5: installed but not running or not ready, which is expected before the weights are downloaded.
if [[ "$status" != "0" && "$status" != "5" ]]; then
  "$SRC/.venv/bin/python" - "$ROOT/install-report.json" >&2 <<'PY' || true
import json
import sys

try:
    document = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):
    sys.exit(0)
plan = document.get("plan") if isinstance(document.get("plan"), dict) else document
for problem in plan.get("problems") or []:
    print(f"- {problem.get('id')}: {problem.get('message')} → {problem.get('fix')}")
for error in (document.get("report") or {}).get("errors") or []:
    print(f"- {error}")
PY
  fail "El instalador de Phasyn Studio terminó con el código $status." "The Phasyn Studio installer exited with code $status."
fi
[[ -x "$SRC/.venv/bin/phasyn-studio" && -f "$DATA/config/controller.json" ]] ||
  fail "Phasyn Studio no dejó su configuración en $DATA/config." "Phasyn Studio left no configuration in $DATA/config."

printf '%s\n' "$REF" >"$ROOT/version"
printf '%s\n' "$fingerprint" >"$ROOT/.install-fingerprint"
touch "$ROOT/enabled"
say "Phasyn Studio instalado. MyDGX lo sirve en http://127.0.0.1:$CONTROLLER_PORT; los pesos de los modelos se descargan desde Phasyn → Components → Model Weights tras aceptar sus licencias." \
  "Phasyn Studio installed. MyDGX serves it at http://127.0.0.1:$CONTROLLER_PORT; model weights are downloaded from Phasyn → Components → Model Weights after accepting their licenses."
