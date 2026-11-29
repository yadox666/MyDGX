#!/usr/bin/env bash
# Starts a throwaway headless GNOME Shell with the extension enabled, opens its menu and saves
# screenshots. The user's session, ~/.MyDGX and keyring are not touched.
#   tests/shell-smoke.sh OUTPUT_DIR [MYDGX_ENV_FILE]
# With MYDGX_ENV_FILE (the DGX's MyDGX .env), its MYDGX_API_KEY is used to reach the API on
# 127.0.0.1:8088; the copy lives in the temporary directory and is removed on exit.
set -euo pipefail

UUID="mydgx-tray@yadox666.github.io"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:?usage: shell-smoke.sh OUTPUT_DIR [MYDGX_ENV_FILE]}"
ENV_FILE="${2:-}"
SMOKE_LANG="${SMOKE_LANG:-es_ES.UTF-8}"

T="$(mktemp -d /tmp/mydgx-shell.XXXXXX)"
mkdir -p "$OUT"
cleanup() {
  if [[ -s "$OUT/shell.pid" ]]; then
    kill -9 "$(cat "$OUT/shell.pid")" 2>/dev/null || true
  fi
  rm -f -- "$T/home/.MyDGX/credentials/smoke.api-key"
  if mountpoint -q "$T/runtime/doc" 2>/dev/null; then
    fusermount3 -u "$T/runtime/doc" 2>/dev/null || fusermount -u "$T/runtime/doc" 2>/dev/null || true
  fi
  for _ in 1 2 3 4 5; do
    rm -rf -- "$T" 2>/dev/null
    [[ -e "$T" ]] || break
    sleep 1
  done
  return 0
}
trap cleanup EXIT
trap 'exit 1' INT TERM
mkdir -p -m 700 "$T"/home/.MyDGX/credentials "$T"/data/gnome-shell/extensions "$T"/data/gnome-shell/modes \
  "$T"/config "$T"/cache "$T"/runtime
cp -R "$HERE/$UUID" "$T/data/gnome-shell/extensions/"
if [[ -n "${SMOKE_BASELINE:-}" ]]; then
  printf '{"parentMode": "user", "enabledExtensions": []}\n' >"$T/data/gnome-shell/modes/mydgx-smoke.json"
else
  printf '{"parentMode": "user", "enabledExtensions": ["%s"]}\n' "$UUID" >"$T/data/gnome-shell/modes/mydgx-smoke.json"
fi

python3 - "$T/home/.MyDGX" "$ENV_FILE" <<'PY'
import json, os, pathlib, sys, uuid

root = pathlib.Path(sys.argv[1])
env_file = sys.argv[2]
connection_id = str(uuid.uuid4()).upper()
tunnel = {
    "enabled": False, "localAPIPort": 18088, "remoteAPIHost": "127.0.0.1", "remoteAPIPort": 8088,
    "localOpenWebUIPort": 13000, "remoteOpenWebUIHost": "127.0.0.1", "remoteOpenWebUIPort": 3000,
    "localComfyUIPort": 18188, "remoteComfyUIHost": "127.0.0.1", "remoteComfyUIPort": 8188,
    "localGatewayPort": 4000, "remoteGatewayHost": "127.0.0.1", "remoteGatewayPort": 4000,
    "localDGXDashboardPort": 11000, "remoteDGXDashboardHost": "127.0.0.1", "remoteDGXDashboardPort": 11000,
}
connection = {
    "id": connection_id, "alias": "Spark smoke", "kind": "local", "scheme": "http",
    "apiHost": "127.0.0.1", "apiPort": 8088, "dashboardPath": "/", "apiKeyAccount": "smoke",
    "caCertificatePath": "", "refreshIntervalSeconds": 3,
    "ssh": {"host": "", "user": "", "port": 22, "publicHost": "", "publicPort": 65022, "identityFile": ""},
    "tunnel": tunnel, "deployment": {"sourcePath": "", "remoteDirectory": "MyDGX-Dashboard"},
}
config = root / "config"
config.write_text(json.dumps({"version": 2, "activeConnectionID": connection_id, "connections": [connection]}))
os.chmod(config, 0o600)
if env_file:
    for line in pathlib.Path(env_file).expanduser().read_text(encoding="utf-8").splitlines():
        if line.startswith("MYDGX_API_KEY="):
            key = root / "credentials" / "smoke.api-key"
            key.write_text(line.split("=", 1)[1].strip().strip("'\"") + "\n")
            os.chmod(key, 0o600)
            break
PY

export HOME="$T/home" XDG_DATA_HOME="$T/data" XDG_DATA_DIRS="$T/data:/usr/local/share:/usr/share" \
  XDG_CONFIG_HOME="$T/config" XDG_CACHE_HOME="$T/cache" XDG_RUNTIME_DIR="$T/runtime" \
  LANG="$SMOKE_LANG" LC_ALL="$SMOKE_LANG"
unset DISPLAY WAYLAND_DISPLAY

dbus-run-session -- bash -s "$UUID" "$OUT" "${SMOKE_SHELL_ARGS:-}" <<'INNER'
set -u
UUID="$1"
OUT="$2"
read -r -a EXTRA_ARGS <<<"$3"
step() { printf '%s %s\n' "$(date +%T)" "$*" >>"$OUT/steps.txt"; }
call() { timeout 8 gdbus call --session --timeout 6 "$@"; }
shell_eval() {
  call --dest org.gnome.Shell --object-path /org/gnome/Shell --method org.gnome.Shell.Eval "$1"
}
screenshot() {
  call --dest org.gnome.Shell --object-path /org/gnome/Shell/Screenshot \
    --method org.gnome.Shell.Screenshot.Screenshot false false "$OUT/$1" >>"$OUT/steps.txt" 2>&1
}
gnome-shell --headless --virtual-monitor "${SMOKE_MONITOR:-1280x800}" --wayland --no-x11 --unsafe-mode --mode=mydgx-smoke "${EXTRA_ARGS[@]}" >"$OUT/shell.log" 2>&1 &
echo $! >"$OUT/shell.pid"
step "shell started"
ready=
for _ in $(seq 1 6); do
  if call --dest org.gnome.Shell --object-path /org/gnome/Shell \
    --method org.freedesktop.DBus.Properties.Get org.gnome.Shell ShellVersion >>"$OUT/steps.txt" 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ -z "$ready" ]]; then
  step "shell does not answer D-Bus"
  if command -v gdb >/dev/null; then
    timeout 60 gdb -p "$(cat "$OUT/shell.pid")" -batch -ex "thread 1" -ex "bt 40" \
      -ex "call (void)gjs_dumpstack()" >"$OUT/backtrace.txt" 2>&1
  fi
  kill -9 "$(cat "$OUT/shell.pid")" 2>/dev/null
  exit 1
fi
step "shell answers D-Bus"
sleep 10
call --dest org.gnome.Shell --object-path /org/gnome/Shell \
  --method org.gnome.Shell.Extensions.GetExtensionInfo "$UUID" >"$OUT/extension-info.txt" 2>&1
step "extension info"
shell_eval "const b = Main.panel.statusArea['$UUID']; b ? (b.menu.open(), 'menu open: ' + b._label.text) : 'indicator missing'" >"$OUT/eval.txt" 2>&1
sleep 2
screenshot menu.png
shell_eval "const b = Main.panel.statusArea['$UUID']; const s = b.menu._getMenuItems().find(i => i.menu && i.label?.text === 'Arrancar otro perfil' || i.label?.text === 'Start another profile'); s ? (s.setSubmenuShown(true), 'submenu open: ' + s.menu._getMenuItems().map(i => i.label?.text ?? '-').join(' | ')) : 'submenu missing'" >>"$OUT/eval.txt" 2>&1
sleep 1
screenshot profiles.png
shell_eval "Main.panel.statusArea['$UUID'].menu.close(); 'closed'" >>"$OUT/eval.txt" 2>&1
step "done"
kill -9 "$(cat "$OUT/shell.pid")" 2>/dev/null
INNER

grep -E "JS ERROR|JS WARNING|mydgx|MyDGX|Extension" "$OUT/shell.log" >"$OUT/errors.txt" || true
echo "Resultados en $OUT"
