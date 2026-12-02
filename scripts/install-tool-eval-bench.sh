#!/usr/bin/env bash
set -Eeuo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

REF="${1:-38a95a05f030c0c9a113fa6a83aefc6058ad58a3}"
INSTALL_ROOT="${2:-$HOME/.local/share/mydgx/tool-eval-bench}"
REPOSITORY="https://github.com/SeraphimSerapis/tool-eval-bench.git"

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}

[[ "$REF" =~ ^[0-9a-f]{40}$ ]] || fail "Revisión de tool-eval-bench inválida." "Invalid tool-eval-bench revision."
[[ "$INSTALL_ROOT" == "$HOME/"* && "$INSTALL_ROOT" != *$'\n'* ]] ||
  fail "tool-eval-bench solo puede instalarse dentro del directorio del usuario." \
    "tool-eval-bench can only be installed within the user home directory."
command -v git >/dev/null 2>&1 || fail "git no está instalado." "git is not installed."
python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' ||
  fail "tool-eval-bench necesita Python 3.11 o posterior." "tool-eval-bench requires Python 3.11 or newer."

current="$INSTALL_ROOT/current/bin/tool-eval-bench"
if [[ -x "$current" && "$(cat "$INSTALL_ROOT/COMMIT" 2>/dev/null)" == "$REF" ]] &&
   "$current" --version >/dev/null 2>&1; then
  say "tool-eval-bench ya está instalado en la revisión ${REF:0:12}." "tool-eval-bench is already installed at revision ${REF:0:12}."
  exit 0
fi

mkdir -p "$INSTALL_ROOT"
chmod 0700 "$INSTALL_ROOT"
venv="$INSTALL_ROOT/$REF"
trap 'rm -rf -- "$venv"' ERR
rm -rf -- "$venv"
python3 -m venv "$venv"

# Versions from the uv.lock of the pinned revision.
constraints="$venv/constraints.txt"
cat >"$constraints" <<'EOF'
anyio==4.14.2
certifi==2026.10.23
h11==0.16.0
httpcore==1.0.9
httpx==0.28.1
idna==3.18
markdown-it-py==4.2.0
mdurl==0.1.2
pygments==2.20.0
python-dotenv==1.2.2
pyyaml==6.0.3
rich==15.0.0
typing-extensions==4.16.0
EOF
"$venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$venv/bin/python" -m pip install --quiet --disable-pip-version-check \
  --constraint "$constraints" \
  "tool-eval-bench @ git+$REPOSITORY@$REF"
version="$("$venv/bin/tool-eval-bench" --version | awk '{print $NF}')"
[[ "$version" =~ ^[0-9A-Za-z.+-]+$ ]] || fail "tool-eval-bench no devolvió una versión válida." "tool-eval-bench did not report a valid version."
trap - ERR

ln -sfn "$REF" "$INSTALL_ROOT/current.new"
mv -Tf "$INSTALL_ROOT/current.new" "$INSTALL_ROOT/current"
printf '%s\n' "$REF" >"$INSTALL_ROOT/COMMIT"
printf '%s\n' "$version" >"$INSTALL_ROOT/VERSION"
chmod 0600 "$INSTALL_ROOT/COMMIT" "$INSTALL_ROOT/VERSION"
for old in "$INSTALL_ROOT"/*/; do
  old="${old%/}"
  if [[ "$(basename "$old")" =~ ^[0-9a-f]{40}$ && "$old" != "$venv" ]]; then
    rm -rf -- "$old"
  fi
done

say "tool-eval-bench $version instalado en $INSTALL_ROOT (revisión ${REF:0:12})." \
  "tool-eval-bench $version installed at $INSTALL_ROOT (revision ${REF:0:12})."
