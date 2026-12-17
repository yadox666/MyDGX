#!/usr/bin/env bash
# Publishes local MyDGX apps on the internet over HTTPS through one Caddy instance.
# Certificates come from Let's Encrypt with the DuckDNS DNS challenge (also for your
# own domain, by delegating _acme-challenge to DuckDNS) or from files you provide,
# so only the published port is opened: no port 80 or 443. Apps stay on 127.0.0.1.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
if [[ -f "$SCRIPT_DIR/lib/language.sh" ]]; then
  # shellcheck source=lib/language.sh
  source "$SCRIPT_DIR/lib/language.sh"
else
  pick() { if [[ "${MYDGX_LANGUAGE:-en}" == "es" ]]; then printf '%s' "$1"; else printf '%s' "${2:-$1}"; fi; }
  say() { pick "$@"; printf '\n'; }
fi

UNIT=mydgx-public-proxy.service
UNIT_FILE="/etc/systemd/system/$UNIT"
CONF_DIR=/etc/mydgx/public-proxy
SITES_DIR="$CONF_DIR/sites"
CERTS_DIR="$CONF_DIR/certs"
TOKEN_FILE="$CONF_DIR/duckdns.env"
CADDY_BIN=/usr/local/libexec/mydgx-caddy
STATE_DIR=/var/lib/mydgx-public-proxy
PROXY_USER=mydgx-caddy
DEFAULT_PORT=65443
DEFAULT_MAX_BODY=512MB

fail() {
  printf 'ERROR: %s\n' "$(pick "$@")" >&2
  exit 1
}

usage() {
  say "Uso:
  sudo $0 add NOMBRE --upstream-port N [--domain DOMINIO] [--port P] [--tls auto|duckdns|files]
                     [--cert RUTA --key RUTA] [--acme-delegate X.duckdns.org] [--max-body 512MB]
                     [--block-path /ruta ...] [--confirm-app-auth]
  sudo $0 refresh
  sudo $0 remove NOMBRE
  sudo $0 uninstall [--purge]
  $0 status
  $0 render NOMBRE DOMINIO PUERTO PUERTO_LOCAL [MAX_BODY] [TLS] [RUTAS_BLOQUEADAS]

Dominio:
  X.duckdns.org   certificado por DNS con DUCKDNS_TOKEN (por defecto, el primero de DUCKDNS_DOMAIN).
  tu.dominio.com  tu propio DNS apuntando a tu IP. El certificado se obtiene delegando la validación
                  en DuckDNS (CNAME _acme-challenge.tu.dominio.com → X.duckdns.org) o con --cert/--key.
La primera publicación de una app exige --confirm-app-auth: confirma que la app tiene su propio inicio de sesión.
--block-path responde 404 en esa ruta (p. ej. /health) para no exponer endpoints internos.
Al repetir 'add' sin opciones se conservan el dominio, los puertos, el certificado y las rutas bloqueadas.
'refresh' regenera todos los sitios publicados con su configuración actual." \
"Usage:
  sudo $0 add NAME --upstream-port N [--domain DOMAIN] [--port P] [--tls auto|duckdns|files]
                   [--cert PATH --key PATH] [--acme-delegate X.duckdns.org] [--max-body 512MB]
                   [--block-path /path ...] [--confirm-app-auth]
  sudo $0 refresh
  sudo $0 remove NAME
  sudo $0 uninstall [--purge]
  $0 status
  $0 render NAME DOMAIN PORT LOCAL_PORT [MAX_BODY] [TLS] [BLOCKED_PATHS]

Domain:
  X.duckdns.org    certificate over DNS with DUCKDNS_TOKEN (default: the first DUCKDNS_DOMAIN).
  your.domain.com  your own DNS pointing at your IP. The certificate is obtained by delegating
                   validation to DuckDNS (CNAME _acme-challenge.your.domain.com → X.duckdns.org)
                   or with --cert/--key.
Publishing an app for the first time requires --confirm-app-auth: it confirms the app has its own sign-in.
--block-path answers 404 on that path (e.g. /health) so internal endpoints stay private.
Running 'add' again without options keeps the configured domain, ports, certificate and blocked paths.
'refresh' regenerates every published site with its current settings."
}

valid_name() { [[ "$1" =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]]; }
valid_port() { [[ "$1" =~ ^[0-9]{1,5}$ ]] && ((10#$1 >= 1024 && 10#$1 <= 65535)); }
valid_domain() {
  ((${#1} <= 253)) && [[ "$1" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$ ]]
}
is_duckdns() { [[ "$1" =~ ^([a-z0-9-]+\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.duckdns\.org$ ]]; }
# The DuckDNS account name that owns a *.duckdns.org host: a.b.duckdns.org -> b.duckdns.org.
duckdns_base() { local host="${1%.duckdns.org}"; printf '%s.duckdns.org' "${host##*.}"; }
valid_tls() { [[ "$1" == "duckdns" || "$1" == "files" || "$1" =~ ^delegate:[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.duckdns\.org$ ]]; }
valid_size() { [[ "$1" =~ ^[0-9]{1,5}(KB|MB|GB)$ ]]; }
valid_path() { [[ "$1" =~ ^/[A-Za-z0-9._~/-]{0,127}$ ]]; }
# Comma-separated list of paths, possibly empty.
valid_paths() {
  [[ -z "$1" || "$1" =~ ^/[A-Za-z0-9._~/-]{0,127}(,/[A-Za-z0-9._~/-]{0,127}){0,15}$ ]]
}

# Reads KEY from a dotenv file without sourcing it; the last assignment wins.
env_value() {
  local file="$1" key="$2" line value=""
  [[ -r "$file" ]] || return 0
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" == "$key="* ]] || continue
    value="${line#*=}"
    value="${value%$'\r'}"
    value="${value#\"}"; value="${value%\"}"
    value="${value#\'}"; value="${value%\'}"
  done <"$file"
  printf '%s' "$value"
}

render_global() {
  cat <<'EOF'
# Managed by MyDGX scripts/install-public-proxy.sh. Changes are overwritten.
{
	admin off
	persist_config off
	auto_https disable_redirects
	servers {
		protocols h1 h2
		listener_wrappers {
			http_redirect
			tls
		}
		timeouts {
			read_header 10s
			idle 2m
		}
	}
}

import sites/*.caddy
EOF
}

render_site() {
  local name="$1" domain="$2" port="$3" upstream="$4" max_body="${5:-$DEFAULT_MAX_BODY}" tls="${6:-duckdns}" blocked="${7:-}"
  valid_name "$name" && valid_domain "$domain" && valid_port "$port" && valid_port "$upstream" &&
    valid_size "$max_body" && valid_tls "$tls" && valid_paths "$blocked" ||
    fail "Parámetros del sitio no válidos." "Invalid site parameters."
  [[ "$tls" != "duckdns" ]] || is_duckdns "$domain" ||
    fail "El certificado DuckDNS directo solo vale para dominios .duckdns.org." "The direct DuckDNS certificate only works for .duckdns.org domains."
  local tls_block
  case "$tls" in
    duckdns)
      tls_block=$'\ttls {\n\t\tdns duckdns {env.DUCKDNS_TOKEN}\n\t\tresolvers 1.1.1.1:53 9.9.9.9:53\n\t}'
      ;;
    delegate:*)
      tls_block=$'\ttls {\n\t\tdns duckdns {env.DUCKDNS_TOKEN} {\n\t\t\toverride_domain '"${tls#delegate:}"$'\n\t\t}\n\t\tresolvers 1.1.1.1:53 9.9.9.9:53\n\t}'
      ;;
    files)
      tls_block=$'\ttls '"$CERTS_DIR/$name.crt $CERTS_DIR/$name.key"
      ;;
  esac
  local local_only="" path
  local -a parts
  if [[ -n "$blocked" ]]; then
    IFS=',' read -r -a parts <<<"$blocked"
    for path in "${parts[@]}"; do local_only+=$'\trespond '"$path"$' 404\n'; done
  fi
  cat <<EOF
# mydgx-site name=$name domain=$domain port=$port upstream=$upstream max_body=$max_body tls=$tls blocked=$blocked
$domain:$port {
$tls_block
${local_only}	request_body {
		max_size $max_body
	}
	header {
		?Strict-Transport-Security "max-age=31536000"
		?X-Content-Type-Options "nosniff"
		?X-Frame-Options "DENY"
		?Referrer-Policy "no-referrer"
		?Content-Security-Policy "frame-ancestors 'none'"
		?Cross-Origin-Opener-Policy "same-origin"
		-Server
	}
	reverse_proxy 127.0.0.1:$upstream {
		flush_interval -1
	}
	log
}
EOF
}

render_unit() {
  cat <<EOF
[Unit]
Description=MyDGX public HTTPS proxy (Caddy)
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
User=$PROXY_USER
Group=$PROXY_USER
EnvironmentFile=-$TOKEN_FILE
Environment=HOME=$STATE_DIR XDG_DATA_HOME=$STATE_DIR XDG_CONFIG_HOME=$STATE_DIR/config
ExecStart=$CADDY_BIN run --config $CONF_DIR/Caddyfile --adapter caddyfile
StateDirectory=mydgx-public-proxy
StateDirectoryMode=0700
Restart=on-failure
RestartSec=5s
TimeoutStopSec=15s
LimitNOFILE=65536
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=
AmbientCapabilities=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
ProtectProc=invisible
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictSUIDSGID=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallFilter=~@privileged

[Install]
WantedBy=multi-user.target
EOF
}

# Prints one field of the metadata line written by render_site.
site_meta() {
  local file="$1" key="$2" field
  [[ -f "$file" ]] || return 0
  for field in $(sed -n 's/^# mydgx-site //p' "$file" | head -1); do
    [[ "$field" == "$key="* ]] && { printf '%s' "${field#*=}"; return 0; }
  done
}

cmd_status() {
  local active="inactive" file
  systemctl is-active --quiet "$UNIT" 2>/dev/null && active="active"
  say "Proxy público: $active" "Public proxy: $active"
  shopt -s nullglob
  for file in "$SITES_DIR"/*.caddy; do
    printf '  %s  https://%s:%s  →  127.0.0.1:%s  (tls: %s; 404: %s)\n' "$(basename "$file" .caddy)" \
      "$(site_meta "$file" domain)" "$(site_meta "$file" port)" "$(site_meta "$file" upstream)" "$(site_meta "$file" tls)" \
      "$(site_meta "$file" blocked)"
  done
}

require_root() {
  [[ "$EUID" -eq 0 ]] || fail "Esta acción requiere sudo." "This action requires sudo."
  [[ -d /run/systemd/system ]] || fail "Este equipo no usa systemd." "This machine is not running systemd."
}

service_user() {
  local owner
  owner="$(stat -c %U "$ROOT")"
  [[ "$owner" =~ ^[A-Za-z0-9._-]+$ && "$owner" != "root" ]] ||
    fail "No se pudo determinar el usuario de MyDGX." "Could not determine the MyDGX user."
  printf '%s' "$owner"
}

ensure_caddy() {
  local user="$1" home pins expected_version module built
  pins="$("$SCRIPT_DIR/build-caddy.sh" --print-pins)"
  expected_version="$(sed -n 's/^CADDY_VERSION=//p' <<<"$pins")"
  module="$(sed -n 's/^DUCKDNS_MODULE=//p' <<<"$pins")"
  if [[ -x "$CADDY_BIN" ]] &&
     "$CADDY_BIN" version 2>/dev/null | grep -q "^$expected_version " &&
     "$CADDY_BIN" list-modules 2>/dev/null | grep -qx "$module"; then
    return 0
  fi
  home="$(getent passwd "$user" | cut -d: -f6)"
  say "Compilando Caddy $expected_version con DuckDNS como $user (unos minutos la primera vez)..." \
    "Building Caddy $expected_version with DuckDNS as $user (a few minutes the first time)..."
  built="$(runuser -u "$user" -- env -i HOME="$home" PATH=/usr/bin:/bin LANG=C.UTF-8 "$SCRIPT_DIR/build-caddy.sh")"
  [[ "$built" == "$home/"* && -f "$built" && ! -L "$built" ]] ||
    fail "La compilación de Caddy no devolvió un binario válido." "The Caddy build did not return a valid binary."
  install -o root -g root -m 0755 "$built" "$CADDY_BIN.new"
  "$CADDY_BIN.new" list-modules | grep -qx "$module" ||
    { rm -f -- "$CADDY_BIN.new"; fail "El binario de Caddy no incluye DuckDNS." "The Caddy binary does not include DuckDNS."; }
  mv -f -- "$CADDY_BIN.new" "$CADDY_BIN"
}

ensure_proxy_user() {
  id "$PROXY_USER" >/dev/null 2>&1 && return 0
  useradd --system --user-group --no-create-home --home-dir "$STATE_DIR" \
    --shell /usr/sbin/nologin "$PROXY_USER"
}

# Copies DUCKDNS_TOKEN to a root-only file read by systemd. "required" fails without it.
write_token() {
  local need="${1:-optional}" token
  token="$(env_value "$ROOT/.env" DUCKDNS_TOKEN)"
  install -d -o root -g root -m 0755 "$CONF_DIR" "$SITES_DIR"
  if [[ ! "$token" =~ ^[A-Za-z0-9-]{20,128}$ ]]; then
    token=""
    [[ "$need" != "required" ]] ||
      fail "DUCKDNS_TOKEN falta o no es válido en $ROOT/.env." "DUCKDNS_TOKEN is missing or invalid in $ROOT/.env."
    [[ -f "$TOKEN_FILE" ]] && return 0
  fi
  (umask 077; printf 'DUCKDNS_TOKEN=%s\n' "$token" >"$TOKEN_FILE.new")
  token=""
  chown root:root "$TOKEN_FILE.new"
  mv -f -- "$TOKEN_FILE.new" "$TOKEN_FILE"
}

# Let's Encrypt follows the CNAME of _acme-challenge.<domain> to the DuckDNS TXT record.
check_delegation() {
  local domain="$1" base="$2" target=""
  if command -v dig >/dev/null 2>&1; then
    target="$(dig +short +time=5 +tries=2 CNAME "_acme-challenge.$domain" @1.1.1.1 2>/dev/null | tail -1)"
  elif command -v host >/dev/null 2>&1; then
    target="$(host -t CNAME "_acme-challenge.$domain" 1.1.1.1 2>/dev/null | awk '/alias for/ {print $NF}' | tail -1)"
  else
    say "Aviso: no hay dig ni host para comprobar el CNAME de _acme-challenge.$domain." \
      "Warning: neither dig nor host is available to check the _acme-challenge.$domain CNAME."
    return 0
  fi
  target="$(tr 'A-Z' 'a-z' <<<"${target%.}")"
  [[ "$target" == "$base" ]] && return 0
  fail "Falta la delegación DNS. En tu proveedor de DNS crea:
  $domain                  A o CNAME  → tu IP pública o $base
  _acme-challenge.$domain  CNAME      → $base
y repite cuando se haya propagado (ahora: ${target:-sin CNAME})." \
    "The DNS delegation is missing. At your DNS provider create:
  $domain                  A or CNAME → your public IP or $base
  _acme-challenge.$domain  CNAME      → $base
and run again once it has propagated (now: ${target:-no CNAME})."
}

install_cert_files() {
  local name="$1" domain="$2" cert="$3" key="$4" cert_key key_key
  [[ -f "$cert" && -r "$cert" && -f "$key" && -r "$key" ]] ||
    fail "No se pueden leer el certificado o la clave." "Cannot read the certificate or the key."
  command -v openssl >/dev/null 2>&1 || fail "Falta openssl para comprobar el certificado." "openssl is required to check the certificate."
  openssl x509 -in "$cert" -noout -checkend 0 >/dev/null 2>&1 ||
    fail "El certificado está caducado o no es válido." "The certificate is expired or invalid."
  openssl x509 -in "$cert" -noout -checkhost "$domain" 2>/dev/null | grep -q "does match" ||
    fail "El certificado no cubre $domain." "The certificate does not cover $domain."
  cert_key="$(openssl x509 -in "$cert" -noout -pubkey | openssl pkey -pubin -outform DER 2>/dev/null | sha256sum)"
  key_key="$(openssl pkey -in "$key" -passin pass: -pubout -outform DER 2>/dev/null | sha256sum)"
  [[ -n "$cert_key" && "$cert_key" == "$key_key" ]] ||
    fail "La clave no corresponde al certificado (o está cifrada con contraseña)." "The key does not match the certificate (or it is passphrase-protected)."
  openssl x509 -in "$cert" -noout -checkend $((30 * 86400)) >/dev/null 2>&1 ||
    say "Aviso: el certificado caduca en menos de 30 días. Con --cert/--key la renovación es tuya: repite 'add' con el nuevo." \
      "Warning: the certificate expires in less than 30 days. With --cert/--key renewal is up to you: run 'add' again with the new one."
  install -d -o root -g "$PROXY_USER" -m 0750 "$CERTS_DIR"
  install -o root -g "$PROXY_USER" -m 0644 "$cert" "$CERTS_DIR/$name.crt.new"
  install -o root -g "$PROXY_USER" -m 0640 "$key" "$CERTS_DIR/$name.key.new"
  mv -f -- "$CERTS_DIR/$name.crt.new" "$CERTS_DIR/$name.crt"
  mv -f -- "$CERTS_DIR/$name.key.new" "$CERTS_DIR/$name.key"
}

validate_config() {
  local scratch status=0
  scratch="$(mktemp -d)"
  chown "$PROXY_USER:$PROXY_USER" "$scratch"
  runuser -u "$PROXY_USER" -- env -i PATH=/usr/bin:/bin HOME="$scratch" \
    XDG_DATA_HOME="$scratch" XDG_CONFIG_HOME="$scratch" \
    DUCKDNS_TOKEN=validate-only-placeholder-0000 \
    "$CADDY_BIN" validate --config "$CONF_DIR/Caddyfile" --adapter caddyfile >/dev/null 2>&1 || status=$?
  rm -rf -- "$scratch"
  return "$status"
}

port_listener() {
  ss -Hltnp "sport = :$1" 2>/dev/null | head -1
}

restart_proxy() {
  systemctl daemon-reload
  systemctl enable --quiet "$UNIT"
  systemctl restart "$UNIT"
  sleep 2
  systemctl is-active --quiet "$UNIT" ||
    fail "El proxy no arrancó. Revisa: journalctl -u $UNIT -n 50" "The proxy did not start. Check: journalctl -u $UNIT -n 50"
}

cmd_add() {
  local name="${1:-}"
  [[ -n "$name" ]] || { usage; exit 2; }
  shift
  valid_name "$name" || fail "Nombre no válido: usa minúsculas, números y guiones." "Invalid name: use lowercase letters, digits and hyphens."
  local upstream="" port="" domain="" max_body="" blocked="" blocked_set=0 confirm_auth=0
  local tls_choice="" cert="" key="" delegate=""
  while (($#)); do
    case "$1" in
      --upstream-port) upstream="${2:-}"; shift 2 ;;
      --port) port="${2:-}"; shift 2 ;;
      --domain) domain="${2:-}"; shift 2 ;;
      --max-body) max_body="${2:-}"; shift 2 ;;
      --block-path)
        valid_path "${2:-}" || fail "Ruta no válida para --block-path: ${2:-vacía}" "Invalid --block-path: ${2:-empty}"
        blocked="${blocked:+$blocked,}$2"; blocked_set=1; shift 2 ;;
      --tls) tls_choice="${2:-}"; shift 2 ;;
      --cert) cert="${2:-}"; shift 2 ;;
      --key) key="${2:-}"; shift 2 ;;
      --acme-delegate) delegate="${2:-}"; shift 2 ;;
      --confirm-app-auth) confirm_auth=1; shift ;;
      *) fail "Opción desconocida: $1" "Unknown option: $1" ;;
    esac
  done
  [[ -z "$tls_choice" || "$tls_choice" == "auto" || "$tls_choice" == "duckdns" || "$tls_choice" == "files" ]] ||
    fail "--tls admite auto, duckdns o files." "--tls accepts auto, duckdns or files."
  [[ -z "$cert$key" || ( -n "$cert" && -n "$key" ) ]] ||
    fail "--cert y --key van juntos." "--cert and --key go together."
  [[ -z "$cert" ]] || tls_choice="files"
  require_root
  local user site="$SITES_DIR/$name.caddy"
  user="$(service_user)"

  # A refresh without options keeps what is installed; explicit options win.
  local previous_domain previous_tls
  previous_domain="$(site_meta "$site" domain)"
  previous_tls="$(site_meta "$site" tls)"
  [[ -n "$port" ]] || port="$(site_meta "$site" port)"
  [[ -n "$max_body" ]] || max_body="$(site_meta "$site" max_body)"
  [[ -n "$upstream" ]] || upstream="$(site_meta "$site" upstream)"
  ((blocked_set)) || blocked="$(site_meta "$site" blocked)"
  port="${port:-$DEFAULT_PORT}"
  max_body="${max_body:-$DEFAULT_MAX_BODY}"

  [[ -f "$site" || "$confirm_auth" == "1" ]] ||
    fail "Publicar $name expone la app en Internet. Si tiene su propio inicio de sesión, repite con --confirm-app-auth." \
      "Publishing $name exposes the app to the internet. If it has its own sign-in, run again with --confirm-app-auth."
  [[ -n "$upstream" ]] || fail "Indica el puerto local de la app con --upstream-port." "Pass the app's local port with --upstream-port."
  valid_port "$upstream" || fail "Puerto local no válido: $upstream." "Invalid local port: $upstream."
  valid_paths "$blocked" || fail "Rutas bloqueadas no válidas: $blocked" "Invalid blocked paths: $blocked"
  valid_port "$port" || fail "Puerto público no válido: $port (1024-65535)." "Invalid public port: $port (1024-65535)."
  [[ "$port" != "$upstream" ]] || fail "El puerto público y el local no pueden coincidir." "The public and local ports cannot be the same."
  valid_size "$max_body" || fail "Tamaño máximo no válido: $max_body (p. ej. 512MB)." "Invalid maximum size: $max_body (e.g. 512MB)."

  local duckdns_domains entry
  local -a duckdns_bases=()
  duckdns_domains="$(env_value "$ROOT/.env" DUCKDNS_DOMAIN | tr 'A-Z' 'a-z')"
  if [[ -n "$duckdns_domains" ]]; then
    IFS=',' read -r -a entries <<<"$duckdns_domains"
    for entry in "${entries[@]}"; do
      [[ -n "$entry" ]] && duckdns_bases+=("${entry%.duckdns.org}.duckdns.org")
    done
  fi
  owns_duckdns() {
    local wanted="$1" base
    for base in "${duckdns_bases[@]}"; do [[ "$base" == "$wanted" ]] && return 0; done
    return 1
  }

  if [[ -z "$domain" ]]; then
    domain="$previous_domain"
    [[ -n "$domain" ]] || domain="${duckdns_bases[0]:-}"
  fi
  [[ -n "$domain" ]] ||
    fail "Indica --domain o configura DUCKDNS_DOMAIN en $ROOT/.env." "Pass --domain or set DUCKDNS_DOMAIN in $ROOT/.env."
  domain="$(tr 'A-Z' 'a-z' <<<"${domain%.}")"
  [[ "$domain" != *.duckdns.com ]] ||
    fail "DuckDNS usa .duckdns.org, no .duckdns.com: prueba --domain ${domain%.duckdns.com}.duckdns.org" \
      "DuckDNS uses .duckdns.org, not .duckdns.com: try --domain ${domain%.duckdns.com}.duckdns.org"
  valid_domain "$domain" || fail "Dominio no válido: $domain" "Invalid domain: $domain"

  # Certificate: DuckDNS for its own names, DuckDNS delegation or files for any other domain.
  local tls
  if [[ -z "$tls_choice" || "$tls_choice" == "auto" ]] &&
     [[ "$previous_tls" == "files" && "$domain" == "$previous_domain" ]]; then
    tls_choice="files"
  fi
  if [[ "$tls_choice" == "files" ]]; then
    tls="files"
    if [[ -z "$cert" ]]; then
      [[ "$previous_tls" == "files" && "$domain" == "$previous_domain" && -f "$CERTS_DIR/$name.crt" ]] ||
        fail "Con --tls files indica --cert y --key." "With --tls files pass --cert and --key."
    fi
  elif is_duckdns "$domain"; then
    owns_duckdns "$(duckdns_base "$domain")" ||
      fail "$domain no pertenece a tus dominios DuckDNS (${duckdns_domains:-ninguno})." \
        "$domain does not belong to your DuckDNS domains (${duckdns_domains:-none})."
    tls="duckdns"
  else
    if [[ -z "$delegate" && "$previous_tls" == delegate:* && "$domain" == "$previous_domain" ]]; then
      delegate="${previous_tls#delegate:}"
    fi
    delegate="${delegate:-${duckdns_bases[0]:-}}"
    [[ -n "$delegate" ]] ||
      fail "Para $domain necesitas DuckDNS (DUCKDNS_DOMAIN y DUCKDNS_TOKEN) para delegar la validación, o --cert y --key." \
        "For $domain you need DuckDNS (DUCKDNS_DOMAIN and DUCKDNS_TOKEN) to delegate validation, or --cert and --key."
    delegate="$(tr 'A-Z' 'a-z' <<<"${delegate%.duckdns.org}").duckdns.org"
    owns_duckdns "$delegate" ||
      fail "$delegate no es uno de tus dominios DuckDNS (${duckdns_domains:-ninguno})." \
        "$delegate is not one of your DuckDNS domains (${duckdns_domains:-none})."
    check_delegation "$domain" "$delegate"
    tls="delegate:$delegate"
  fi
  getent ahosts "$domain" >/dev/null 2>&1 ||
    say "Aviso: $domain todavía no resuelve; crea el registro DNS que apunte a tu IP pública." \
      "Warning: $domain does not resolve yet; create the DNS record pointing at your public IP."

  local file other
  shopt -s nullglob
  for file in "$SITES_DIR"/*.caddy; do
    other="$(basename "$file" .caddy)"
    [[ "$other" == "$name" ]] && continue
    [[ "$(site_meta "$file" domain):$(site_meta "$file" port)" != "$domain:$port" ]] ||
      fail "https://$domain:$port ya lo usa $other." "https://$domain:$port is already used by $other."
  done
  local listener
  listener="$(port_listener "$port")"
  if [[ -n "$listener" && "$listener" != *caddy* ]]; then
    fail "El puerto $port ya está en uso en el DGX." "Port $port is already in use on the DGX."
  fi
  [[ -n "$(port_listener "$upstream")" ]] ||
    say "Aviso: nada escucha ahora en 127.0.0.1:$upstream; el proxy responderá 502 hasta que arranques la app." \
      "Warning: nothing listens on 127.0.0.1:$upstream yet; the proxy answers 502 until the app starts."

  ensure_caddy "$user"
  ensure_proxy_user
  if [[ "$tls" == "files" ]]; then
    write_token optional
    [[ -z "$cert" ]] || install_cert_files "$name" "$domain" "$cert" "$key"
  else
    write_token required
  fi
  render_global >"$CONF_DIR/Caddyfile.new"
  mv -f -- "$CONF_DIR/Caddyfile.new" "$CONF_DIR/Caddyfile"
  local backup=""
  if [[ -f "$site" ]]; then
    backup="$site.bak"
    cp -p -- "$site" "$backup"
  fi
  render_site "$name" "$domain" "$port" "$upstream" "$max_body" "$tls" "$blocked" >"$site.new"
  chmod 0644 "$site.new" "$CONF_DIR/Caddyfile"
  mv -f -- "$site.new" "$site"
  if ! validate_config; then
    if [[ -n "$backup" ]]; then mv -f -- "$backup" "$site"; else rm -f -- "$site"; fi
    fail "La configuración de Caddy no es válida; no se ha cambiado nada." "The Caddy configuration is not valid; nothing was changed."
  fi
  rm -f -- "$backup"
  render_unit >"$UNIT_FILE.new"
  chmod 0644 "$UNIT_FILE.new"
  mv -f -- "$UNIT_FILE.new" "$UNIT_FILE"
  restart_proxy
  say "Publicado: https://$domain:$port → 127.0.0.1:$upstream (certificado: $tls)" \
    "Published: https://$domain:$port → 127.0.0.1:$upstream (certificate: $tls)"
  say "En el router, redirige solo TCP $port a este equipo." "On the router, forward only TCP $port to this machine."
  [[ "$tls" == "files" ]] ||
    say "Let's Encrypt emite y renueva el certificado solo; el primero tarda uno o dos minutos: journalctl -u $UNIT -f" \
      "Let's Encrypt issues and renews the certificate on its own; the first one takes a minute or two: journalctl -u $UNIT -f"
}

cmd_refresh() {
  require_root
  shopt -s nullglob
  local file name failed=0 sites=("$SITES_DIR"/*.caddy)
  ((${#sites[@]})) || { say "No hay apps publicadas." "No apps are published."; return 0; }
  for file in "${sites[@]}"; do
    name="$(basename "$file" .caddy)"
    (cmd_add "$name") || failed=1
  done
  ((failed == 0)) || fail "No se pudieron actualizar todos los sitios." "Not every site could be updated."
}

cmd_remove() {
  local name="${1:-}"
  valid_name "$name" || { usage; exit 2; }
  require_root
  local site="$SITES_DIR/$name.caddy"
  [[ -f "$site" ]] || { say "$name no estaba publicado." "$name was not published."; return 0; }
  rm -f -- "$site"
  shopt -s nullglob
  local remaining=("$SITES_DIR"/*.caddy)
  if ((${#remaining[@]} == 0)); then
    systemctl disable --now --quiet "$UNIT" 2>/dev/null || true
    say "$name retirado; no quedan apps publicadas y el proxy está detenido." "$name removed; no apps remain published and the proxy is stopped."
    return 0
  fi
  validate_config || fail "La configuración restante de Caddy no es válida." "The remaining Caddy configuration is not valid."
  restart_proxy
  say "$name retirado." "$name removed."
}

cmd_uninstall() {
  local purge=0
  [[ "${1:-}" == "--purge" ]] && purge=1
  require_root
  systemctl disable --now --quiet "$UNIT" 2>/dev/null || true
  rm -f -- "$UNIT_FILE" "$CADDY_BIN"
  rm -rf -- "$CONF_DIR"
  systemctl daemon-reload
  if ((purge)); then
    rm -rf -- "$STATE_DIR"
    id "$PROXY_USER" >/dev/null 2>&1 && userdel "$PROXY_USER" 2>/dev/null || true
    say "Proxy público eliminado, con sus certificados." "Public proxy removed, including its certificates."
  else
    say "Proxy público eliminado. Los certificados se conservan en $STATE_DIR (--purge los borra)." \
      "Public proxy removed. Certificates are kept in $STATE_DIR (--purge deletes them)."
  fi
}

case "${1:-}" in
  add) shift; cmd_add "$@" ;;
  refresh) cmd_refresh ;;
  remove) shift; cmd_remove "$@" ;;
  uninstall) shift; cmd_uninstall "$@" ;;
  status) cmd_status ;;
  render) shift; (($# >= 4)) || { usage; exit 2; }; render_site "$@" ;;
  render-main) render_global ;;
  render-unit) render_unit ;;
  -h|--help|help) usage ;;
  *) usage; exit 2 ;;
esac
