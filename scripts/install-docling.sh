#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

ACTION="${1:-}"
ROOT="${2:-$HOME/.local/share/mydgx/docling}"
IMAGE="${3:-}"
NAME="mydgx-docling"
PORT="${MYDGX_DOCLING_PORT:-5001}"

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}

[[ "$ACTION" =~ ^(install|remove|start|stop|status)$ ]] ||
  fail "Uso: $0 {install|remove|start|stop|status} [RUTA] [IMAGEN]" "Usage: $0 {install|remove|start|stop|status} [PATH] [IMAGE]"
[[ "$ROOT" == /* && "$ROOT" != *$'\n'* ]] || fail "Ruta de Docling inválida." "Invalid Docling path."
[[ "$PORT" =~ ^[0-9]+$ ]] && ((PORT >= 1024 && PORT <= 65535)) ||
  fail "Puerto de Docling inválido." "Invalid Docling port."

command -v docker >/dev/null 2>&1 || fail "Docling necesita Docker." "Docling requires Docker."
docker_command=(docker)
if ! docker info >/dev/null 2>&1; then
  if command -v sudo >/dev/null 2>&1 && sudo -n docker info >/dev/null 2>&1; then
    docker_command=(sudo -n docker)
  else
    fail "El daemon Docker no está disponible." "The Docker daemon is not available."
  fi
fi

container_state() {
  "${docker_command[@]}" inspect -f '{{.State.Status}}' "$NAME" 2>/dev/null || printf 'absent\n'
}

wait_for_health() {
  for _ in $(seq 1 90); do
    if curl -fsS --max-time 3 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
      say "Docling preparado en http://127.0.0.1:$PORT con la imagen $IMAGE." "Docling ready at http://127.0.0.1:$PORT with image $IMAGE."
      return 0
    fi
    sleep 2
  done
  "${docker_command[@]}" logs --tail 40 "$NAME" >&2 || true
  fail "Docling no respondió en http://127.0.0.1:$PORT/health." "Docling did not answer at http://127.0.0.1:$PORT/health."
}

# Docling runs on demand: started from Engines or Models, never at boot. MYDGX_DOCLING_AUTOSTART=1
# lets Docker start it with the DGX (unless-stopped), without a privileged systemd unit.
autostart="${MYDGX_DOCLING_AUTOSTART:-}"
[[ -n "$autostart" || ! -f "$ROOT/autostart" ]] || autostart="$(tr -d '\r\n' <"$ROOT/autostart")"
autostart="${autostart:-0}"
[[ "$autostart" =~ ^[01]$ ]] || fail "MYDGX_DOCLING_AUTOSTART debe valer 0 o 1." "MYDGX_DOCLING_AUTOSTART must be 0 or 1."
restart_policy="no"
[[ "$autostart" == "0" ]] || restart_policy="unless-stopped"

apply_restart_policy() {
  "${docker_command[@]}" update --restart "$restart_policy" "$NAME" >/dev/null
}

create_container() {
  "${docker_command[@]}" image inspect "$IMAGE" >/dev/null 2>&1 || "${docker_command[@]}" pull "$IMAGE"
  "${docker_command[@]}" rm -f "$NAME" >/dev/null 2>&1 || true
  "${docker_command[@]}" "$@" \
    --name "$NAME" \
    --restart "$restart_policy" \
    --gpus all \
    --cap-drop ALL \
    --security-opt no-new-privileges \
    --memory 24g \
    -p "127.0.0.1:${PORT}:5001" \
    --env-file "$env_file" \
    "$IMAGE" >/dev/null
}

env_file="$ROOT/docling.env"

case "$ACTION" in
  remove)
    "${docker_command[@]}" rm -f "$NAME" >/dev/null 2>&1 || true
    rm -f "$ROOT/enabled" "$ROOT/stopped" "$ROOT/autostart"
    exit 0
    ;;
  status)
    if [[ ! -f "$ROOT/enabled" ]]; then printf 'not-installed\n'; else container_state; fi
    exit 0
    ;;
  stop)
    [[ -f "$ROOT/enabled" ]] || fail "Docling no está instalado." "Docling is not installed."
    touch "$ROOT/stopped"
    chmod 0600 "$ROOT/stopped"
    "${docker_command[@]}" stop -t 20 "$NAME" >/dev/null 2>&1 || true
    say "Docling detenido; sus modelos de OCR ya no ocupan memoria." "Docling stopped; its OCR models no longer use memory."
    exit 0
    ;;
  start)
    [[ -f "$ROOT/enabled" && -s "$env_file" && -s "$ROOT/image" ]] ||
      fail "Docling no está instalado. Despliega MyDGX con Docling activado." "Docling is not installed. Deploy MyDGX with Docling enabled."
    IMAGE="$(tr -d '\r\n' <"$ROOT/image")"
    [[ "$IMAGE" =~ ^[A-Za-z0-9._/:@+-]+$ ]] || fail "Imagen de Docling inválida." "Invalid Docling image."
    rm -f "$ROOT/stopped"
    case "$(container_state)" in
      running) ;;
      absent) create_container run -d ;;
      *) apply_restart_policy; "${docker_command[@]}" start "$NAME" >/dev/null ;;
    esac
    wait_for_health
    exit 0
    ;;
esac

[[ "$IMAGE" =~ ^[A-Za-z0-9._/:@+-]+$ ]] || fail "Imagen de Docling inválida." "Invalid Docling image."

mkdir -p "$ROOT"
chmod 0700 "$ROOT"
key_file="$ROOT/.api-key"
if [[ ! -s "$key_file" ]]; then
  python3 -c 'import secrets; print(secrets.token_urlsafe(48))' >"$key_file"
fi
chmod 0600 "$key_file"
api_key="$(tr -d '\r\n' <"$key_file")"
[[ "$api_key" =~ ^[A-Za-z0-9_-]{32,}$ ]] || fail "La clave local de Docling no es válida." "The local Docling key is not valid."

# Scanned books take minutes; Open WebUI waits for the synchronous answer.
cat >"$env_file" <<EOF
DOCLING_SERVE_API_KEY=$api_key
DOCLING_SERVE_ENABLE_UI=false
DOCLING_SERVE_MAX_SYNC_WAIT=900
DOCLING_SERVE_ENG_LOC_NUM_WORKERS=2
EOF
chmod 0600 "$env_file"
printf '%s\n' "$IMAGE" >"$ROOT/image"
chmod 0600 "$ROOT/image"

force_install="${MYDGX_FORCE_INSTALL:-0}"
[[ "$force_install" =~ ^[01]$ ]] || fail "MYDGX_FORCE_INSTALL debe valer 0 o 1." "MYDGX_FORCE_INSTALL must be 0 or 1."
fingerprint="$(
  { printf 'image=%s\nport=%s\n' "$IMAGE" "$PORT"; sha256sum "$env_file"; } |
    sha256sum | cut -d' ' -f1
)"
installed_fingerprint=""
[[ -f "$ROOT/.install-fingerprint" ]] && installed_fingerprint="$(cat "$ROOT/.install-fingerprint")"
state="$(container_state)"
touch "$ROOT/enabled"
chmod 0600 "$ROOT/enabled"
printf '%s\n' "$autostart" >"$ROOT/autostart"
chmod 0600 "$ROOT/autostart"

save_fingerprint() {
  printf '%s\n' "$fingerprint" >"$ROOT/.install-fingerprint"
  chmod 0600 "$ROOT/.install-fingerprint"
}

refresh=0
[[ "$force_install" == "1" || "$fingerprint" != "$installed_fingerprint" || "$state" == "absent" ]] && refresh=1

# Deploying never starts a stopped Docling: not after a stop from Engines or Models, and not at
# all unless it starts with the DGX. A Docling that is running keeps running.
if [[ -f "$ROOT/stopped" || ( "$autostart" == "0" && "$state" != "running" ) ]]; then
  if [[ "$refresh" == "1" ]]; then
    create_container create
    save_fingerprint
  else
    apply_restart_policy
  fi
  say "Docling instalado y detenido; arráncalo desde Motores o Modelos cuando lo necesites." "Docling is installed and stopped; start it from Engines or Models when you need it."
  exit 0
fi

if [[ "$refresh" == "0" && "$state" == "running" ]]; then
  apply_restart_policy
  say "Docling ya está disponible en http://127.0.0.1:$PORT." "Docling is already available at http://127.0.0.1:$PORT."
  exit 0
fi
create_container run -d
save_fingerprint
wait_for_health
