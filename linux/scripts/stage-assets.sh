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
if [[ ! -f "$REPO/start.sh" || ! -d "$REPO/backend" ]]; then
  echo "No hay código de MyDGX en $REPO: la extensión no lo incluirá." >&2
  exit 0
fi
mkdir -p "$EXT/source"
archive="$EXT/source/MyDGX-Dashboard.tar.gz"
version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version-name"])' "$EXT/metadata.json")"
# Copied folders and zip downloads have no usable git: pack the tree, skipping what .gitignore skips.
if ! command -v git >/dev/null 2>&1 || ! git -C "$REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  count="$(python3 "$HERE/scripts/pack-tree.py" "$REPO" "$archive")"
  # The extension unpacks the code again only when VERSION changes, so it carries a content hash.
  digest="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()[:10])' "$archive")"
  printf '%s (copia local %s)\n' "$version" "$digest" > "$EXT/source/VERSION"
  echo "Sin repositorio git: código de MyDGX empaquetado desde $REPO ($count ficheros)."
  exit 0
fi
if [[ "${MYDGX_BUNDLE_WORKTREE:-0}" == "1" ]]; then
  (cd "$REPO" && git ls-files -z --cached --others --exclude-standard |
    while IFS= read -r -d '' file; do [[ -f "$file" ]] && printf '%s\0' "$file"; done |
    tar --null -czf "$archive" -T -)
  suffix="-worktree"
else
  git -C "$REPO" archive --format=tar.gz -o "$archive" HEAD
  suffix=""
fi
printf '%s (%s%s)\n' "$version" "$(git -C "$REPO" rev-parse --short HEAD)" "$suffix" > "$EXT/source/VERSION"
