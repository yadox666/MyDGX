#!/usr/bin/env bash
set -euo pipefail

PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH

[[ $# -eq 0 ]] || {
  echo "Este lector no acepta argumentos." >&2
  exit 2
}

ss_bin="$(command -v ss || true)"
[[ -n "$ss_bin" ]] || {
  echo "iproute2 (ss) no está instalado." >&2
  exit 1
}

exec "$ss_bin" -H -l -n -t -u -p
