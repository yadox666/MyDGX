#!/usr/bin/env bash
# Root side of the dashboard's component installer. Installed as
# /usr/local/libexec/mydgx-components; sudoers allows exactly "whisper", "tts" and "units".
# It only runs root-owned copies of the installers, never scripts from the MyDGX checkout,
# because that checkout belongs to the service user.
set -euo pipefail

PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
unset LD_LIBRARY_PATH LD_PRELOAD

INSTALLERS=/usr/local/libexec/mydgx-installers
CONFIG=/etc/mydgx/components.env

fail() {
  printf 'ERROR: %s\n' "$1" >&2
  exit 1
}

[[ "$EUID" -eq 0 ]] || fail "mydgx-components must run as root."
[[ $# -eq 1 ]] || fail "Usage: mydgx-components whisper|tts|units"
[[ -f "$CONFIG" && ! -L "$CONFIG" && "$(stat -c %u "$CONFIG")" == "0" ]] ||
  fail "$CONFIG is missing; run a deploy with --repair --interactive first."

config_value() {
  sed -n "s/^$1=//p" "$CONFIG" | head -n 1
}

APP_ROOT="$(config_value MYDGX_ROOT)"
SERVICE_USER="$(config_value MYDGX_SERVICE_USER)"
LANGUAGE="$(config_value MYDGX_LANGUAGE)"
[[ "$APP_ROOT" =~ ^/[A-Za-z0-9._/-]+$ && -x "$APP_ROOT/start.sh" ]] || fail "Invalid MyDGX path in $CONFIG."
[[ "$SERVICE_USER" =~ ^[A-Za-z0-9._-]+$ ]] && id "$SERVICE_USER" >/dev/null 2>&1 ||
  fail "Invalid service user in $CONFIG."
[[ "$LANGUAGE" == "es" ]] || LANGUAGE=en
SERVICE_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6)"
[[ "$SERVICE_HOME" =~ ^/[A-Za-z0-9._/-]+$ ]] || fail "Could not resolve the service user's home."

# Same rule as the backend's huggingface_cache_dir(): HF_HOME from .env, else ~/.cache/huggingface.
# The folder is created as the service user and must resolve inside that user's home.
hf_hub_dir() {
  local home_value hub resolved
  home_value="$(sed -n 's/^HF_HOME=//p' "$APP_ROOT/.env" 2>/dev/null | tail -n 1 | tr -d "\"'\r")"
  [[ "$home_value" =~ ^[A-Za-z0-9._/~-]+$ ]] || home_value="~/.cache/huggingface"
  [[ "$home_value" != "~"* ]] || home_value="$SERVICE_HOME${home_value#\~}"
  hub="$home_value/hub"
  runuser -u "$SERVICE_USER" -- mkdir -p -- "$hub" 2>/dev/null || true
  resolved="$(realpath -e -- "$hub" 2>/dev/null || true)"
  if [[ "$resolved" == "$SERVICE_HOME"/* && "$resolved" =~ ^/[A-Za-z0-9._/-]+$ ]]; then
    printf '%s\n' "$resolved"
  else
    printf -- '-\n'
  fi
}

export MYDGX_LANGUAGE="$LANGUAGE" MYDGX_FORCE_INSTALL=0
case "$1" in
  whisper)
    exec "$INSTALLERS/install-whisper.sh" "$APP_ROOT" "" "" "$(hf_hub_dir)"
    ;;
  tts)
    hub="$(hf_hub_dir)"
    [[ "$hub" != "-" ]] || fail "The Hugging Face cache must be a folder inside $SERVICE_HOME."
    exec "$INSTALLERS/install-tts.sh" "$APP_ROOT" "$hub"
    ;;
  units)
    exec "$INSTALLERS/install-systemd.sh" --units-only "$APP_ROOT" "$SERVICE_USER"
    ;;
  *)
    fail "Unknown component: $1"
    ;;
esac
