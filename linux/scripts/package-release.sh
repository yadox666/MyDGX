#!/usr/bin/env bash
# Builds MyDGXTray-<version>-gnome.zip and its .sha256 for the same GitHub Release (tag
# tray-v<version>) as the macOS zip. The extension's updater only accepts that pair.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
UUID="mydgx-tray@yadox666.github.io"
EXT="$HERE/$UUID"
cd "$HERE"

if [[ -n "$(git -C "$REPO" status --porcelain)" && "${MYDGX_ALLOW_DIRTY:-0}" != "1" ]]; then
  echo "Hay cambios sin commit; el paquete incluiría un código distinto del que ves. Haz commit o usa MYDGX_ALLOW_DIRTY=1." >&2
  exit 1
fi

make po all >/dev/null
version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version-name"])' "$EXT/metadata.json")"
mac_plist="$REPO/macos/MyDGXTray/Resources/Info.plist"
if [[ -f "$mac_plist" ]] && grep -q "<string>$version</string>" "$mac_plist"; then :; else
  echo "AVISO: la versión de metadata.json ($version) no coincide con la de MyDGXTray para macOS." >&2
fi

stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
cp -R "$EXT" "$stage/ext"
rm -rf -- "$stage/ext/images" "$stage/ext/source"
"$HERE/scripts/stage-assets.sh" "$stage/ext" --source

mkdir -p dist
zip_path="$HERE/dist/MyDGXTray-$version-gnome.zip"
rm -f "$zip_path"
(cd "$stage/ext" && zip -qr "$zip_path" . -x '*.DS_Store')
(cd dist && { sha256sum "$(basename "$zip_path")" 2>/dev/null || shasum -a 256 "$(basename "$zip_path")"; } |
  tee "$(basename "$zip_path").sha256")
echo "Paquete creado en: $zip_path"
echo "Súbelo, junto con su .sha256, a la release tray-v$version."
