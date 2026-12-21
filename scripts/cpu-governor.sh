#!/usr/bin/env bash
# Switch every cpufreq policy between "performance" (GPU busy) and "schedutil" (GPU idle).
# The dashboard calls "performance" and "schedutil"; nothing else is accepted.
# Frequency limits are left alone, so the GB10 clock cap keeps working on top of this.
# No reboot, no kernel change, no package install.
set -euo pipefail

export PATH="/usr/sbin:/usr/bin:/sbin:/bin"
unset LD_LIBRARY_PATH LD_PRELOAD

SELF="/usr/local/libexec/mydgx-cpu-governor"
LOCK_PATH="/run/lock/mydgx-cpu-governor.lock"
CPU_BASE="/sys/devices/system/cpu/cpufreq"

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

if [[ "$#" -ne 1 ]]; then
  echo "Uso: mydgx-cpu-governor performance|schedutil" >&2
  exit 2
fi
case "$1" in
  performance|schedutil) WANTED="$1" ;;
  *)
    echo "Acción no permitida" >&2
    exit 2
    ;;
esac

[[ "$(id -u)" -eq 0 ]] || fail "Este ajuste se aplica como root"

here="$(readlink -f -- "$0")"
expected="$(readlink -f -- "$SELF")"
[[ -n "$here" && "$here" == "$expected" && -f "$SELF" && ! -L "$SELF" ]] ||
  fail "Solo se ejecuta la copia instalada"

command -v nvidia-smi >/dev/null 2>&1 || fail "nvidia-smi no está disponible"
nvidia_smi="$(command -v nvidia-smi)"
[[ "$nvidia_smi" == /usr/bin/nvidia-smi || "$nvidia_smi" == /usr/sbin/nvidia-smi ]] ||
  fail "nvidia-smi no está en una ruta del sistema"
grep -qi "GB10" <<<"$("$nvidia_smi" -L 2>/dev/null || true)" ||
  fail "Este ajuste solo se aplica en una GPU GB10"

mkdir -p /run/lock
exec 9>"$LOCK_PATH"
/usr/bin/flock -w 10 9 || fail "Ya hay un cambio de gobernador en curso"

changed=0
seen=0
shopt -s nullglob
for policy in "$CPU_BASE"/policy[0-9]*; do
  [[ "$policy" =~ ^/sys/devices/system/cpu/cpufreq/policy[0-9]+$ ]] || continue
  [[ -f "$policy/scaling_governor" && -f "$policy/scaling_available_governors" ]] || continue
  target="$WANTED"
  available=" $(tr -s '[:space:]' ' ' <"$policy/scaling_available_governors") "
  if [[ "$available" != *" $target "* ]]; then
    # Kernels without schedutil still idle down with ondemand.
    [[ "$target" == schedutil && "$available" == *" ondemand "* ]] || continue
    target="ondemand"
  fi
  seen=1
  current="$(tr -d '[:space:]' <"$policy/scaling_governor")"
  [[ "$current" == "$target" ]] && continue
  printf '%s\n' "$target" >"$policy/scaling_governor" || fail "No se pudo cambiar el gobernador de ${policy##*/}"
  changed=$((changed + 1))
done
shopt -u nullglob

[[ "$seen" -eq 1 ]] || fail "Ninguna política cpufreq admite el gobernador $WANTED"
echo "Gobernador $WANTED (${changed} políticas cambiadas)"
