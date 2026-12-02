#!/usr/bin/env bash
# Installs MyDGX Tray for the current user (GNOME Shell 46-51).
#   ./install.sh               install its packages, then install or update the extension and enable it
#   ./install.sh --check       only report whether it is installed and up to date (exit 1 if not)
#   ./install.sh --force       reinstall even if the installed copy is already up to date
#   ./install.sh --no-deps     don't install system packages
#   ./install.sh --uninstall   disable and remove it (keeps ~/.MyDGX)
set -euo pipefail

UUID="mydgx-tray@yadox666.github.io"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE="$HERE/$UUID"
TARGET="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$UUID"

say() { printf '%s\n' "$*"; }
die() { say "$*" >&2; exit 1; }

mode="install"; force=0; deps=1
for arg in "$@"; do
  case "$arg" in
    --uninstall) mode="uninstall" ;;
    --check) mode="check" ;;
    --force) force=1 ;;
    --no-deps) deps=0 ;;
    -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "Opción desconocida: $arg (usa --help)" ;;
  esac
done

if [[ "$mode" == "uninstall" ]]; then
  gnome-extensions disable "$UUID" 2>/dev/null || true
  rm -rf -- "$TARGET"
  say "MyDGX Tray desinstalado. ~/.MyDGX y la clave API del llavero se conservan."
  exit 0
fi

[[ -d "$SOURCE" ]] || die "No se encuentra $SOURCE"
(( EUID != 0 )) || die "Ejecuta ./install.sh con tu usuario, sin sudo: la extensión se instala en tu sesión y pide sudo solo para los paquetes."

if ! command -v gnome-shell >/dev/null 2>&1; then
  say "MyDGX Tray es una extensión de GNOME Shell y este equipo no tiene GNOME Shell." >&2
  say "Sin GNOME, instala MyDGX desde la terminal (README principal, «Despliegue en DGX OS o Ubuntu»):" >&2
  say "  ./start.sh deploy USUARIO@SPARK --interactive" >&2
  exit 1
fi

# ---- system packages ----------------------------------------------------------------------------

as_root() {
  if command -v sudo >/dev/null 2>&1; then sudo "$@"; else die "Hace falta sudo para instalar: $*"; fi
}

install_packages() {
  local wanted=() missing=() pkg
  if command -v apt-get >/dev/null 2>&1; then
    wanted=(gjs openssh-client gir1.2-secret-1 gnome-shell-extension-prefs gettext rsync avahi-utils
            python3 git gnome-session-bin)
    for pkg in "${wanted[@]}"; do
      dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed' || missing+=("$pkg")
    done
    (( ${#missing[@]} )) || return 0
    say "Instalando paquetes: ${missing[*]}"
    as_root apt-get update -qq
    local available=()
    for pkg in "${missing[@]}"; do
      if apt-cache show "$pkg" >/dev/null 2>&1; then available+=("$pkg"); else say "  (no existe en esta distribución: $pkg)"; fi
    done
    (( ${#available[@]} )) && as_root apt-get install -y "${available[@]}"
  elif command -v dnf >/dev/null 2>&1; then
    wanted=(gjs openssh-clients libsecret gnome-extensions-app gettext rsync avahi-tools python3 git)
    for pkg in "${wanted[@]}"; do rpm -q "$pkg" >/dev/null 2>&1 || missing+=("$pkg"); done
    (( ${#missing[@]} )) || return 0
    say "Instalando paquetes: ${missing[*]}"
    as_root dnf install -y --skip-unavailable "${missing[@]}" 2>/dev/null || as_root dnf install -y "${missing[@]}"
  else
    say "No reconozco el gestor de paquetes; instala a mano: gjs, ssh, libsecret (GIR), gettext, rsync, avahi, python3, git."
  fi
}

if [[ "$mode" == "install" && "$deps" == "1" ]]; then
  install_packages || die "No se pudieron instalar los paquetes. Revisa el error o vuelve a ejecutar con --no-deps."
fi

command -v python3 >/dev/null 2>&1 || die "Falta python3; instálalo y vuelve a ejecutar ./install.sh."
if [[ "$mode" == "install" ]]; then
  command -v gjs >/dev/null 2>&1 || die "Falta gjs: sin él el asistente no puede instalar MyDGX en el Spark."
  command -v gnome-extensions >/dev/null 2>&1 || die "Falta gnome-extensions (gnome-shell-extension-prefs o gnome-extensions-app)."
  [[ -n "$(find /usr/lib* -name 'Secret-1.typelib' -print -quit 2>/dev/null)" ]] ||
    say "AVISO: falta el GIR de libsecret; la clave API se guardará en ~/.MyDGX/credentials en lugar del llavero." >&2
  command -v rsync >/dev/null 2>&1 || say "AVISO: sin rsync no se puede desplegar desde Preferencias." >&2
  command -v avahi-browse >/dev/null 2>&1 || say "AVISO: sin avahi-browse el asistente no encuentra el Spark en la red." >&2
fi

version="$(gnome-shell --version | grep -oE '[0-9]+' | head -1)"
supported="$(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["shell-version"]))' "$SOURCE/metadata.json" 2>/dev/null || echo "46 47 48 49 50 51")"
if [[ " $supported " != *" $version "* ]]; then
  say "AVISO: GNOME Shell $version no está entre las versiones probadas ($supported); puede que no cargue." >&2
fi

# ---- build the copy to install and compare it with the installed one ---------------------------

meta_version() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version-name"])' "$1" 2>/dev/null || echo "?"; }

stage="$(mktemp -d -t mydgx-tray.XXXXXX)"
trap 'rm -rf -- "$stage"' EXIT
cp -R "$SOURCE" "$stage/ext"
if command -v msgfmt >/dev/null 2>&1 && [[ -f "$HERE/po/en.po" ]]; then
  mkdir -p "$stage/ext/locale/en/LC_MESSAGES"
  msgfmt -o "$stage/ext/locale/en/LC_MESSAGES/mydgx-tray.mo" "$HERE/po/en.po"
fi
# Device photos and the MyDGX code, so a Spark can be installed without another checkout.
"$HERE/scripts/stage-assets.sh" "$stage/ext" --source || say "AVISO: no se pudieron copiar las fotos ni el código de MyDGX." >&2
find "$stage/ext" -name '.DS_Store' -delete

new_version="$(meta_version "$stage/ext/metadata.json")"
new_source="$(cat "$stage/ext/source/VERSION" 2>/dev/null || echo "sin código de MyDGX")"
status="nuevo"
if [[ -d "$TARGET" ]]; then
  old_version="$(meta_version "$TARGET/metadata.json")"
  old_source="$(cat "$TARGET/source/VERSION" 2>/dev/null || echo "sin código de MyDGX")"
  say "Instalada: MyDGX Tray $old_version, código $old_source"
  say "Este repo: MyDGX Tray $new_version, código $new_source"
  if diff -rq "$stage/ext" "$TARGET" >/dev/null 2>&1; then
    status="al-dia"
  elif [[ "$old_version" == "$new_version" ]]; then
    status="cambios"
  else
    status="version"
  fi
else
  say "MyDGX Tray no está instalado en $TARGET (este repo: $new_version, código $new_source)."
fi
[[ -d "/usr/share/gnome-shell/extensions/$UUID" ]] &&
  say "AVISO: hay otra copia del sistema en /usr/share/gnome-shell/extensions/$UUID; la de tu usuario tiene prioridad." >&2

case "$status" in
  al-dia) say "Estado: al día." ;;
  cambios) say "Estado: misma versión, pero con ficheros distintos; hace falta actualizar." ;;
  version) say "Estado: hay que actualizar de $old_version a $new_version." ;;
  nuevo) say "Estado: hay que instalarla." ;;
esac

if [[ "$mode" == "check" ]]; then
  [[ "$status" == "al-dia" ]]; exit $?
fi

# ---- install --------------------------------------------------------------------------------------

mkdir -p "$HOME/.MyDGX"
chmod 700 "$HOME/.MyDGX"

if [[ "$status" == "al-dia" && "$force" == "0" ]]; then
  say "No hay nada que copiar (usa --force para reinstalar)."
else
  mkdir -p "$(dirname "$TARGET")"
  rm -rf -- "$TARGET"
  cp -R "$stage/ext" "$TARGET"
  say "Copiada a $TARGET"
fi

if gnome-extensions enable "$UUID" 2>/dev/null; then
  say "MyDGX Tray activado."
  if [[ "$status" == "cambios" || "$status" == "version" ]]; then
    # A running GNOME Shell keeps the code it loaded at login.
    if [[ "${XDG_SESSION_TYPE:-}" == "x11" ]]; then
      say "Para cargar la versión nueva: Alt+F2, escribe r y pulsa Intro (o cierra sesión y vuelve a entrar)."
    else
      say "Para cargar la versión nueva, cierra sesión y vuelve a entrar."
    fi
  fi
  if [[ "$status" == "nuevo" ]]; then
    say "Configura el Spark con: gnome-extensions prefs $UUID"
  fi
else
  # The running shell doesn't see a new extension until the next login (Wayland); listing it in
  # enabled-extensions makes it start then without another command.
  enabled="$(gsettings get org.gnome.shell enabled-extensions 2>/dev/null || true)"
  if [[ -n "$enabled" && "$enabled" != *"'$UUID'"* ]]; then
    updated="$(python3 -c 'import ast,sys; v=sys.argv[1].removeprefix("@as ").strip(); l=ast.literal_eval(v) if v else []; l.append(sys.argv[2]); print(str(l))' "$enabled" "$UUID" 2>/dev/null)" &&
      gsettings set org.gnome.shell enabled-extensions "$updated" 2>/dev/null || true
  fi
  say ""
  say "PASO OBLIGATORIO: GNOME Shell solo carga extensiones nuevas al iniciar sesión."
  say "  1. Cierra sesión y vuelve a entrar."
  say "  2. Aparecerá MyDGX en la barra superior; si no, ejecuta: gnome-extensions enable $UUID"
  say "  3. Abre MyDGX › Asistente de instalación Spark… (o: gnome-extensions prefs $UUID)."
fi
