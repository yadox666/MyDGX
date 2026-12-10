#!/usr/bin/env bash
# Root helper for Sistema → Componentes → Escritorio Linux.
# Installed as /usr/local/libexec/mydgx-serverize-desktop; sudoers allows only
# "disable" and "enable". Runs the root-owned serverize copy, never the checkout.
set -euo pipefail

PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
unset LD_LIBRARY_PATH LD_PRELOAD

SERVERIZE=/usr/local/libexec/mydgx-serverize-os
CONFIG=/etc/mydgx/components.env

fail() {
  printf 'ERROR: %s\n' "$1" >&2
  exit 1
}

[[ "$EUID" -eq 0 ]] || fail "mydgx-serverize-desktop must run as root."
[[ $# -eq 1 ]] || fail "Usage: mydgx-serverize-desktop disable|enable"
[[ -x "$SERVERIZE" && ! -L "$SERVERIZE" ]] ||
  fail "$SERVERIZE is missing; run a deploy with --repair --interactive first."
[[ -f "$CONFIG" && ! -L "$CONFIG" && "$(stat -c %u "$CONFIG")" == "0" ]] ||
  fail "$CONFIG is missing; run a deploy with --repair --interactive first."

LANGUAGE="$(sed -n 's/^MYDGX_LANGUAGE=//p' "$CONFIG" | head -n1)"
[[ "$LANGUAGE" == "es" ]] || LANGUAGE=en
export MYDGX_LANGUAGE="$LANGUAGE"
export MYDGX_SERVERIZE_DASHBOARD=1

case "$1" in
  disable)
    exec "$SERVERIZE" --disable --confirm DISABLE-DESKTOP-SERVICES
    ;;
  enable)
    exec "$SERVERIZE" --enable --confirm ENABLE-DESKTOP-SERVICES
    ;;
  *)
    fail "Unknown action: $1 (use disable|enable)"
    ;;
esac
