#!/usr/bin/env bash
# Install only the pinned release binary. The component installer manages systemd.
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/config/components.env"
target="${1:?usage: install-rustxng.sh /absolute/install/path}"
[[ "$target" == /* ]]
version="$MYDGX_PIN_RUSTXNG_VERSION"
case "$(uname -s)/$(uname -m)" in
  Linux/aarch64|Linux/arm64)
    triple=aarch64-unknown-linux-gnu; digest="$MYDGX_PIN_RUSTXNG_LINUX_ARM64_SHA256" ;;
  Linux/x86_64)
    triple=x86_64-unknown-linux-gnu; digest="$MYDGX_PIN_RUSTXNG_LINUX_X64_SHA256" ;;
  Darwin/arm64)
    triple=aarch64-apple-darwin; digest="$MYDGX_PIN_RUSTXNG_MAC_ARM64_SHA256" ;;
  *) printf 'Unsupported RustXNG platform\n' >&2; exit 1 ;;
esac
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$digest" =~ ^[a-f0-9]{64}$ ]]

release="releases/$version-${digest:0:12}"
mkdir -p "$target/$release"
asset="rustxng-v$version-$triple"
binary="$target/$release/rustxng"
checksum() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}
if [[ ! -x "$binary" || "$(checksum "$binary")" != "$digest" ]]; then
  staged="$(mktemp -d "$target/.download.XXXXXXXX")"
  trap 'rm -f -- "$staged/rustxng"; rmdir -- "$staged"' EXIT
  curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --connect-timeout 10 --max-time 120 --max-filesize 67108864 \
    --output "$staged/rustxng" \
    "https://github.com/RustXNG/RustXNG/releases/download/v$version/$asset"
  [[ "$(checksum "$staged/rustxng")" == "$digest" ]] || {
    printf 'RustXNG SHA-256 mismatch\n' >&2; exit 1;
  }
  chmod 0700 "$staged/rustxng"
  [[ "$("$staged/rustxng" --version)" == "RustXNG $version" ]]
  mv -f "$staged/rustxng" "$binary"
fi

printf '%s\n' "$version" >"$target/$release/VERSION"
python3 - "$target" "$release" <<'PY'
import os
import sys
import tempfile
from pathlib import Path

root = Path(sys.argv[1])
with tempfile.TemporaryDirectory(dir=root) as directory:
    link = Path(directory) / "current"
    link.symlink_to(sys.argv[2], target_is_directory=True)
    os.replace(link, root / "current")
PY
printf 'RustXNG %s (SHA-256 verified)\n' "$version"
