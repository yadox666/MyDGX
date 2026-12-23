import json
import unittest
from unittest.mock import patch

import httpx

from backend import gateway, web_reader


class WebReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_gateway_search_read_contract_and_failures(self):
        requests = []
        origin = "https://example.com/doc"
        real_client = httpx.AsyncClient

        def upstream(request):
            requests.append(request)
            if request.url.path == "/search":
                return httpx.Response(200, json={"results": [
                    {"url": origin, "title": "Doc", "content": "snippet"},
                    {"url": "https://other.example:8443/doc", "title": "Unusual port"},
                ]})
            self.assertEqual(str(request.url), f"{web_reader.BASE_URL}/scrape")
            self.assertEqual(request.method, "POST")
            self.assertEqual(json.loads(request.content), {
                "urls": [origin], "formats": ["markdown"], "max_chars": 6,
            })
            self.assertNotIn("authorization", request.headers)
            return httpx.Response(200, json={"results": [{
                "url": origin, "title": "Doc", "markdown": "123456789", "status": "ok",
            }]})

        def http_client(**kwargs):
            return real_client(transport=httpx.MockTransport(upstream), **kwargs)

        def gateway_client(host):
            transport = httpx.ASGITransport(app=gateway.app, client=(host, 82))
            return real_client(transport=transport, base_url="http://localhost")

        config = {"enabled": True, "host": "127.0.0.1", "web_search": True}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway.settings, "gateway_api_key", None),
            patch.object(web_reader, "installed", return_value=True) as installed,
            patch.object(gateway.httpx, "AsyncClient", side_effect=http_client),
            gateway_test_grants(),
        ):
            async with gateway_client("127.0.0.1") as client:
                plain = await client.post("/v1/search", json={"query": "docs", "limit": 1})
                self.assertEqual(plain.json(), {"results": [
                    {"url": origin, "title": "Doc", "snippet": "snippet"},
                ]})
                result = await client.post("/v1/search", json={"query": "docs", "include_read_ids": True})
                first, second = result.json()["results"]
                ref = first["read_id"]
                self.assertNotIn("read_id", second)
                self.assertEqual(len(requests), 2)

                raw = await client.post("/v1/web/read", json={"url": origin})
                self.assertEqual(raw.status_code, 400)
                too_big = await client.post("/v1/web/read", content=" " * (web_reader.MAX_REQUEST + 1))
                self.assertEqual(too_big.status_code, 413)
                async with gateway_client("::1") as other_client:
                    wrong_client = await other_client.post("/v1/web/read", json={"read_id": ref})
                    self.assertEqual(wrong_client.status_code, 404)
                self.assertEqual(len(requests), 2)
                ok = await client.post("/v1/web/read", json={"read_id": ref, "max_chars": 6})
                self.assertEqual(ok.json(), {
                    "url": origin, "title": "Doc", "markdown": "123456",
                    "truncated": True, "source_is_untrusted": True,
                })
                self.assertEqual(ok.headers["cache-control"], "no-store")
                with patch.object(web_reader, "extract", side_effect=web_reader.ReaderUnavailable):
                    unavailable = await client.post("/v1/web/read", json={"read_id": ref})
                    self.assertEqual(unavailable.status_code, 503)
                    self.assertEqual((await client.post("/v1/search", json={"query": "docs"})).status_code, 200)
                installed.return_value = False
                not_installed = await client.post("/v1/search", json={"query": "docs", "include_read_ids": True})
                self.assertNotIn("read_id", not_installed.json()["results"][0])
                config["web_search"] = False
                self.assertEqual((await client.post("/v1/web/read", json={"read_id": ref})).status_code, 403)

    def test_expiring_bounded_grants_and_public_url_policy(self):
        with gateway_test_grants(), patch.object(web_reader, "MAX_GRANTS", 2):
            url = "https://example.com/doc#heading"
            for candidate in ("https://localhost/", "https://127.0.0.1/", "https://host.local/", "https://user@example.com/"):
                self.assertIsNone(web_reader.grant(candidate, "client"))
            with patch.object(web_reader.time, "monotonic", return_value=100):
                oldest = web_reader.grant(url, "client")
                live = web_reader.grant(url, "client")
                web_reader.grant(url, "client")
            with patch.object(web_reader.time, "monotonic", return_value=101):
                self.assertIsNone(web_reader.resolve(oldest, "client"))
                self.assertEqual(web_reader.resolve(live, "client"), "https://example.com/doc")
            with patch.object(web_reader.time, "monotonic", return_value=100 + web_reader.GRANT_TTL):
                self.assertIsNone(web_reader.resolve(live, "client"))


def gateway_test_grants():
    return patch.object(web_reader, "_grants", web_reader.OrderedDict())
