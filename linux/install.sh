#!/usr/bin/env bash
# Installs MyDGX Tray for the current user (GNOME Shell 46-51).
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

if ! command -v gnome-shell >/dev/null 2>&1; then
  say "MyDGX Tray es una extensión de GNOME Shell y este equipo no tiene GNOME Shell." >&2
  say "Sin GNOME, instala MyDGX desde la terminal (README principal, «Despliegue en DGX OS o Ubuntu»):" >&2
  say "  ./start.sh deploy USUARIO@SPARK --interactive" >&2
  exit 1
fi
version="$(gnome-shell --version | grep -oE '[0-9]+' | head -1)"
supported="$(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["shell-version"]))' "$SOURCE/metadata.json" 2>/dev/null || echo "46 47 48 49 50 51")"
if [[ " $supported " != *" $version "* ]]; then
  say "AVISO: GNOME Shell $version no está entre las versiones probadas ($supported); puede que no cargue." >&2
fi

missing=()
command -v gjs >/dev/null 2>&1 || missing+=("gjs")
command -v ssh >/dev/null 2>&1 || missing+=("openssh-client")
[[ -e /usr/lib/x86_64-linux-gnu/girepository-1.0/Secret-1.typelib ||
   -e /usr/lib/aarch64-linux-gnu/girepository-1.0/Secret-1.typelib ||
   -n "$(find /usr/lib* -name 'Secret-1.typelib' -print -quit 2>/dev/null)" ]] || missing+=("gir1.2-secret-1")
command -v gnome-extensions >/dev/null 2>&1 || missing+=("gnome-shell (gnome-extensions)")
if (( ${#missing[@]} )); then
  say "Paquetes recomendados que faltan: ${missing[*]}"
  if command -v dnf >/dev/null 2>&1; then
    say "  sudo dnf install gjs openssh-clients libsecret gnome-extensions-app rsync avahi-tools"
  else
    say "  sudo apt install gjs openssh-client gir1.2-secret-1 gnome-shell-extension-prefs rsync avahi-utils"
  fi
  if [[ " ${missing[*]} " == *" gjs "* ]]; then
    say "Sin gjs el asistente no puede instalar MyDGX en el Spark; instálalo y vuelve a ejecutar ./install.sh." >&2
    exit 1
  fi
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
  say "Configura el Spark con: gnome-extensions prefs $UUID"
else
  # The running shell doesn't see a new extension until the next login (Wayland); listing it in
  # enabled-extensions makes it start then without another command.
  enabled="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null || true)"
  if [[ -n "$enabled" && "$enabled" != *"'$UUID'"* ]]; then
    updated="$(python3 -c 'import ast,sys; v=sys.argv[1].removeprefix("@as ").strip(); l=ast.literal_eval(v) if v else []; l.append(sys.argv[2]); print(str(l))' "$enabled" "$UUID" 2>/dev/null)" &&
      gsettings set org.gnome.shell enabled-extensions "$updated" 2>/dev/null || true
  fi
  say "MyDGX Tray instalado en $TARGET"
  say ""
  say "PASO OBLIGATORIO: GNOME Shell solo carga extensiones nuevas al iniciar sesión."
  say "  1. Cierra sesión y vuelve a entrar."
  say "  2. Aparecerá MyDGX en la barra superior; si no, ejecuta: gnome-extensions enable $UUID"
  say "  3. Abre MyDGX › Asistente de instalación Spark… (o: gnome-extensions prefs $UUID)."
fi
