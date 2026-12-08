#!/usr/bin/env bash
set -Eeuo pipefail

# shellcheck source=lib/language.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh" ]]; then
  source "$(dirname "${BASH_SOURCE[0]}")/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

VERSION="${MYDGX_TENSORFOLD_VERSION:-1.4.0}"
INSTALL_ROOT="${MYDGX_TENSORFOLD_ROOT:-$HOME/.local/share/mydgx/tensorfold}"
BIN_DIR="${MYDGX_LOCAL_BIN:-$HOME/.local/bin}"
RELEASE_BASE="${MYDGX_TENSORFOLD_RELEASE_BASE:-https://github.com/ashhart/TensorFold/releases/download}"

[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9._+-]+)?$ ]] || {
  say "MYDGX_TENSORFOLD_VERSION no es válida." "MYDGX_TENSORFOLD_VERSION is not valid." >&2
  exit 2
}
[[ "$INSTALL_ROOT" == "$HOME/"* && "$BIN_DIR" == "$HOME/"* ]] || {
  say "TensorFold solo puede instalarse dentro del directorio del usuario." "TensorFold can only be installed within the user home directory." >&2
  exit 2
}

os="$(uname -s)"
machine="$(uname -m)"
case "$os:$machine" in
  Linux:aarch64|Linux:arm64) PLATFORM=linux-aarch64 ;;
  Linux:x86_64) PLATFORM=linux-x86_64 ;;
  Darwin:arm64|Darwin:aarch64) PLATFORM=macos-arm64 ;;
  *)
    say "No hay archive de TensorFold para $os/$machine." "No TensorFold archive for $os/$machine." >&2
    exit 2
    ;;
esac

default_sha256=""
case "$VERSION:$PLATFORM" in
  1.4.0:linux-aarch64) default_sha256="66e37cec32bf0968ab400b068d61e4126a6875e958faffeb46d52319f3f8fb52" ;;
  1.4.0:linux-x86_64) default_sha256="59c2b7bc06db7dbf9689008695e3dd09fb03eba637b506c8abb6ec5856a9f687" ;;
  1.4.0:macos-arm64) default_sha256="e757da54fb70cd71a478874a195bcd9c018fee0e0721cabee8b97367cd524d43" ;;
esac
ARCHIVE_SHA256="${MYDGX_TENSORFOLD_SHA256:-$default_sha256}"
[[ "$ARCHIVE_SHA256" =~ ^[0-9a-f]{64}$ ]] || {
  say "TensorFold $VERSION ($PLATFORM) necesita MYDGX_TENSORFOLD_SHA256 con el SHA-256 del archive publicado." \
    "TensorFold $VERSION ($PLATFORM) requires MYDGX_TENSORFOLD_SHA256 with the SHA-256 of the published archive." >&2
  exit 2
}

write_launcher() {
  local target name
  printf -v target '%q' "$INSTALL_ROOT/bin/tensorfold-native"
  mkdir -p "$BIN_DIR"
  for name in tensorfold-native tensorfold; do
    rm -f -- "$BIN_DIR/$name"
    printf '#!/usr/bin/env bash\nset -euo pipefail\nexec %s "$@"\n' "$target" >"$BIN_DIR/$name"
    chmod 0755 "$BIN_DIR/$name"
  done
}

if [[ -x "$INSTALL_ROOT/bin/tensorfold-native" &&
      -f "$INSTALL_ROOT/VERSION" &&
      "$(cat "$INSTALL_ROOT/VERSION")" == "$VERSION" &&
      -f "$INSTALL_ROOT/PLATFORM" &&
      "$(cat "$INSTALL_ROOT/PLATFORM")" == "$PLATFORM" ]]; then
  write_launcher
  "$BIN_DIR/tensorfold-native" --version >/dev/null
  say "TensorFold $VERSION ya está instalado en $INSTALL_ROOT." "TensorFold $VERSION is already installed at $INSTALL_ROOT."
  exit 0
fi

work="$(mktemp -d "${TMPDIR:-/tmp}/mydgx-tensorfold.XXXXXX")"
candidate="${INSTALL_ROOT}.new"
trap 'rm -rf -- "$work" "$candidate"' EXIT
rm -rf -- "$candidate"
mkdir -p "$work" "$BIN_DIR"

archive_name="tensorfold-${VERSION}-${PLATFORM}.tar.gz"
archive="$work/$archive_name"
curl --fail --location --retry 5 \
  "${RELEASE_BASE}/v${VERSION}/${archive_name}" \
  --output "$archive"
printf '%s  %s\n' "$ARCHIVE_SHA256" "$archive" | sha256sum --check --status || {
  say "El archive de TensorFold $VERSION ($PLATFORM) no coincide con el SHA-256 fijado." \
    "The TensorFold $VERSION ($PLATFORM) archive does not match the pinned SHA-256." >&2
  exit 1
}

tar -xzf "$archive" -C "$work"
release_root="$work/tensorfold-${VERSION}-${PLATFORM}"
[[ -x "$release_root/bin/tensorfold-native" ]] || {
  say "El archive de TensorFold no incluye bin/tensorfold-native." "The TensorFold archive does not include bin/tensorfold-native." >&2
  exit 1
}

mkdir -p "$candidate"
cp -a "$release_root/." "$candidate/"
printf '%s\n' "$VERSION" >"$candidate/VERSION"
printf '%s\n' "$PLATFORM" >"$candidate/PLATFORM"
"$candidate/bin/tensorfold-native" --version >/dev/null

rm -rf -- "$INSTALL_ROOT"
mv "$candidate" "$INSTALL_ROOT"
write_launcher
trap - EXIT
rm -rf -- "$work"

say "TensorFold $VERSION ($PLATFORM) instalado en $INSTALL_ROOT." "TensorFold $VERSION ($PLATFORM) installed at $INSTALL_ROOT."
say "Añade $BIN_DIR a PATH si todavía no está incluido." "Add $BIN_DIR to PATH if it is not already included."
