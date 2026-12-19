#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

ROOT="${1:?$(pick "Uso: install-diarize.sh APP_ROOT" "Usage: install-diarize.sh APP_ROOT")}"
IMAGE="mydgx-diarize:4.2.0"
UNIT="/etc/systemd/system/mydgx-diarize.service"
MODEL_REPO="pyannote/speaker-diarization-community-1"
MODEL_REVISION="3533c8cf8e369892e6b79ff1bf80f7b0286a54ee"

[[ -f "$ROOT/services/diarize/Dockerfile" && -x "$ROOT/.venv/bin/python" ]] ||
  { say "No se encontró el servicio de separación de hablantes de MyDGX." "The MyDGX speaker diarization service was not found." >&2; exit 1; }
command -v docker >/dev/null 2>&1 ||
  { say "La separación de hablantes necesita Docker." "Speaker diarization requires Docker." >&2; exit 1; }
command -v systemctl >/dev/null 2>&1 ||
  { say "La separación de hablantes necesita systemd." "Speaker diarization requires systemd." >&2; exit 1; }
sudo -n docker info >/dev/null 2>&1 ||
  { say "El daemon Docker no está disponible." "The Docker daemon is not available." >&2; exit 1; }

# The token stays on the host: MyDGX reads it from .env and the container only sees the read-only cache.
HF_HUB_DIR="$(
  cd "$ROOT" && MODEL_REPO="$MODEL_REPO" MODEL_REVISION="$MODEL_REVISION" ./.venv/bin/python - <<'PY'
import os, sys
from huggingface_hub import snapshot_download
from backend.main import huggingface_cache_dir, huggingface_failure_reason, huggingface_token

cache = huggingface_cache_dir().resolve()
cache.mkdir(parents=True, exist_ok=True)
repo = os.environ["MODEL_REPO"]
try:
    snapshot_download(
        repo, revision=os.environ["MODEL_REVISION"], cache_dir=cache, token=huggingface_token(),
        allow_patterns=["config.yaml", "*/pytorch_model.bin", "plda/*.npz"],
    )
except Exception as exc:
    print(huggingface_failure_reason(exc, repo) or f"{type(exc).__name__}", file=sys.stderr)
print(cache)
PY
)"
[[ "$HF_HUB_DIR" =~ ^/[A-Za-z0-9._/-]+$ && -d "$HF_HUB_DIR" ]] ||
  { say "La caché de Hugging Face no es válida: $HF_HUB_DIR" "The Hugging Face cache is not valid: $HF_HUB_DIR" >&2; exit 1; }

force_install="${MYDGX_FORCE_INSTALL:-0}"
[[ "$force_install" =~ ^[01]$ ]] ||
  { say "MYDGX_FORCE_INSTALL debe valer 0 o 1." "MYDGX_FORCE_INSTALL must be 0 or 1." >&2; exit 1; }
fingerprint="$(
  find "$ROOT/services/diarize" -maxdepth 1 -type f ! -name '*.pyc' -print0 |
    LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1
)"
installed_fingerprint="$(
  sudo -n docker image inspect --format '{{ index .Config.Labels "org.mydgx.fingerprint" }}' "$IMAGE" 2>/dev/null || true
)"
if [[ "$force_install" == "1" || "$fingerprint" != "$installed_fingerprint" ]]; then
  say "Construyendo el servicio de separación de hablantes (pyannote)..." "Building the speaker diarization service (pyannote)..."
  sudo -n docker build \
    --label "org.mydgx.component=diarize" \
    --label "org.mydgx.fingerprint=$fingerprint" \
    -t "$IMAGE" \
    "$ROOT/services/diarize"
else
  say "Imagen de separación de hablantes sin cambios; se omite docker build." "Diarization image unchanged; skipping docker build."
fi

docker_path="$(command -v docker)"
unit_tmp="$(mktemp)"
trap 'rm -f "$unit_tmp"' EXIT
cat >"$unit_tmp" <<EOF
[Unit]
Description=MyDGX speaker diarization service
After=docker.service network-online.target
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
Restart=on-failure
RestartSec=5
TimeoutStartSec=180
ExecStartPre=-$docker_path rm -f mydgx-diarize
ExecStart=$docker_path run --rm --name mydgx-diarize --gpus all --ipc=host --read-only --cap-drop=ALL --security-opt=no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,size=2g -p 127.0.0.1:9020:9020 -v $HF_HUB_DIR:/hf/hub:ro -e HOME=/tmp -e DIARIZE_HF_HUB=/hf/hub -e DIARIZE_MAX_UPLOAD_MB=256 $IMAGE
ExecStop=$docker_path stop -t 30 mydgx-diarize

[Install]
WantedBy=multi-user.target
EOF

sudo -n install -o root -g root -m 0644 "$unit_tmp" "$UNIT"
sudo -n systemctl daemon-reload
sudo -n systemctl enable mydgx-diarize.service
sudo -n systemctl restart mydgx-diarize.service

ready=0
for _ in {1..180}; do
  if payload="$(curl -fsS http://127.0.0.1:9020/health 2>/dev/null)" &&
     printf '%s' "$payload" | jq -e '.status == "ok" and .cuda == true' >/dev/null; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != "1" ]]; then
  sudo -n journalctl -u mydgx-diarize.service -n 30 --no-pager >&2 || true
  say "La separación de hablantes no confirmó acceso CUDA en el puerto local 9020." \
    "Speaker diarization did not confirm CUDA access on local port 9020." >&2
  exit 1
fi
if printf '%s' "$payload" | jq -e '.installed == true' >/dev/null; then
  say "Separación de hablantes disponible en http://127.0.0.1:9020 con CUDA." \
    "Speaker diarization available at http://127.0.0.1:9020 with CUDA."
else
  say "El servicio está en marcha, pero falta el modelo $MODEL_REPO: acepta sus condiciones en Hugging Face y vuelve a ejecutar este script." \
    "The service is running but $MODEL_REPO is missing: accept its conditions on Hugging Face and run this script again." >&2
fi
