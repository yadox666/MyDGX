#!/usr/bin/env bash
# Apply or remove the GB10 clock cap. Fixed limits only: GPU 2200 MHz (balanced) or
# 1800 MHz (efficient), and 3000 MHz on the Cortex-X925 cores.
# The dashboard may call "apply", "apply-efficient" and "clear".
# systemd calls "boot", "boot-efficient" and "restore".
# No reboot, no kernel change, no package install.
set -euo pipefail

export PATH="/usr/sbin:/usr/bin:/sbin:/bin"
unset LD_LIBRARY_PATH LD_PRELOAD

# Ceilings, not pinned clocks: the GPU may idle below them.
GPU_BALANCED_RANGE="0,2200"
GPU_EFFICIENT_RANGE="0,1800"
# Only policies whose hardware maximum is above this are capped. The Cortex-A725
# cores top out at 2808 MHz; below that the scheduler moves busy threads onto them.
CPU_CAP_KHZ="3000000"
UNIT_NAME="mydgx-gb10-clock-cap.service"
UNIT_PATH="/etc/systemd/system/${UNIT_NAME}"
SELF="/usr/local/libexec/mydgx-gb10-clock-cap"
LOCK_PATH="/run/lock/mydgx-gb10-clock-cap.lock"
CPU_BASE="/sys/devices/system/cpu/cpufreq"

fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

if [[ "$#" -ne 1 ]]; then
  echo "Uso: mydgx-gb10-clock-cap apply|apply-efficient|boot|boot-efficient|restore|clear" >&2
  exit 2
fi
ACTION="$1"
case "$ACTION" in
  apply|boot)
    GPU_LOCK_RANGE="$GPU_BALANCED_RANGE"
    BOOT_ACTION="boot"
    ;;
  apply-efficient|boot-efficient)
    GPU_LOCK_RANGE="$GPU_EFFICIENT_RANGE"
    BOOT_ACTION="boot-efficient"
    ;;
  restore|clear) ;;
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
resolved="$(readlink -f -- "$nvidia_smi")"
[[ "$resolved" == /usr/* ]] || fail "nvidia-smi no está en una ruta del sistema"
gpu_list="$("$nvidia_smi" -L 2>/dev/null || true)"
grep -qi "GB10" <<<"$gpu_list" || fail "Este límite solo se aplica en una GPU GB10"

lock_held=0
hold_lock() {
  [[ "$lock_held" -eq 1 ]] && return 0
  mkdir -p /run/lock
  exec 9>"$LOCK_PATH"
  /usr/bin/flock -w 45 9 || fail "Ya hay un cambio de reloj en curso"
  lock_held=1
}

release_lock() {
  [[ "$lock_held" -eq 1 ]] || return 0
  /usr/bin/flock -u 9 || true
  lock_held=0
}

each_policy() {
  local policy="$1" mode="$2" max target
  [[ "$policy" =~ ^/sys/devices/system/cpu/cpufreq/policy[0-9]+$ ]] || return 1
  [[ -f "$policy/scaling_max_freq" && -f "$policy/cpuinfo_max_freq" ]] || return 1
  max="$(tr -cd '0-9' <"$policy/cpuinfo_max_freq")"
  [[ "$max" =~ ^[0-9]+$ ]] || return 1
  if [[ "$mode" == "cap" ]]; then
    (( max > CPU_CAP_KHZ )) || return 2
    if [[ -f "$policy/auto_select" ]]; then
      printf '0\n' >"$policy/auto_select" || return 1
    fi
    printf '%s\n' "$CPU_CAP_KHZ" >"$policy/scaling_max_freq"
  else
    printf '%s\n' "$max" >"$policy/scaling_max_freq" || return 1
    if [[ -f "$policy/auto_select" ]]; then
      printf '1\n' >"$policy/auto_select" || return 1
    fi
  fi
}

cap_cpu() {
  local policy capped=0 status
  shopt -s nullglob
  for policy in "$CPU_BASE"/policy[0-9]*; do
    [[ "$policy" =~ ^/sys/devices/system/cpu/cpufreq/policy[0-9]+$ ]] || continue
    status=0
    each_policy "$policy" cap || status=$?
    case "$status" in
      0) capped=1 ;;
      2) ;;
      *) return 1 ;;
    esac
  done
  shopt -u nullglob
  [[ "$capped" -eq 1 ]]
}

restore_cpu() {
  local policy failed=0
  shopt -s nullglob
  for policy in "$CPU_BASE"/policy[0-9]*; do
    [[ "$policy" =~ ^/sys/devices/system/cpu/cpufreq/policy[0-9]+$ ]] || continue
    each_policy "$policy" restore || failed=1
  done
  shopt -u nullglob
  return "$failed"
}

lock_gpu() {
  "$nvidia_smi" -lgc "$GPU_LOCK_RANGE"
}

reset_gpu() {
  "$nvidia_smi" -rgc
}

apply_clocks() {
  lock_gpu
  if ! cap_cpu; then
    reset_gpu || true
    restore_cpu || true
    fail "No se pudo limitar la CPU; la GPU quedó en su reloj de fábrica"
  fi
}

restore_clocks() {
  local failed=0
  reset_gpu || failed=1
  restore_cpu || failed=1
  return "$failed"
}

tmp=""
cleanup() {
  [[ -n "$tmp" && -f "$tmp" ]] && rm -f -- "$tmp"
}
trap cleanup EXIT

write_unit() {
  tmp="$(mktemp "${UNIT_PATH}.XXXXXX")"
  cat >"$tmp" <<EOF
[Unit]
Description=MyDGX GB10 clock cap (GPU max ${GPU_LOCK_RANGE#0,} MHz, Cortex-X925 max $((CPU_CAP_KHZ / 1000)) MHz)
After=nvidia-persistenced.service
Wants=nvidia-persistenced.service
Before=mydgx.service
StartLimitIntervalSec=300
StartLimitBurst=10

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/libexec/mydgx-gb10-clock-cap ${BOOT_ACTION}
ExecStop=/usr/local/libexec/mydgx-gb10-clock-cap restore
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  chmod 0644 "$tmp"
  mv -f "$tmp" "$UNIT_PATH"
  tmp=""
}

case "$ACTION" in
  boot|boot-efficient)
    hold_lock
    apply_clocks
    ;;
  restore)
    hold_lock
    restore_clocks
    ;;
  apply|apply-efficient)
    hold_lock
    write_unit
    systemctl daemon-reload
    if ! systemctl enable "$UNIT_NAME"; then
      rm -f -- "$UNIT_PATH"
      systemctl daemon-reload || true
      fail "No se pudo guardar el límite para el próximo arranque"
    fi
    release_lock
    # restart, not start: an active RemainAfterExit unit ignores start, so a new preset would not apply.
    if ! systemctl restart "$UNIT_NAME"; then
      systemctl disable "$UNIT_NAME" || true
      systemctl stop "$UNIT_NAME" || true
      hold_lock
      rm -f -- "$UNIT_PATH"
      systemctl daemon-reload || true
      restore_clocks
      fail "No se pudo aplicar el límite; los relojes quedan como estaban"
    fi
    echo "Límite aplicado"
    ;;
  clear)
    systemctl disable "$UNIT_NAME" >/dev/null 2>&1 || true
    systemctl stop "$UNIT_NAME" >/dev/null 2>&1 || true
    hold_lock
    rm -f -- "$UNIT_PATH"
    systemctl daemon-reload || true
    restore_clocks || fail "No se pudo devolver los relojes de fábrica. El límite no volverá a aplicarse al arrancar."
    echo "Límite quitado"
    ;;
esac
