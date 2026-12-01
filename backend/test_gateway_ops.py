from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

import backend.gateway as gateway_module
import backend.main as main_module
from backend.gateway import app as gateway_app
from backend.gateway_observability import UsageSniffer, access_log, metrics, tail_file
from backend.main import app, db, redact_log_text, settings

settings.trusted_hosts = "testserver"
KEY = "test-only-placeholder"
AUTH = {"Authorization": f"Bearer {KEY}"}
CHAT_MODEL = {
    "id": "primary", "name": "Modelo", "engine": "llama.cpp", "model_ref": "internal-model",
    "model_alias": "public-model", "port": 18080, "task": "chat", "api_protocol": "openai",
}


def upstream_json(url: str, body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=body, request=httpx.Request("POST", url))


class IsolatedDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.original_path = db.path
        self.original_key = settings.gateway_api_key
        db.path = Path(self.directory.name) / "gateway-ops.db"
        db.initialize()
        settings.gateway_api_key = KEY
        gateway_module._health_cache.clear()
        metrics.reset()
        activity = patch("backend.gateway.mark_gateway_inference")
        activity.start()
        self.addCleanup(activity.stop)
        # Whatever answers on this machine's Whisper/TTS ports must not leak into the routes.
        audio = patch("backend.gateway.audio_service_health", new=AsyncMock(return_value=None))
        audio.start()
        self.addCleanup(audio.stop)

    def tearDown(self) -> None:
        db.path = self.original_path
        settings.gateway_api_key = self.original_key
        self.directory.cleanup()


class HealthCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        gateway_module._health_cache.clear()

    def test_health_is_probed_once_per_window_and_a_refused_connection_hides_the_route(self) -> None:
        probe = AsyncMock(return_value=True)

        async def scenario() -> list[bool]:
            first = await gateway_module.cached_model_health(CHAT_MODEL)
            second = await gateway_module.cached_model_health(CHAT_MODEL)
            gateway_module.mark_unreachable(CHAT_MODEL)
            hidden = await gateway_module.cached_model_health(CHAT_MODEL)
            return [first, second, hidden]

        with patch("backend.gateway.model_is_healthy", new=probe):
            self.assertEqual(asyncio.run(scenario()), [True, True, False])
            self.assertEqual(probe.await_count, 1)
            key = gateway_module.health_key(CHAT_MODEL)
            probed_at, _ = gateway_module._health_cache[key]
            gateway_module._health_cache[key] = (probed_at - gateway_module.UNHEALTHY_CACHE_SECONDS - 1, False)
            self.assertTrue(asyncio.run(gateway_module.cached_model_health(CHAT_MODEL)))
            self.assertEqual(probe.await_count, 2)

    def test_health_keys_follow_the_backend_not_the_alias(self) -> None:
        self.assertEqual(
            gateway_module.health_key({**CHAT_MODEL, "_runtime_port": 18999}),
            "llama.cpp:18999",
        )
        self.assertEqual(
            gateway_module.health_key({"engine": "ollama", "model_ref": "qwen3:8b"}),
            "ollama:qwen3:8b",
        )
        self.assertEqual(
            gateway_module.health_key({"engine": "vllm", "endpoint_url": "http://127.0.0.1:8000/"}),
            "openai:http://127.0.0.1:8000",
        )


class RequestFilterTests(IsolatedDatabase):
    def test_strip_then_defaults_then_set_and_protected_fields_are_never_touched(self) -> None:
        main_module.save_preference(main_module.GATEWAY_FILTERS_KEY, json.dumps({
            "public-model": {
                "strip": ["logit_bias", "model"],
                "defaults": {"temperature": 0.6, "top_p": 0.9},
                "set": {"top_k": 20, "stream": True},
            },
        }))
        payload = {"model": "public-model", "logit_bias": {"1": 2}, "top_p": 0.5, "stream": False}
        gateway_module.apply_request_filters("public-model", payload)
        self.assertEqual(payload, {
            "model": "public-model", "top_p": 0.5, "stream": False, "temperature": 0.6, "top_k": 20,
        })
        untouched = {"model": "other", "top_p": 0.5}
        gateway_module.apply_request_filters("other", untouched)
        self.assertEqual(untouched, {"model": "other", "top_p": 0.5})

    def test_filters_reach_the_upstream_body_and_streams_disable_proxy_buffering(self) -> None:
        main_module.save_preference(main_module.GATEWAY_FILTERS_KEY, json.dumps({
            "public-model": {"strip": [], "defaults": {}, "set": {"temperature": 0.1}},
        }))
        sse = httpx.Response(
            200,
            stream=httpx.ByteStream(b'data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n'),
            headers={"content-type": "text/event-stream"},
            request=httpx.Request("POST", "http://127.0.0.1:18080/v1/chat/completions"),
        )
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=({"id": "p"}, {"public-model": CHAT_MODEL}))),
            patch("httpx.AsyncClient.send", new=AsyncMock(return_value=sse)) as send,
            TestClient(gateway_app) as gateway,
        ):
            response = gateway.post(
                "/v1/chat/completions",
                headers=AUTH,
                json={"model": "public-model", "stream": True, "temperature": 1.5, "messages": []},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        forwarded = json.loads(send.await_args.args[0].content)
        self.assertEqual(forwarded["temperature"], 0.1)
        self.assertEqual(forwarded["model"], "public-model")

    def test_dashboard_validates_filters_pause_and_idle_unload(self) -> None:
        with TestClient(app) as client:
            protected = client.put("/api/gateway/filters", json={"filters": {"a": {"set": {"messages": []}}}})
            self.assertEqual(protected.status_code, 400)
            invalid = client.put("/api/gateway/filters", json={"filters": {"a": {"strip": ["bad key"]}}})
            self.assertEqual(invalid.status_code, 400)
            saved = client.put("/api/gateway/filters", json={"filters": {
                "a": {"defaults": {"temperature": 0.7}, "strip": ["seed", "seed"]},
                "empty": {},
            }})
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["filters"], {"a": {"defaults": {"temperature": 0.7}, "set": {}, "strip": ["seed"]}})
            self.assertIn("model", client.get("/api/gateway/filters").json()["protected"])

            self.assertFalse(client.get("/api/gateway/pause").json()["paused"])
            self.assertTrue(client.put("/api/gateway/pause", json={"paused": True}).json()["paused"])
            self.assertFalse(client.put("/api/gateway/pause", json={"paused": False}).json()["paused"])

            unknown = client.put("/api/gateway/idle-unload", json={"minutes": {"nope": 10}})
            self.assertEqual(unknown.status_code, 404)
            created = client.post("/api/profiles", json={
                "name": "Proxy local", "engine": "llama.cpp", "model_ref": "internal-model",
                "model_alias": "public-model", "model_file": "/models/model.gguf", "port": 18080,
            })
            profile_id = created.json()["id"]
            too_long = client.put("/api/gateway/idle-unload", json={"minutes": {profile_id: 999_999}})
            self.assertEqual(too_long.status_code, 400)
            stored = client.put("/api/gateway/idle-unload", json={"minutes": {profile_id: 30}})
            self.assertEqual(stored.json()["minutes"], {profile_id: 30})
            off = client.put("/api/gateway/idle-unload", json={"minutes": {profile_id: 0}})
            self.assertEqual(off.json()["minutes"], {})


class PauseAndAdminTests(IsolatedDatabase):
    def test_pause_rejects_inference_and_admin_endpoints_always_need_the_key(self) -> None:
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=({"id": "p"}, {"public-model": CHAT_MODEL}))),
            TestClient(gateway_app) as gateway,
        ):
            self.assertEqual(gateway.post("/admin/pause").status_code, 401)
            self.assertTrue(gateway.post("/admin/pause", headers=AUTH).json()["paused"])
            self.assertTrue(gateway.get("/health").json()["paused"])
            paused = gateway.post("/v1/chat/completions", headers=AUTH, json={"model": "public-model", "messages": []})
            anthropic = gateway.post("/v1/messages", headers=AUTH, json={"model": "public-model", "messages": []})
            self.assertFalse(gateway.post("/admin/resume", headers=AUTH).json()["paused"])
        self.assertEqual(paused.status_code, 503)
        self.assertEqual(paused.json()["error"]["code"], "gateway_paused")
        self.assertEqual(paused.headers["retry-after"], "60")
        self.assertEqual(anthropic.status_code, 503)
        self.assertEqual(anthropic.json()["type"], "error")
        actions = [row["action"] for row in db.rows("SELECT action FROM audit_events ORDER BY id")]
        self.assertEqual(actions[-2:], ["gateway.pause", "gateway.resume"])

    def test_without_a_key_admin_endpoints_only_answer_loopback(self) -> None:
        settings.gateway_api_key = None
        with TestClient(gateway_app) as gateway:
            refused = gateway.post("/admin/pause")
        self.assertEqual(refused.status_code, 403)
        self.assertFalse(main_module.gateway_pause_state()["paused"])

    def test_upstream_passthrough_forwards_query_and_rejects_parent_segments(self) -> None:
        slots = httpx.Response(
            200,
            stream=httpx.ByteStream(b'[{"id": 0}]'),
            headers={"content-type": "application/json"},
            request=httpx.Request("GET", "http://127.0.0.1:18080/slots"),
        )
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=({"id": "p"}, {"public-model": CHAT_MODEL}))),
            patch("httpx.AsyncClient.send", new=AsyncMock(return_value=slots)) as send,
            TestClient(gateway_app) as gateway,
        ):
            denied = gateway.get("/upstream/public-model/slots")
            response = gateway.get("/upstream/public-model/slots?fail_on_no_slot=1", headers=AUTH)
            traversal = gateway.get("/upstream/public-model/a/%2E%2E/health", headers=AUTH)
            missing = gateway.get("/upstream/ghost/slots", headers=AUTH)
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(response.json(), [{"id": 0}])
        self.assertEqual(str(send.await_args.args[0].url), "http://127.0.0.1:18080/slots?fail_on_no_slot=1")
        self.assertNotIn("authorization", send.await_args.args[0].headers)
        self.assertEqual(traversal.status_code, 400)
        self.assertEqual(missing.status_code, 404)


class EndpointTests(IsolatedDatabase):
    def test_infill_only_reaches_llama_cpp(self) -> None:
        ollama = {**CHAT_MODEL, "engine": "ollama", "model_alias": "ollama-chat", "model_ref": "qwen3:8b"}
        routes = {"public-model": CHAT_MODEL, "ollama-chat": ollama}
        filled = upstream_json("http://127.0.0.1:18080/infill", {"content": "pass"})
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=({"id": "p"}, routes))),
            patch("httpx.AsyncClient.send", new=AsyncMock(return_value=filled)) as send,
            TestClient(gateway_app) as gateway,
        ):
            refused = gateway.post("/infill", headers=AUTH, json={"model": "ollama-chat", "input_prefix": "def "})
            accepted = gateway.post("/infill", headers=AUTH, json={"model": "public-model", "input_prefix": "def "})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"]["code"], "capability_not_supported")
        self.assertEqual(accepted.json(), {"content": "pass"})
        self.assertEqual(str(send.await_args.args[0].url), "http://127.0.0.1:18080/infill")

    def test_voices_need_a_tts_model(self) -> None:
        tts = {
            "id": "tts", "engine": "openai-compatible", "model_ref": "kokoro", "model_alias": "voice",
            "endpoint_url": "http://127.0.0.1:8880", "task": "tts", "api_protocol": "openai",
        }
        voices = httpx.Response(200, json={"voices": ["af_bella"]}, request=httpx.Request("GET", "http://x"))
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=({"id": "p"}, {"voice": tts, "public-model": CHAT_MODEL}))),
            patch("httpx.AsyncClient.get", new=AsyncMock(return_value=voices)) as get,
            TestClient(gateway_app) as gateway,
        ):
            listed = gateway.get("/v1/audio/voices?model=voice", headers=AUTH)
            wrong = gateway.get("/v1/audio/voices?model=public-model", headers=AUTH)
            missing = gateway.get("/v1/audio/voices", headers=AUTH)
        self.assertEqual(listed.json(), {"voices": ["af_bella"]})
        self.assertEqual(get.await_args.args[0], "http://127.0.0.1:8880/v1/audio/voices")
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["error"]["code"], "model_not_found")


def service_health(whisper: dict[str, Any] | None, tts: dict[str, Any] | None) -> AsyncMock:
    by_url = {settings.whisper_url.rstrip("/"): whisper, settings.tts_url.rstrip("/"): tts}

    async def probe(url: str) -> dict[str, Any] | None:
        return by_url.get(url)

    return AsyncMock(side_effect=probe)


def streamed(body: bytes, content_type: str) -> httpx.Response:
    return httpx.Response(
        200, stream=httpx.ByteStream(body), headers={"content-type": content_type},
        request=httpx.Request("POST", "http://upstream"),
    )


class ManagedAudioTests(IsolatedDatabase):
    def setUp(self) -> None:
        super().setUp()
        gateway_module._audio_service_cache.clear()

    def test_audio_aliases_only_use_what_the_services_already_hold(self) -> None:
        idle = service_health({"loaded_models": []}, {"loaded": None})
        busy = service_health({"loaded_models": ["large-v3"]}, {"loaded": "k2-fsa/OmniVoice", "reference": "es-ref"})
        with patch("backend.gateway.audio_service_health", new=idle):
            routes = asyncio.run(gateway_module.managed_audio_routes())
        self.assertEqual(set(routes), {"mydgx-stt"})
        self.assertEqual(routes["mydgx-stt"]["model_ref"], "whisper")
        with patch("backend.gateway.audio_service_health", new=busy):
            routes = asyncio.run(gateway_module.managed_audio_routes())
        self.assertEqual(routes["mydgx-stt"]["model_ref"], "large-v3")
        self.assertEqual(routes["mydgx-tts"]["model_ref"], "k2-fsa/OmniVoice")
        with patch("backend.gateway.audio_service_health", new=service_health(None, None)):
            self.assertEqual(asyncio.run(gateway_module.managed_audio_routes()), {})

    def test_a_profile_alias_wins_and_audio_alone_still_publishes(self) -> None:
        profile_stt = {**CHAT_MODEL, "task": "asr", "model_alias": "MYDGX-STT"}
        merged = gateway_module.with_managed_audio({"MYDGX-STT": profile_stt}, {"mydgx-stt": {"task": "asr"}})
        self.assertEqual(merged, {"MYDGX-STT": profile_stt})
        audio = service_health({"loaded_models": []}, None)
        no_profiles = patch("backend.gateway.active_routes", side_effect=main_module.HTTPException(503, "none"))
        with no_profiles, patch("backend.gateway.audio_service_health", new=audio):
            profile, routes = asyncio.run(gateway_module.loaded_routes())
        self.assertEqual(profile["id"], "managed-whisper")
        self.assertEqual(set(routes), {"mydgx-stt"})
        with no_profiles, patch("backend.gateway.audio_service_health", new=service_health(None, None)):
            with self.assertRaises(main_module.HTTPException):
                asyncio.run(gateway_module.loaded_routes())

    def test_open_webui_requests_reach_the_loaded_audio_models(self) -> None:
        health = service_health({"loaded_models": ["large-v3"]}, {"loaded": "k2-fsa/OmniVoice", "reference": "es-ref"})
        send = AsyncMock(side_effect=[
            streamed(b'{"text": "hola"}', "application/json"),
            streamed(b"RIFF-audio", "audio/wav"),
        ])
        with (
            patch("backend.gateway.active_routes", return_value=({"id": "p"}, {"public-model": CHAT_MODEL})),
            patch("backend.gateway.cached_model_health", new=AsyncMock(return_value=True)),
            patch("backend.gateway.audio_service_health", new=health),
            patch("httpx.AsyncClient.send", new=send),
            TestClient(gateway_app) as gateway,
        ):
            listed = gateway.get("/v1/models", headers=AUTH).json()["data"]
            running = gateway.get("/running", headers=AUTH).json()["models"]
            voices = gateway.get("/v1/audio/voices", headers=AUTH)
            text = gateway.post(
                "/v1/audio/transcriptions", headers=AUTH,
                data={"model": "mydgx-stt", "language": "es"},
                files={"file": ("note.webm", b"audio", "application/octet-stream")},
            )
            spoken = gateway.post(
                "/v1/audio/speech", headers=AUTH,
                json={"model": "mydgx-tts", "input": "hola", "voice": "default", "language": "es"},
            )
        tasks = {item["id"]: item["task"] for item in listed}
        self.assertEqual(tasks, {"public-model": "chat", "mydgx-stt": "asr", "mydgx-tts": "tts"})
        self.assertEqual(
            {item["id"]: item["profile_id"] for item in running},
            {"public-model": None, "mydgx-stt": "managed-whisper", "mydgx-tts": "managed-tts"},
        )
        self.assertEqual(voices.json(), {"voices": [{"id": "default", "name": "es-ref"}]})
        self.assertEqual(text.json(), {"text": "hola"})
        transcription = send.await_args_list[0].args[0]
        self.assertEqual(str(transcription.url), f"{settings.whisper_url.rstrip('/')}/v1/audio/transcriptions")
        body = transcription.read()
        self.assertIn(b"large-v3", body)
        self.assertNotIn(b"mydgx-stt", body)
        self.assertEqual(spoken.content, b"RIFF-audio")
        speech = send.await_args_list[1].args[0]
        self.assertEqual(str(speech.url), f"{settings.tts_url.rstrip('/')}/v1/audio/speech")
        self.assertEqual(
            json.loads(speech.read()),
            {"model": "k2-fsa/OmniVoice", "input": "hola", "voice": "default", "language": "es"},
        )


class ObservabilityTests(IsolatedDatabase):
    def test_metrics_and_access_log_carry_alias_status_and_tokens_but_never_content(self) -> None:
        answer = upstream_json("http://127.0.0.1:18080/v1/chat/completions", {
            "choices": [{"message": {"content": "private answer"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
        })
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=({"id": "p"}, {"public-model": CHAT_MODEL}))),
            patch("httpx.AsyncClient.send", new=AsyncMock(return_value=answer)),
            patch("backend.gateway.model_is_healthy", new=AsyncMock(return_value=True)),
            patch("backend.gateway.active_routes", return_value=({"id": "p"}, {"public-model": CHAT_MODEL})),
            TestClient(gateway_app) as gateway,
        ):
            ok = gateway.post("/v1/chat/completions", headers=AUTH, json={
                "model": "public-model", "messages": [{"role": "user", "content": "secret prompt"}],
            })
            unknown = gateway.post("/v1/chat/completions", headers=AUTH, json={"model": "made-up", "messages": []})
            scraped = gateway.get("/metrics", headers=AUTH).text
            running = gateway.get("/running", headers=AUTH).json()
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(unknown.status_code, 404)
        self.assertIn(
            'mydgx_gateway_requests_total{endpoint="/v1/chat/completions",model="public-model",status="200"} 1',
            scraped,
        )
        self.assertIn('mydgx_gateway_requests_total{endpoint="/v1/chat/completions",model="-",status="404"} 1', scraped)
        self.assertNotIn("made-up", scraped)
        self.assertIn('mydgx_gateway_tokens_total{model="public-model",kind="prompt"} 7', scraped)
        self.assertIn('mydgx_gateway_tokens_total{model="public-model",kind="completion"} 3', scraped)
        self.assertIn('mydgx_gateway_model_up{model="public-model"} 1', scraped)
        self.assertIn("mydgx_gateway_paused 0", scraped)
        self.assertEqual(running["models"][0]["id"], "public-model")
        self.assertTrue(running["models"][0]["healthy"])
        self.assertIsNotNone(running["models"][0]["last_used"])
        entries = [json.loads(line) for _, line in list(access_log.lines)[-2:]]
        self.assertEqual([entry["status"] for entry in entries], [200, 404])
        self.assertEqual(entries[0]["prompt_tokens"], 7)
        self.assertEqual(entries[0]["client"], "remote")
        logged = json.dumps(entries)
        for leaked in ("secret prompt", "private answer", KEY, "testclient"):
            self.assertNotIn(leaked, logged)

    def test_usage_sniffer_reads_numbers_split_across_chunks(self) -> None:
        sniffer = UsageSniffer()
        sniffer.feed(b'data: {"usage":{"prompt_tok')
        sniffer.feed(b'ens": 12, "completion_tokens": 4}}\n\n')
        sniffer.feed(b'data: {"type":"message_delta","usage":{"output_tokens":9}}\n\n')
        self.assertEqual(sniffer.values, {"prompt": 12, "completion": 9})
        quoted = UsageSniffer()
        quoted.feed(b'{"content":"say \\"prompt_tokens\\": 99"}')
        self.assertEqual(quoted.values, {})

    def test_model_log_tail_redacts_secrets_and_follows_appends(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.log"
            path.write_text("old line\nAuthorization: Bearer abc.def.ghi\n", encoding="utf-8")
            polls = {"count": 0}

            async def disconnected() -> bool:
                polls["count"] += 1
                if polls["count"] == 1:
                    with path.open("a", encoding="utf-8") as handle:
                        handle.write("api_key=hunter2 loaded\n")
                return polls["count"] > 1

            async def collect() -> str:
                chunks = []
                with patch("backend.gateway_observability.LOG_POLL_SECONDS", 0):
                    async for chunk in tail_file(path, True, disconnected, redact_log_text):
                        chunks.append(chunk.decode())
                return "".join(chunks)

            text = asyncio.run(collect())
        self.assertIn("old line", text)
        self.assertIn("loaded", text)
        self.assertNotIn("abc.def.ghi", text)
        self.assertNotIn("hunter2", text)


class IdleUnloadTests(IsolatedDatabase):
    def setUp(self) -> None:
        super().setUp()
        self.original_ids = list(main_module._runtime_profile_ids)
        main_module._idle_unload_since.clear()
        self.addCleanup(main_module._idle_unload_since.clear)

    def tearDown(self) -> None:
        main_module._runtime_profile_ids[:] = self.original_ids
        super().tearDown()

    def test_only_opted_in_profiles_without_gateway_traffic_are_stopped(self) -> None:
        main_module._runtime_profile_ids[:] = ["chat", "rag"]
        main_module.save_preference(main_module.IDLE_UNLOAD_KEY, json.dumps({"chat": 1}))
        stop = AsyncMock(side_effect=lambda profile_id: main_module._runtime_profile_ids.remove(profile_id))
        with (
            patch.object(main_module, "stop_runtime_profile", new=stop),
            patch.object(main_module, "benchmark_is_active", return_value=False),
        ):
            self.assertEqual(asyncio.run(main_module.idle_unload_tick(1000.0)), [])
            self.assertEqual(asyncio.run(main_module.idle_unload_tick(1030.0)), [])
            main_module.save_preference(main_module.GATEWAY_PROFILE_ACTIVITY_KEY, json.dumps({"chat": 1050.0}))
            self.assertEqual(asyncio.run(main_module.idle_unload_tick(1100.0)), [])
            self.assertEqual(asyncio.run(main_module.idle_unload_tick(1111.0)), ["chat"])
            self.assertEqual(asyncio.run(main_module.idle_unload_tick(99_999.0)), [])
        stop.assert_awaited_once_with("chat")
        self.assertEqual(main_module._runtime_profile_ids, ["rag"])
        audit = db.rows("SELECT action, detail FROM audit_events WHERE action='profile.idle_unload'")
        self.assertEqual(len(audit), 1)

    def test_nothing_is_stopped_during_a_benchmark_or_without_configuration(self) -> None:
        main_module._runtime_profile_ids[:] = ["chat"]
        stop = AsyncMock()
        with patch.object(main_module, "stop_runtime_profile", new=stop):
            self.assertEqual(asyncio.run(main_module.idle_unload_tick(10_000.0)), [])
            main_module.save_preference(main_module.IDLE_UNLOAD_KEY, json.dumps({"chat": 1}))
            with patch.object(main_module, "benchmark_is_active", return_value=True):
                self.assertEqual(asyncio.run(main_module.idle_unload_tick(20_000.0)), [])
        stop.assert_not_awaited()

    def test_gateway_records_profile_activity_for_real_profiles_only(self) -> None:
        request = type("FakeRequest", (), {"state": type("State", (), {})()})()
        gateway_module._profile_activity.clear()
        gateway_module._profile_activity_written = float("-inf")
        gateway_module.note_model(request, "public-model", {**CHAT_MODEL, "_profile_id": "managed-comfyui"})
        self.assertEqual(main_module.gateway_profile_activity(), {})
        before = time.time()
        gateway_module.note_model(request, "public-model", {**CHAT_MODEL, "_profile_id": "chat"})
        self.assertGreaterEqual(main_module.gateway_profile_activity()["chat"], before)
        self.assertEqual(request.state.model_alias, "public-model")


if __name__ == "__main__":
    unittest.main()
