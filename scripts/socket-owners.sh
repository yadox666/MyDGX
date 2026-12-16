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

"$ss_bin" -H -l -n -t -u -p
# Only sshd-owned connections: they link each SSH client to the ports it tunnels.
echo "# mydgx-ssh-established"
"$ss_bin" -H -n -t -p state established | grep -E 'users:\(\("sshd' || true
