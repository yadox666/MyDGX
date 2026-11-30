#!/usr/bin/env bash
# Installs MyDGX Tray for the current user (GNOME Shell 46-48; Debian 13 ships 48).
#   ./install.sh               install or update and enable it
#   ./install.sh --uninstall   disable and remove it (keeps ~/.MyDGX)
set -euo pipefail

UUID="mydgx-tray@yadox666.github.io"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE="$HERE/$UUID"
TARGET="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$UUID"

say() { printf '%s\n' "$*"; }

if [[ "${1:-}" == "--uninstall" ]]; then
  gnome-extensions disable "$UUID" 2>/dev/null || true
  rm -rf -- "$TARGET"
  say "MyDGX Tray desinstalado. ~/.MyDGX y la clave API del llavero se conservan."
  exit 0
fi

[[ -d "$SOURCE" ]] || { say "No se encuentra $SOURCE" >&2; exit 1; }

if command -v gnome-shell >/dev/null 2>&1; then
  version="$(gnome-shell --version | grep -oE '[0-9]+' | head -1)"
  if [[ "$version" -lt 46 || "$version" -gt 48 ]]; then
    say "AVISO: GNOME Shell $version no está en metadata.json (46-48); puede que no cargue." >&2
  fi
else
  say "AVISO: gnome-shell no está instalado en este equipo." >&2
fi

missing=()
command -v ssh >/dev/null 2>&1 || missing+=("openssh-client")
[[ -e /usr/lib/x86_64-linux-gnu/girepository-1.0/Secret-1.typelib ||
   -e /usr/lib/aarch64-linux-gnu/girepository-1.0/Secret-1.typelib ||
   -n "$(find /usr/lib* -name 'Secret-1.typelib' -print -quit 2>/dev/null)" ]] || missing+=("gir1.2-secret-1")
command -v gnome-extensions >/dev/null 2>&1 || missing+=("gnome-shell (gnome-extensions)")
if (( ${#missing[@]} )); then
  say "Paquetes recomendados que faltan: ${missing[*]}"
  say "  sudo apt install openssh-client gir1.2-secret-1 gnome-shell-extension-prefs"
fi

if command -v msgfmt >/dev/null 2>&1 && [[ -f "$HERE/po/en.po" ]]; then
  mkdir -p "$SOURCE/locale/en/LC_MESSAGES"
  msgfmt -o "$SOURCE/locale/en/LC_MESSAGES/mydgx-tray.mo" "$HERE/po/en.po"
fi

command -v rsync >/dev/null 2>&1 || say "Para desplegar desde Preferencias instala rsync: sudo apt install rsync"
command -v avahi-browse >/dev/null 2>&1 || say "Para que el asistente encuentre el Spark en la red instala avahi-utils: sudo apt install avahi-utils"

mkdir -p "$(dirname "$TARGET")"
rm -rf -- "$TARGET"
cp -R "$SOURCE" "$TARGET"
# Device photos and the committed MyDGX code, so a Spark can be installed without another checkout.
"$HERE/scripts/stage-assets.sh" "$TARGET" --source || say "AVISO: no se pudieron copiar las fotos ni el código de MyDGX." >&2
mkdir -p "$HOME/.MyDGX"
chmod 700 "$HOME/.MyDGX"

if gnome-extensions enable "$UUID" 2>/dev/null; then
  say "MyDGX Tray instalado y activado en $TARGET"
else
  say "MyDGX Tray instalado en $TARGET"
  say "GNOME Shell solo detecta extensiones nuevas al iniciar sesión: cierra sesión, vuelve a entrar y ejecuta"
  say "  gnome-extensions enable $UUID"
fi
say "Configura el equipo con: gnome-extensions prefs $UUID"
