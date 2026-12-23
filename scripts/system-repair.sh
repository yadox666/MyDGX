#!/usr/bin/env bash
set -euo pipefail

export PATH="/usr/local/cuda-13.0/bin:/usr/local/cuda-13/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# Never block on debconf/needrestart prompts during unattended repair.
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE="${NEEDRESTART_MODE:-a}"
export NEEDRESTART_SUSPEND="${NEEDRESTART_SUSPEND:-1}"
export DEBCONF_NONINTERACTIVE_SEEN=true
export UCF_FORCE_CONFFOLD=1

MODE="${1:---check}"
# Built-in target for --update-llama; keep in sync with backend LLAMA_CPP_TARGET_REF.
LLAMA_UPDATE_REF="${MYDGX_LLAMA_UPDATE_REF:-b13565}"
CONFIG_FILE="/etc/mydgx/repair.env"
configured_ref=""
if [[ -r "$CONFIG_FILE" ]]; then
  configured_ref="$(sed -nE 's/^MYDGX_LLAMA_CPP_REF=([A-Za-z0-9._\/-]+)$/\1/p' "$CONFIG_FILE")"
fi
LLAMA_REF="${MYDGX_LLAMA_CPP_REF:-${configured_ref:-$LLAMA_UPDATE_REF}}"
FORCE_LLAMA_BUILD="${MYDGX_FORCE_LLAMA_CPP_BUILD:-0}"
CUDA_ARCH="${MYDGX_CUDA_ARCH:-121}"
STATE_DIR="/var/lib/mydgx"
BUILD_STATE="$STATE_DIR/llama-build.fingerprint"
REPORT_FILE="$STATE_DIR/integrity.env"
LLAMA_SRC="/var/cache/mydgx/llama.cpp"
LLAMA_BUILD="/var/cache/mydgx/llama-build"
LLAMA_REF_STATE="/var/cache/mydgx/llama-ref"
LLAMA_TOOLS=(llama-server llama-cli llama-quantize llama-gguf-split)
# Hard caps so a hung dpkg/apt never leaves the UI "running" forever.
APT_FIX_TIMEOUT_SECS="${MYDGX_APT_FIX_TIMEOUT_SECS:-900}"
APT_CHECK_TIMEOUT_SECS="${MYDGX_APT_CHECK_TIMEOUT_SECS:-120}"

log() {
  printf 'mydgx-repair: %s\n' "$*"
}

fail() {
  printf 'mydgx-repair: ERROR: %s\n' "$*" >&2
  exit 1
}

run_bounded() {
  local seconds="$1"
  shift
  if command -v timeout >/dev/null 2>&1; then
    # Kill the whole process group if apt/dpkg spawn helpers that ignore SIGTERM.
    timeout --foreground -k 20 "$seconds" "$@"
  else
    "$@"
  fi
}

ensure_rootfs_writable() {
  # Mid-upgrade I/O errors remount / with errors=remount-ro; apt then leaves iHR packages.
  local opts probe="/var/lib/dpkg/.mydgx-write-probe"
  opts="$(findmnt -no OPTIONS / 2>/dev/null || true)"
  if [[ ",${opts}," == *",ro,"* ]] || [[ "$opts" == ro ]]; then
    log "Remontando / en lectura-escritura (estaba en solo lectura)"
    mount -o remount,rw / || fail "no se pudo remontar / en lectura-escritura"
  fi
  if ! touch "$probe" 2>/dev/null; then
    log "Reintentando remount rw: no se pudo escribir en /var/lib/dpkg"
    mount -o remount,rw / || fail "no se pudo remontar / en lectura-escritura"
    touch "$probe" || fail "/ sigue sin aceptar escritura; revisa el disco"
  fi
  rm -f "$probe"
}

reinst_required_packages() {
  # dpkg Status-Abbrev: 3rd char R = reinst-required; 2nd char H = half-installed.
  # After remount-ro mid-upgrade these stay broken: apt-get -f alone will not fetch them.
  dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' 2>/dev/null |
    awk '$1 ~ /R/ || $1 ~ /^.H/ { print $2 }'
}

# DGX kernels ship prebuilt nvidia*.ko; dkms autoinstall then aborts with
# "already installed … override by specifying --force" and leaves linux-image iF.
finish_dkms_already_installed() {
  command -v dkms >/dev/null 2>&1 || return 0
  local module version kernel
  while IFS=$'\t' read -r module version kernel; do
    [[ -n "$module" && -n "$version" && -n "$kernel" ]] || continue
    log "DKMS: instalando $module/$version en $kernel (estaba built)"
    dkms install "$module/$version" -k "$kernel" --force >/dev/null 2>&1 ||
      dkms install "$module/$version" -k "$kernel" >/dev/null 2>&1 || true
  done < <(
    dkms status 2>/dev/null |
      awk -F'[,/:]' '
        tolower($0) ~ /: *built/ {
          gsub(/^ +| +$/, "", $1); gsub(/^ +| +$/, "", $2); gsub(/^ +| +$/, "", $3);
          if ($1 != "" && $2 != "" && $3 != "") print $1 "\t" $2 "\t" $3
        }'
  )

  # If modules are installed for a half-configured linux-image-*, skip the hook that
  # re-runs autoinstall without --force and finish dpkg configure.
  local -a stuck_images=()
  mapfile -t stuck_images < <(
    dpkg-query -W -f='${db:Status-Abbrev} ${binary:Package}\n' 2>/dev/null |
      awk '$1 ~ /^i[FHU]/ && $2 ~ /^linux-image-/ { print $2 }'
  )
  ((${#stuck_images[@]})) || return 0
  local img ver hook="/etc/kernel/postinst.d/dkms" disabled=0
  for img in "${stuck_images[@]}"; do
    ver="${img#linux-image-}"
    if ! dkms status 2>/dev/null | grep -F "$ver" | grep -qi 'installed'; then
      continue
    fi
    if [[ -x "$hook" && "$disabled" -eq 0 ]]; then
      mv "$hook" "${hook}.mydgx-disabled"
      disabled=1
      log "DKMS ya instalado para $ver; se omite el hook postinst que falla sin --force"
    fi
    dpkg --configure "$img" >/dev/null 2>&1 || true
  done
  if [[ "$disabled" -eq 1 && -f "${hook}.mydgx-disabled" ]]; then
    mv "${hook}.mydgx-disabled" "$hook"
  fi
}

fix_interrupted_apt() {
  log "Reparando configuración de paquetes interrumpida (límite ${APT_FIX_TIMEOUT_SECS}s)"
  ensure_rootfs_writable
  # Apport MaxReports spam hides the real dpkg error in captured logs.
  if [[ -f /etc/default/apport ]]; then
    sed -i 's/^enabled=.*/enabled=0/' /etc/default/apport 2>/dev/null || true
  fi
  local -a reinstate=()
  mapfile -t reinstate < <(reinst_required_packages || true)
  if ((${#reinstate[@]})); then
    log "Reinstalando ${#reinstate[@]} paquetes half-installed/reinst-required"
    # Prefer cache; network fetch is fine if the archive is incomplete.
    run_bounded "$APT_FIX_TIMEOUT_SECS" apt-get -o DPkg::Lock::Timeout=60 install --reinstall -y \
      -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
      "${reinstate[@]}" ||
      log "reinstall parcial; se continúa con dpkg/apt -f"
  fi
  # configure -a often fails on dependency order after a partial upgrade; apt -f is the real fix.
  if ! run_bounded "$APT_FIX_TIMEOUT_SECS" dpkg --configure -a; then
    log "dpkg --configure -a incompleto; se continúa con apt-get -f install"
  fi
  run_bounded "$APT_FIX_TIMEOUT_SECS" apt-get -o DPkg::Lock::Timeout=60 -f install -y \
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold ||
    fail "apt-get -f install falló o agotó el tiempo (${APT_FIX_TIMEOUT_SECS}s)"
  # Second pass: -f can leave new reinst-required edges after unpacking.
  mapfile -t reinstate < <(reinst_required_packages || true)
  if ((${#reinstate[@]})); then
    log "Segunda pasada: reinstall de ${#reinstate[@]} paquetes pendientes"
    run_bounded "$APT_FIX_TIMEOUT_SECS" apt-get -o DPkg::Lock::Timeout=60 install --reinstall -y \
      -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
      "${reinstate[@]}" ||
      fail "no se pudieron reinstalar paquetes half-installed"
    run_bounded "$APT_FIX_TIMEOUT_SECS" dpkg --configure -a || true
    run_bounded "$APT_FIX_TIMEOUT_SECS" apt-get -o DPkg::Lock::Timeout=60 -f install -y \
      -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold ||
      fail "apt-get -f install falló tras reinstalar"
  fi
  finish_dkms_already_installed
  if ! run_bounded "$APT_FIX_TIMEOUT_SECS" dpkg --configure -a; then
    log "dpkg --configure -a tras DKMS incompleto; se continúa"
  fi
  run_bounded "$APT_FIX_TIMEOUT_SECS" apt-get -o DPkg::Lock::Timeout=60 -f install -y \
    -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold ||
    fail "apt-get -f install falló tras reparar DKMS"
  run_bounded "$APT_CHECK_TIMEOUT_SECS" apt-get check ||
    fail "apt-get check sigue fallando tras reparar dpkg"
}

if [[ "$MODE" == "--update-llama" ]]; then
  [[ "$EUID" -eq 0 ]] || fail "Actualizar llama.cpp requiere root."
  LLAMA_REF="$LLAMA_UPDATE_REF"
  FORCE_LLAMA_BUILD=1
fi

if [[ "$MODE" == "--fix-apt" ]]; then
  [[ "$EUID" -eq 0 ]] || fail "Reparar APT interrumpido requiere root."
  fix_interrupted_apt
  log "APT recuperado"
  exit 0
fi

if [[ "$MODE" == "--drop-caches" ]]; then
  [[ "$EUID" -eq 0 ]] || fail "Vaciar la caché de páginas requiere root."
  sync
  echo 3 > /proc/sys/vm/drop_caches
  exit 0
fi

# journald cannot drop one unit's entries: the purge rotates and vacuums the whole journal.
if [[ "$MODE" == "--purge-journal" ]]; then
  [[ "$EUID" -eq 0 ]] || fail "Purgar el diario del sistema requiere root."
  journalctl --rotate
  journalctl --vacuum-time=1s
  exit 0
fi

# Containers keep writing to the same file, so it is emptied in place instead of deleted.
if [[ "$MODE" == "--purge-docker-logs" ]]; then
  [[ "$EUID" -eq 0 ]] || fail "Purgar los logs de Docker requiere root."
  [[ -d /var/lib/docker/containers ]] || exit 0
  find /var/lib/docker/containers -mindepth 2 -maxdepth 2 -type f -name '*-json.log*' -print0 |
    while IFS= read -r -d '' log_file; do
      if [[ "$log_file" == *-json.log ]]; then
        truncate -s 0 -- "$log_file"
      else
        rm -f -- "$log_file"
      fi
    done
  exit 0
fi

[[ "$MODE" == "--check" || "$MODE" == "--repair" || "$MODE" == "--boot" || "$MODE" == "--update-llama" || "$MODE" == "--fix-apt" ]] ||
  fail "Modo no permitido: $MODE"
[[ "$LLAMA_REF" =~ ^[A-Za-z0-9._/-]+$ ]] || fail "Revisión llama.cpp inválida."
[[ "$FORCE_LLAMA_BUILD" =~ ^[01]$ ]] || fail "MYDGX_FORCE_LLAMA_CPP_BUILD debe valer 0 o 1."
[[ "$CUDA_ARCH" =~ ^[0-9]+$ ]] || fail "Arquitectura CUDA inválida."

if [[ "$MODE" != "--check" && "$EUID" -ne 0 ]]; then
  fail "Los modos de reparación requieren root."
fi

export PATH="/usr/local/cuda-13.0/bin:/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

current_kernel="$(uname -r)"
latest_kernel="$current_kernel"
if [[ -d /lib/modules ]]; then
  # Ignore non-version directories such as /lib/modules/kernel, left behind by DKMS.
  latest_kernel="$(
    find /lib/modules -mindepth 1 -maxdepth 1 -type d -printf '%f\n' 2>/dev/null |
      grep -E '^[0-9]+\.[0-9]+' |
      sort -V |
      tail -n1
  )"
  latest_kernel="${latest_kernel:-$current_kernel}"
fi
reboot_required=0
[[ -f /var/run/reboot-required || "$latest_kernel" != "$current_kernel" ]] && reboot_required=1

apt_ok=1
dpkg_ok=1
if command -v apt-get >/dev/null 2>&1; then
  if [[ "$MODE" == "--check" && "$EUID" -ne 0 ]]; then
    apt-get -s check >/dev/null 2>&1 || apt_ok=0
  else
    apt-get check >/dev/null 2>&1 || apt_ok=0
  fi
fi
if command -v dpkg >/dev/null 2>&1; then
  [[ -z "$(dpkg --audit 2>/dev/null)" ]] || dpkg_ok=0
fi

if [[ "$MODE" == "--repair" && ("$apt_ok" == "0" || "$dpkg_ok" == "0") ]]; then
  fix_interrupted_apt
  apt_ok=1
  dpkg_ok=1
fi

dkms_ok=1
if command -v dkms >/dev/null 2>&1; then
  if [[ "$MODE" =~ ^(--boot|--repair)$ ]] && ! dkms status 2>/dev/null | grep -qiE 'added|built'; then
    log "DKMS: módulos ya instalados para los kernels presentes ($current_kernel → $latest_kernel)"
  elif [[ "$MODE" =~ ^(--boot|--repair)$ ]]; then
    log "Verificando módulos DKMS para los kernels instalados ($current_kernel → $latest_kernel)"
    if ! dkms autoinstall; then
      # Same "already installed" trap as apt upgrade on DGX NVIDIA kernels.
      finish_dkms_already_installed
      dkms autoinstall || dkms_ok=0
    fi
  elif dkms status 2>/dev/null | grep -qiE 'added|built'; then
    dkms_ok=0
  fi
fi

nvidia_ok=0
driver_version="not-detected"
if command -v nvidia-smi >/dev/null 2>&1; then
  driver_version="$(
    nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null |
      sort -u | paste -sd, - || true
  )"
  driver_version="${driver_version:-not-detected}"
  [[ -n "$driver_version" ]] && nvidia_ok=1
  [[ "$driver_version" == "not-detected" ]] && nvidia_ok=0
fi

container_runtime_ok=1
if command -v docker >/dev/null 2>&1; then
  if ! command -v nvidia-ctk >/dev/null 2>&1; then
    container_runtime_ok=0
  elif [[ "$MODE" =~ ^(--boot|--repair)$ ]]; then
    log "Verificando runtime NVIDIA para Docker"
    docker_config_before="$(sha256sum /etc/docker/daemon.json 2>/dev/null || true)"
    if ! ctk_output="$(nvidia-ctk runtime configure --runtime=docker 2>&1)"; then
      printf '%s\n' "$ctk_output" >&2
      container_runtime_ok=0
    fi
    docker_config_after="$(sha256sum /etc/docker/daemon.json 2>/dev/null || true)"
    if [[ "$docker_config_before" != "$docker_config_after" && -d /run/systemd/system ]] &&
       systemctl is-active docker >/dev/null 2>&1; then
      systemctl try-restart docker || container_runtime_ok=0
    fi
  fi
fi

nvcc_version="not-detected"
if command -v nvcc >/dev/null 2>&1; then
  nvcc_version="$(nvcc --version | sed -nE 's/.*release ([0-9.]+).*/\1/p')"
  nvcc_version="${nvcc_version:-unknown}"
fi

llama_ok=1
for tool in "${LLAMA_TOOLS[@]}"; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    llama_ok=0
  elif [[ "$tool" != "llama-quantize" ]] && ! "$tool" --version >/dev/null 2>&1; then
    llama_ok=0
  fi
done

fingerprint="$(
  printf '%s\n' \
    "kernel=$current_kernel" \
    "driver=$driver_version" \
    "cuda=$nvcc_version" \
    "cuda_arch=$CUDA_ARCH" \
    "llama_ref=$LLAMA_REF" |
    sha256sum | awk '{print $1}'
)"
installed_fingerprint=""
[[ -f "$BUILD_STATE" ]] && installed_fingerprint="$(cat "$BUILD_STATE")"
llama_repair_required=0
[[ "$llama_ok" == "1" && "$fingerprint" == "$installed_fingerprint" ]] ||
  llama_repair_required=1
llama_rebuilt=0

if [[ "$MODE" != "--check" &&
      ("$FORCE_LLAMA_BUILD" == "1" || "$llama_ok" == "0" || "$fingerprint" != "$installed_fingerprint") ]]; then
  command -v git >/dev/null 2>&1 || fail "Falta git para reparar llama.cpp."
  command -v cmake >/dev/null 2>&1 || fail "Falta cmake para reparar llama.cpp."
  command -v ninja >/dev/null 2>&1 || fail "Falta ninja para reparar llama.cpp."
  command -v nvcc >/dev/null 2>&1 || fail "Falta CUDA/nvcc para compilar llama.cpp."

  log "Recompilando llama.cpp por cambio de kernel/CUDA/driver/revisión"
  install -d -m 0755 "$STATE_DIR" "$(dirname "$LLAMA_SRC")"
  if [[ ! -d "$LLAMA_SRC/.git" ]]; then
    git clone --filter=blob:none https://github.com/ggml-org/llama.cpp.git "$LLAMA_SRC"
  fi
  case "$LLAMA_REF" in
    b13565) expected_commit="223a76a1f31bb95728a96ea5278a11c5f469a9c3" ;;
    b13034) expected_commit="04a0341f21138bd25e19bc04ecfd4df38dd0866f" ;;
    b12669) expected_commit="30ec35ae2e27f1eca486af02b9d3d53fa7a26950" ;;
    v1.0.0) expected_commit="b1b770d90d94cad9e9ea5b993bdbc383a522fb28" ;;
    b10679) expected_commit="50f068ffffc3e0e4c9c2e4139281c6075224f429" ;;
    *) expected_commit="" ;;
  esac
  [[ "$LLAMA_REF" =~ ^[0-9a-f]{40}$ ]] && expected_commit="$LLAMA_REF"
  [[ -n "$expected_commit" ]] ||
    fail "La revisión $LLAMA_REF de llama.cpp no está fijada; usa el commit completo (40 hex) en MYDGX_LLAMA_CPP_REF."
  if [[ "$(git -C "$LLAMA_SRC" rev-parse HEAD)" != "$expected_commit" ]]; then
    git -C "$LLAMA_SRC" fetch --depth 1 origin "$LLAMA_REF"
    # Annotated tags (v1.0.0) fetch the tag object; peel it to the commit.
    [[ "$(git -C "$LLAMA_SRC" rev-parse 'FETCH_HEAD^{commit}')" == "$expected_commit" ]] ||
      fail "La etiqueta $LLAMA_REF de llama.cpp ya no apunta al commit fijado $expected_commit."
    git -C "$LLAMA_SRC" checkout --detach "$expected_commit"
  fi
  rm -rf "$LLAMA_BUILD.new"
  cmake -S "$LLAMA_SRC" -B "$LLAMA_BUILD.new" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CUDA_ARCHITECTURES="$CUDA_ARCH" \
    -DBUILD_SHARED_LIBS=OFF \
    -DGGML_CUDA=ON \
    -DGGML_BLAS=ON \
    -DGGML_BLAS_VENDOR=OpenBLAS \
    -DGGML_CCACHE=ON \
    -DGGML_NATIVE=OFF \
    -DLLAMA_CURL=ON \
    -DLLAMA_BUILD_UI=OFF \
    -DLLAMA_USE_PREBUILT_UI=OFF \
    -G Ninja
  cmake --build "$LLAMA_BUILD.new" --target "${LLAMA_TOOLS[@]}" -j"$(nproc)"
  for tool in "${LLAMA_TOOLS[@]}"; do
    install -m 0755 "$LLAMA_BUILD.new/bin/$tool" "/usr/local/bin/$tool.new"
    mv -f "/usr/local/bin/$tool.new" "/usr/local/bin/$tool"
  done
  rm -rf "$LLAMA_BUILD"
  mv "$LLAMA_BUILD.new" "$LLAMA_BUILD"
  printf '%s\n' "$LLAMA_REF" >"$LLAMA_REF_STATE.new"
  mv -f "$LLAMA_REF_STATE.new" "$LLAMA_REF_STATE"
  if [[ "$MODE" == "--update-llama" ]]; then
    install -d -m 0755 "$(dirname "$CONFIG_FILE")"
    printf 'MYDGX_LLAMA_CPP_REF=%s\n' "$LLAMA_REF" >"$CONFIG_FILE.new"
    chmod 0644 "$CONFIG_FILE.new"
    mv -f "$CONFIG_FILE.new" "$CONFIG_FILE"
  fi
  printf '%s\n' "$fingerprint" >"$BUILD_STATE.new"
  mv -f "$BUILD_STATE.new" "$BUILD_STATE"
  llama_ok=1
  llama_repair_required=0
  llama_rebuilt=1
fi

status="ok"
if [[ "$apt_ok" == "0" || "$dpkg_ok" == "0" || "$dkms_ok" == "0" || "$container_runtime_ok" == "0" ||
      "$nvidia_ok" == "0" || "$llama_ok" == "0" || "$llama_repair_required" == "1" ||
      "$reboot_required" == "1" ]]; then
  status="warning"
fi

checked_at="$(date -u +'%Y-%m-%dT%H:%M:%SZ')"
report="$(
  printf '%s\n' \
    "status=$status" \
    "checked_at=$checked_at" \
    "kernel_current=$current_kernel" \
    "kernel_latest=$latest_kernel" \
    "reboot_required=$reboot_required" \
    "apt_ok=$apt_ok" \
    "dpkg_ok=$dpkg_ok" \
    "dkms_ok=$dkms_ok" \
    "container_runtime_ok=$container_runtime_ok" \
    "nvidia_ok=$nvidia_ok" \
    "driver_version=$driver_version" \
    "cuda_version=$nvcc_version" \
    "llama_ok=$llama_ok" \
    "llama_repair_required=$llama_repair_required" \
    "llama_rebuilt=$llama_rebuilt"
)"
printf '%s\n' "$report"
if [[ "$EUID" -eq 0 ]]; then
  install -d -m 0755 "$STATE_DIR"
  printf '%s\n' "$report" >"$REPORT_FILE.new"
  chmod 0644 "$REPORT_FILE.new"
  mv -f "$REPORT_FILE.new" "$REPORT_FILE"
fi
