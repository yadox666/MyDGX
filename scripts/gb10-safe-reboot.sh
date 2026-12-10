#!/usr/bin/env bash
# Reboot a GB10 after the post-load cool-down window.
#
# A reset ~10–30 s after heavy GPU work while the SoC is still ~50 °C has been
# linked to the early-boot GPU clock latch. Waiting until the GPU is idle and
# then holding ~90 s before shutdown -r avoids that window. Cold/idle machines
# reboot immediately.
#
# Usage (on the Spark, as a sudoers-limited MyDGX user):
#   ./scripts/gb10-safe-reboot.sh
# Exit codes: same as `sudo -n /usr/sbin/shutdown -r now`.
set -euo pipefail
export PATH="/usr/sbin:/usr/bin:/sbin:/bin"

IDLE_UTIL=5
IDLE_POWER=35
BUSY_UTIL=10
BUSY_POWER=40
WARM_TEMP=48
MAX_WAIT_IDLE=300
POST_IDLE_COOLDOWN=90

sample() {
  if ! command -v nvidia-smi >/dev/null 2>&1; then
    printf '0 0 0\n'
    return 0
  fi
  # utilization.gpu, temperature.gpu, power.draw — first GPU only
  nvidia-smi \
    --query-gpu=utilization.gpu,temperature.gpu,power.draw \
    --format=csv,noheader,nounits 2>/dev/null \
    | head -n1 \
    | tr -d ' ' \
    | awk -F, '{ printf "%d %d %.1f\n", ($1+0), ($2+0), ($3+0) }'
}

read -r util temp power <<<"$(sample)"
need_cooldown=0
if (( util >= BUSY_UTIL )) || awk -v p="$power" -v lim="$BUSY_POWER" 'BEGIN { exit !(p >= lim) }'; then
  need_cooldown=1
elif (( temp >= WARM_TEMP )); then
  need_cooldown=1
fi

if (( need_cooldown == 1 )); then
  printf 'MYDGX_COOLDOWN wait_idle util=%s temp=%s power=%s\n' "$util" "$temp" "$power"
  deadline=$((SECONDS + MAX_WAIT_IDLE))
  while (( SECONDS < deadline )); do
    read -r util temp power <<<"$(sample)"
    if (( util <= IDLE_UTIL )) && awk -v p="$power" -v lim="$IDLE_POWER" 'BEGIN { exit !(p <= lim) }'; then
      break
    fi
    sleep 5
  done
  printf 'MYDGX_COOLDOWN settle %ss (util=%s temp=%s power=%s)\n' \
    "$POST_IDLE_COOLDOWN" "$util" "$temp" "$power"
  sleep "$POST_IDLE_COOLDOWN"
else
  printf 'MYDGX_COOLDOWN skip util=%s temp=%s power=%s\n' "$util" "$temp" "$power"
fi

exec sudo -n /usr/sbin/shutdown -r now
