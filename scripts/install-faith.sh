#!/usr/bin/env bash
set -Eeuo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

REF="${1:-a286359ed20511a32f4ebfa4625f2b8ed619c22e}"
INSTALL_ROOT="${2:-$HOME/.local/share/mydgx/faith}"
REPOSITORY="https://github.com/cisco-foundation-ai/faith.git"
# Dataset revisions and mirrored repositories must match the cases of mydgx-cyber-knowledge-v1.
CTI_BENCH_REVISION="9237e1636ee3e168fbe5ebdcc1c571de0525e568"
SECEVAL_REVISION="205dab7b0888a06f4b53ca7d9c7093e1326683e1"
CYBERMETRIC_COMMIT="2f5818bd2c19350cd6cfae028b75499ebe4ffd29"
SECBENCH_COMMIT="3a148abb6383c8e6be7863dd5c65b57ee2d59436"

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}

[[ "$REF" =~ ^[0-9a-f]{40}$ ]] || fail "Revisión de FAITH inválida." "Invalid FAITH revision."
[[ "$INSTALL_ROOT" == "$HOME/"* && "$INSTALL_ROOT" != *$'\n'* ]] ||
  fail "FAITH solo puede instalarse dentro del directorio del usuario." \
    "FAITH can only be installed within the user home directory."
command -v git >/dev/null 2>&1 || fail "git no está instalado." "git is not installed."
python3 -c 'import sys; raise SystemExit(not ((3, 11) <= sys.version_info[:2] <= (3, 12)))' ||
  fail "FAITH necesita Python 3.11 o 3.12." "FAITH requires Python 3.11 or 3.12."

current="$INSTALL_ROOT/current/venv/bin/faith"
if [[ -x "$current" && "$(cat "$INSTALL_ROOT/COMMIT" 2>/dev/null)" == "$REF" ]] &&
   "$current" --help >/dev/null 2>&1; then
  say "FAITH ya está instalado en la revisión ${REF:0:12}." "FAITH is already installed at revision ${REF:0:12}."
  exit 0
fi

mkdir -p "$INSTALL_ROOT"
chmod 0700 "$INSTALL_ROOT"
target="$INSTALL_ROOT/$REF"
trap 'rm -rf -- "$target"' ERR
rm -rf -- "$target"
mkdir -p "$target/data/mirrors" "$target/shims"
python3 -m venv "$target/venv"

# Transitive versions resolved for FAITH 1.0.0; FAITH pins its direct dependencies itself.
constraints="$target/constraints.txt"
cat >"$constraints" <<'EOF'
aiohappyeyeballs==2.7.1
aiohttp==3.14.5
aiosignal==1.4.0
annotated-types==0.8.0
anyio==4.16.0
attrs==26.1.0
certifi==2026.11.20
charset-normalizer==3.5.3
cloudpickle==3.1.3
dill==0.4.1
distro==1.9.0
filelock==4.3.2
frozenlist==1.8.0
fsspec==2026.2.0
gitdb==4.0.12
h11==0.16.0
hf-xet==1.8.0
httpcore==1.0.9
httpx==0.29.0
huggingface-hub==0.36.2
idna==3.20
jiter==0.19.0
joblib==1.6.0
markupsafe==3.0.4
marshmallow==3.26.2
multidict==7.2.1
multiprocess==0.70.19
mypy-extensions==1.2.0
packaging==26.4
propcache==0.5.4
pyarrow==26.0.1
pydantic==2.14.4
pydantic-core==2.50.5
python-dateutil==4.0.0
regex==2026.11.30
requests==2.34.2
safetensors==0.8.0
scipy==1.18.1
smmap==5.0.3
sniffio==1.3.1
threadpoolctl==3.8.0
tokenizers==0.22.2
typing-extensions==4.16.0
typing-inspect==0.9.0
typing-inspection==0.4.5
tzdata==2026.6
urllib3==2.8.0
xxhash==4.1.0
yarl==1.25.1
EOF
"$target/venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$target/venv/bin/python" -m pip install --quiet --disable-pip-version-check \
  --constraint "$constraints" \
  "cisco-foundation-ai-test-harness[openai,metrics] @ git+$REPOSITORY@$REF"
version="$("$target/venv/bin/python" -c 'import importlib.metadata as m; print(m.version("cisco-foundation-ai-test-harness"))')"
[[ "$version" =~ ^[0-9A-Za-z.+-]+$ ]] || fail "FAITH no devolvió una versión válida." "FAITH did not report a valid version."

say "Descargando los datasets en sus revisiones fijadas" "Downloading the datasets at their pinned revisions"
HF_HOME="$target/data/hf" HF_HUB_DISABLE_TELEMETRY=1 \
  CTI_BENCH_REVISION="$CTI_BENCH_REVISION" SECEVAL_REVISION="$SECEVAL_REVISION" \
  "$target/venv/bin/python" - <<'PY'
import os

import datasets

for subset in ("cti-mcq", "cti-rcm", "cti-vsp", "cti-ate"):
    datasets.load_dataset("AI4Sec/cti-bench", subset, revision=os.environ["CTI_BENCH_REVISION"])
datasets.load_dataset("XuanwuAI/SecEval", revision=os.environ["SECEVAL_REVISION"])
PY
git clone --quiet --bare https://github.com/cybermetric/CyberMetric.git "$target/data/mirrors/CyberMetric.git"
git clone --quiet --bare https://github.com/secbench-git/SecBench "$target/data/mirrors/SecBench.git"
git -C "$target/data/mirrors/CyberMetric.git" cat-file -e "$CYBERMETRIC_COMMIT^{commit}"
git -C "$target/data/mirrors/SecBench.git" cat-file -e "$SECBENCH_COMMIT^{commit}"

# FAITH runs `sudo kill -9` on every nvidia-smi compute process after each query; these
# shims come first in its PATH so that cleanup finds nothing and can never escalate.
for shim in nvidia-smi sudo; do
  printf '#!/bin/sh\nexit 1\n' >"$target/shims/$shim"
  chmod 0755 "$target/shims/$shim"
done
trap - ERR

ln -sfn "$REF" "$INSTALL_ROOT/current.new"
mv -Tf "$INSTALL_ROOT/current.new" "$INSTALL_ROOT/current"
printf '%s\n' "$REF" >"$INSTALL_ROOT/COMMIT"
printf '%s\n' "$version" >"$INSTALL_ROOT/VERSION"
chmod 0600 "$INSTALL_ROOT/COMMIT" "$INSTALL_ROOT/VERSION"
for old in "$INSTALL_ROOT"/*/; do
  old="${old%/}"
  if [[ "$(basename "$old")" =~ ^[0-9a-f]{40}$ && "$old" != "$target" ]]; then
    rm -rf -- "$old"
  fi
done

say "FAITH $version instalado en $INSTALL_ROOT (revisión ${REF:0:12})." \
  "FAITH $version installed at $INSTALL_ROOT (revision ${REF:0:12})."
