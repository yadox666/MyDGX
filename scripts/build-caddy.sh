#!/usr/bin/env bash
# Builds Caddy with the DuckDNS DNS provider as the calling (unprivileged) user.
# Go is downloaded with a pinned SHA-256; modules are verified against sum.golang.org.
# Prints only the path of the built binary on stdout; progress goes to stderr.
set -euo pipefail

GO_VERSION="1.27.5"
GO_SHA256_ARM64="6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb"
GO_SHA256_AMD64="174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91"
CADDY_VERSION="v2.11.9"
XCADDY_VERSION="v0.4.7"
DUCKDNS_PLUGIN_VERSION="v0.5.0"
DUCKDNS_MODULE="dns.providers.duckdns"

if [[ "${1:-}" == "--print-pins" ]]; then
  printf 'CADDY_VERSION=%s\nDUCKDNS_PLUGIN_VERSION=%s\nDUCKDNS_MODULE=%s\n' \
    "$CADDY_VERSION" "$DUCKDNS_PLUGIN_VERSION" "$DUCKDNS_MODULE"
  exit 0
fi

[[ "$EUID" -ne 0 ]] || { echo "build-caddy.sh must not run as root." >&2; exit 1; }

case "$(uname -m)" in
  aarch64|arm64) arch=arm64; go_sha256="$GO_SHA256_ARM64" ;;
  x86_64|amd64) arch=amd64; go_sha256="$GO_SHA256_AMD64" ;;
  *) echo "Unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac
[[ "$(uname -s)" == "Linux" ]] || { echo "build-caddy.sh builds for Linux only." >&2; exit 1; }

cache="${XDG_CACHE_HOME:-$HOME/.cache}/mydgx/caddy"
output="$cache/caddy-$CADDY_VERSION-duckdns-$DUCKDNS_PLUGIN_VERSION-linux-$arch"

binary_ok() {
  [[ -x "$1" && ! -L "$1" ]] &&
    "$1" version 2>/dev/null | grep -q "^$CADDY_VERSION " &&
    "$1" list-modules 2>/dev/null | grep -qx "$DUCKDNS_MODULE"
}

if binary_ok "$output"; then
  printf '%s\n' "$output"
  exit 0
fi

umask 022
mkdir -p "$cache"
work="$cache/build"
go_root="$work/go"
cleanup() {
  if [[ -x "$go_root/bin/go" ]]; then
    GOMODCACHE="$work/gopath/mod" "$go_root/bin/go" clean -modcache >/dev/null 2>&1 || true
  fi
  rm -rf -- "$work"
}
trap cleanup EXIT
rm -rf -- "$work"
mkdir -p "$work"

tarball="$work/go.tar.gz"
echo "Downloading Go $GO_VERSION ($arch)..." >&2
curl --fail --silent --show-error --location \
  --proto '=https' --tlsv1.2 --connect-timeout 20 --max-time 600 \
  --output "$tarball" "https://go.dev/dl/go$GO_VERSION.linux-$arch.tar.gz"
printf '%s  %s\n' "$go_sha256" "$tarball" | sha256sum --check --status ||
  { echo "Go download checksum mismatch." >&2; exit 1; }
tar -xzf "$tarball" -C "$work"
rm -f -- "$tarball"

echo "Building Caddy $CADDY_VERSION with caddy-dns/duckdns $DUCKDNS_PLUGIN_VERSION..." >&2
(
  cd "$work"
  env -u GOROOT -u GOFLAGS -u GONOSUMDB -u GONOSUMCHECK -u GOPRIVATE -u GOINSECURE \
    PATH="$go_root/bin:/usr/bin:/bin" \
    GOPATH="$work/gopath" GOMODCACHE="$work/gopath/mod" GOCACHE="$work/gocache" \
    GOTOOLCHAIN=local GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org \
    GOFLAGS=-trimpath CGO_ENABLED=0 \
    go run "github.com/caddyserver/xcaddy/cmd/xcaddy@$XCADDY_VERSION" build "$CADDY_VERSION" \
      --with "github.com/caddy-dns/duckdns@$DUCKDNS_PLUGIN_VERSION" \
      --output "$output.new" >&2
)
binary_ok "$output.new" || { rm -f -- "$output.new"; echo "The built Caddy is missing the DuckDNS module." >&2; exit 1; }
chmod 0755 "$output.new"
mv -f -- "$output.new" "$output"
find "$cache" -maxdepth 1 -type f -name 'caddy-*' ! -path "$output" -delete
printf '%s\n' "$output"
