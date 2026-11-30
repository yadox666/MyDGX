#!/usr/bin/env bash
# Copies the device photos and, with --source, the committed MyDGX code (git archive HEAD) into
# the extension folder, as build-app.sh does for MyDGXTray. Ignored files such as .env never
# enter the archive. MYDGX_BUNDLE_WORKTREE=1 packs uncommitted changes too (local testing only).
#   scripts/stage-assets.sh EXTENSION_DIR [--source]
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
EXT="${1:?extension folder}"
BRAND="$REPO/frontend/public/brand"

rm -rf -- "$EXT/images"
mkdir -p "$EXT/images"
for photo in asus-ascent-gx10 dgx-spark hp-zgx-nano lenovo-thinkstation-pgx dell-pro-max-gb10; do
  [[ -f "$BRAND/$photo.png" ]] && cp "$BRAND/$photo.png" "$EXT/images/"
done

[[ "${2:-}" == "--source" ]] || exit 0
rm -rf -- "$EXT/source"
if ! git -C "$REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "Sin repositorio git: la extensión no incluirá el código de MyDGX." >&2
  exit 0
fi
mkdir -p "$EXT/source"
archive="$EXT/source/MyDGX-Dashboard.tar.gz"
if [[ "${MYDGX_BUNDLE_WORKTREE:-0}" == "1" ]]; then
  (cd "$REPO" && git ls-files -z --cached --others --exclude-standard |
    while IFS= read -r -d '' file; do [[ -f "$file" ]] && printf '%s\0' "$file"; done |
    tar --null -czf "$archive" -T -)
  suffix="-worktree"
else
  git -C "$REPO" archive --format=tar.gz -o "$archive" HEAD
  suffix=""
fi
version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version-name"])' "$EXT/metadata.json")"
printf '%s (%s%s)\n' "$version" "$(git -C "$REPO" rev-parse --short HEAD)" "$suffix" > "$EXT/source/VERSION"
