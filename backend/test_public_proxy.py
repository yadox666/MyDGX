import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-public-proxy.sh"
BUILDER = ROOT / "scripts" / "build-caddy.sh"


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(INSTALLER), *args], capture_output=True, text=True, timeout=30)


class PublicProxyInstallerTests(unittest.TestCase):
    def test_site_uses_dns_challenge_and_only_the_public_port(self):
        result = run("render", "web", "demo.duckdns.org", "65443", "8000", "70MB", "duckdns", "/health,/metrics")
        self.assertEqual(result.returncode, 0, result.stderr)
        site = result.stdout
        self.assertIn("demo.duckdns.org:65443 {", site)
        self.assertIn("dns duckdns {env.DUCKDNS_TOKEN}", site)
        self.assertIn("reverse_proxy 127.0.0.1:8000 {", site)
        self.assertIn('?Strict-Transport-Security "max-age=31536000"', site)
        self.assertIn("?Content-Security-Policy \"frame-ancestors 'none'\"", site)
        self.assertIn("-Server", site)
        self.assertNotRegex(site, r"[A-Za-z0-9]{8}-[A-Za-z0-9]{4}-[A-Za-z0-9]{4}")
        self.assertIn("respond /health 404", site)
        self.assertIn("respond /metrics 404", site)
        self.assertIn("max_size 70MB", site)
        self.assertIn("blocked=/health,/metrics", site.splitlines()[0])
        other = run("render", "web", "demo.duckdns.org", "65444", "8123").stdout
        self.assertNotIn("respond ", other)

    def test_own_domain_delegates_the_dns_challenge_to_duckdns(self):
        result = run("render", "web", "midominio.es", "65444", "8123", "256MB", "delegate:demo.duckdns.org")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("midominio.es:65444 {", result.stdout)
        self.assertIn("override_domain demo.duckdns.org", result.stdout)
        self.assertIn("tls=delegate:demo.duckdns.org", result.stdout.splitlines()[0])

    def test_own_certificate_files_are_read_from_the_root_owned_directory(self):
        result = run("render", "app", "app.midominio.es", "65445", "8124", "512MB", "files")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tls /etc/mydgx/public-proxy/certs/app.crt /etc/mydgx/public-proxy/certs/app.key", result.stdout)
        self.assertNotIn("dns duckdns", result.stdout)

    def test_certificate_mode_must_fit_the_domain(self):
        for args in (
            ("x", "midominio.es", "65443", "8000", "512MB", "duckdns"),
            ("x", "midominio.es", "65443", "8000", "512MB", "delegate:evil.com"),
            ("x", "midominio.es", "65443", "8000", "512MB", "http"),
        ):
            with self.subTest(args=args):
                self.assertNotEqual(run("render", *args).returncode, 0)

    def test_duckdns_com_typo_gets_a_hint(self):
        script = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("DuckDNS usa .duckdns.org, no .duckdns.com", script)

    def test_main_config_disables_admin_api_redirects_and_http3(self):
        main = run("render-main").stdout
        for line in ("admin off", "auto_https disable_redirects", "protocols h1 h2", "import sites/*.caddy"):
            self.assertIn(line, main)
        self.assertRegex(main, r"listener_wrappers \{\s*http_redirect\s*tls\s*\}")

    def test_invalid_site_parameters_are_rejected(self):
        for args in (
            ("Bad Name", "demo.duckdns.org", "65443", "8000"),
            ("web", "not_a_domain", "65443", "8000"),
            ("web", "demo.duckdns.org", "80", "8000"),
            ("web", "demo.duckdns.org", "65443", "8000", "unlimited"),
            ("web", "demo.duckdns.org\nevil", "65443", "8000"),
            ("web", "demo.duckdns.org", "65443", "8000", "512MB", "duckdns", "health"),
            ("web", "demo.duckdns.org", "65443", "8000", "512MB", "duckdns", "/a b"),
            ("web", "demo.duckdns.org", "65443", "8000", "512MB", "duckdns", "/a,,/b"),
            ("web", "demo.duckdns.org", "65443", "8000", "512MB", "duckdns", "/a\n\trespond * 200"),
        ):
            with self.subTest(args=args):
                self.assertNotEqual(run("render", *args).returncode, 0)

    def test_unit_runs_unprivileged_and_sandboxed(self):
        unit = run("render-unit").stdout
        for line in (
            "User=mydgx-caddy",
            "NoNewPrivileges=yes",
            "CapabilityBoundingSet=",
            "ProtectSystem=strict",
            "ProtectHome=yes",
            "EnvironmentFile=-/etc/mydgx/public-proxy/duckdns.env",
        ):
            self.assertIn(line, unit)

    def test_add_and_remove_require_root(self):
        script = INSTALLER.read_text(encoding="utf-8")
        for command in ("cmd_add", "cmd_refresh", "cmd_remove", "cmd_uninstall"):
            body = script.split(f"{command}() {{", 1)[1].split("\n}\n", 1)[0]
            self.assertIn("require_root", body, command)

    def test_first_publication_requires_confirming_the_app_sign_in(self):
        script = INSTALLER.read_text(encoding="utf-8")
        body = script.split("cmd_add() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('[[ -f "$site" || "$confirm_auth" == "1" ]]', body)
        self.assertIn('((blocked_set)) || blocked="$(site_meta "$site" blocked)"', body)

    def test_build_pins_go_checksums_and_module_versions(self):
        builder = BUILDER.read_text(encoding="utf-8")
        self.assertRegex(builder, r'GO_SHA256_ARM64="[0-9a-f]{64}"')
        self.assertRegex(builder, r'GO_SHA256_AMD64="[0-9a-f]{64}"')
        self.assertRegex(builder, r'CADDY_VERSION="v\d+\.\d+\.\d+"')
        self.assertRegex(builder, r'DUCKDNS_PLUGIN_VERSION="v\d+\.\d+\.\d+"')
        self.assertIn("GOSUMDB=sum.golang.org", builder)
        self.assertIn("sha256sum --check", builder)
        self.assertTrue(re.search(r'EUID" -ne 0', builder), "the build must refuse to run as root")

    def test_deploy_wires_the_public_app_switch(self):
        deploy = (ROOT / "deploy.sh").read_text(encoding="utf-8")
        self.assertIn('PUBLIC_APP="add:$2"', deploy)
        self.assertIn('public_app="${33:-keep}"', deploy)
        self.assertIn('public_domain="${34:-__MYDGX_EMPTY__}"', deploy)
        self.assertIn('public_app_auth="${35:-0}"', deploy)
        self.assertIn('public_proxy_args+=(--domain "$public_domain")', deploy)
        self.assertIn("public_proxy_args=(refresh)", deploy)
        self.assertIn("./scripts/install-public-proxy.sh", deploy)
        self.assertIn("Publicar o retirar una app requiere --repair --interactive.", deploy)


if __name__ == "__main__":
    unittest.main()
