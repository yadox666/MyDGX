from __future__ import annotations

import asyncio
import gc
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

import backend.gateway as gateway_module
import backend.main as main_module
from backend.gateway import app as gateway_app
from backend.gateway_observability import LiveActivity, UsageSniffer, access_log, live, metrics, tail_file
from backend.main import db, redact_log_text, settings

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
        live.reset()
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


class StreamingTests(IsolatedDatabase):
    def test_the_request_body_is_forwarded_as_sent_and_streams_disable_proxy_buffering(self) -> None:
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
        self.assertEqual(forwarded["temperature"], 1.5)
        self.assertEqual(forwarded["model"], "public-model")


class AdminTests(IsolatedDatabase):
    def test_admin_endpoints_need_the_key_even_from_loopback(self) -> None:
        with TestClient(gateway_app) as gateway:
            self.assertEqual(gateway.get("/logs/stream/access").status_code, 401)

    def test_without_a_key_admin_endpoints_only_answer_loopback(self) -> None:
        settings.gateway_api_key = None
        with TestClient(gateway_app) as gateway:
            refused = gateway.get("/logs/stream/access")
        self.assertEqual(refused.status_code, 403)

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


VIDEO_MODEL = {
    "id": "video", "engine": "comfyui", "model_ref": "ltx", "model_alias": "comfyui-video",
    "task": "video-generation", "api_protocol": "comfyui",
}


class NativeVideoTests(IsolatedDatabase):
    def routes(self) -> AsyncMock:
        return AsyncMock(return_value=({"id": "p"}, {"comfyui-video": VIDEO_MODEL}))

    def test_native_multipart_request_starts_a_managed_video_job(self) -> None:
        result = {"id": "job-1", "object": "video", "status": "queued"}
        with (
            patch("backend.gateway.loaded_routes", new=self.routes()),
            patch("backend.gateway.start_managed_video", return_value="job-1") as start,
            patch("backend.gateway.managed_video_payload", return_value=result),
            TestClient(gateway_app) as gateway,
        ):
            response = gateway.post(
                "/v1/videos",
                headers=AUTH,
                files={"prompt": (None, "  A cinematic sunrise  "), "model": (None, "comfyui-video")},
            )
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), result)
        start.assert_called_once_with(VIDEO_MODEL, "A cinematic sunrise")

    def test_native_multipart_request_requires_a_prompt(self) -> None:
        start = unittest.mock.Mock()
        with (
            patch("backend.gateway.loaded_routes", new=self.routes()),
            patch("backend.gateway.start_managed_video", new=start),
            TestClient(gateway_app) as gateway,
        ):
            response = gateway.post(
                "/v1/videos", headers=AUTH, files={"model": (None, "comfyui-video")}
            )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "prompt_required")
        start.assert_not_called()

    def test_json_video_request_remains_supported(self) -> None:
        result = {"id": "job-2", "object": "video", "status": "queued"}
        with (
            patch("backend.gateway.loaded_routes", new=self.routes()),
            patch("backend.gateway.start_managed_video", return_value="job-2") as start,
            patch("backend.gateway.managed_video_payload", return_value=result),
            TestClient(gateway_app) as gateway,
        ):
            response = gateway.post(
                "/v1/videos", headers=AUTH, json={"model": "comfyui-video", "prompt": "Ocean waves"}
            )
        self.assertEqual(response.status_code, 202, response.text)
        start.assert_called_once_with(VIDEO_MODEL, "Ocean waves")

    def test_polling_a_managed_video_does_not_depend_on_engine_health(self) -> None:
        result = {"id": "job-3", "object": "video", "status": "running", "progress": 10.0}
        without_engine = AsyncMock(return_value=({"id": "p"}, {}))
        with (
            patch("backend.gateway.loaded_routes", new=without_engine),
            patch("backend.gateway.managed_video_payload", return_value=result),
            TestClient(gateway_app) as gateway,
        ):
            polled = gateway.get("/v1/videos/job-3", headers=AUTH)
        self.assertEqual(polled.status_code, 200, polled.text)
        self.assertEqual(polled.json(), result)
        without_engine.assert_not_awaited()
        with (
            patch("backend.gateway.loaded_routes", new=without_engine),
            patch("backend.gateway.managed_video_payload", return_value=None),
            TestClient(gateway_app) as gateway,
        ):
            unknown = gateway.get("/v1/videos/other", headers=AUTH)
        self.assertEqual(unknown.json()["error"]["code"], "video_route_ambiguous")


EMBEDDINGS_MODEL = {
    "id": "embed", "engine": "llama.cpp", "model_ref": "bge", "model_alias": "embedder",
    "port": 18081, "task": "embeddings", "api_protocol": "openai",
}
NAMED_JSON_ENDPOINTS = (
    "/v1/chat/completions", "/v1/completions", "/v1/embeddings", "/v1/responses",
    "/v1/responses/compact", "/v1/responses/input_tokens", "/v1/messages", "/v1/messages/count_tokens",
    "/v1/images/generations", "/v1/audio/speech", "/v1/videos/generations", "/v1/rerank", "/v1/redact",
    "/infill",
)


class RoutingContainmentTests(IsolatedDatabase):
    """Only published aliases reach a backend, and the gateway never relays a client's credentials."""

    def published(self, routes: dict[str, dict[str, Any]], health: AsyncMock | None = None) -> Any:
        return (
            patch("backend.gateway.active_routes", return_value=({"id": "p"}, routes)),
            patch("backend.gateway.cached_model_health", new=health or AsyncMock(return_value=True)),
            patch.object(gateway_module.litellm_adapter, "ensure", new=AsyncMock(return_value=True)),
        )

    def test_unknown_names_never_reach_a_backend_on_any_endpoint(self) -> None:
        upstream = AsyncMock(side_effect=AssertionError("an unknown name reached a backend"))
        routes_patch, health_patch, adapter_patch = self.published({"public-model": CHAT_MODEL})
        with (
            routes_patch, health_patch, adapter_patch,
            patch("httpx.AsyncClient.send", new=upstream),
            patch("httpx.AsyncClient.post", new=upstream),
            patch("httpx.AsyncClient.get", new=upstream),
            TestClient(gateway_app) as gateway,
        ):
            body = {"model": "made-up", "messages": [], "input": "hola", "prompt": "x", "max_tokens": 1}
            responses = {path: gateway.post(path, headers=AUTH, json=body) for path in NAMED_JSON_ENDPOINTS}
            responses["/v1/audio/transcriptions"] = gateway.post(
                "/v1/audio/transcriptions", headers=AUTH, data={"model": "made-up"},
                files={"file": ("note.webm", b"audio", "application/octet-stream")},
            )
            responses["/v1/audio/voices"] = gateway.get("/v1/audio/voices?model=made-up", headers=AUTH)
            responses["/v1/models/{id}"] = gateway.get("/v1/models/made-up", headers=AUTH)
            responses["/upstream"] = gateway.get("/upstream/made-up/v1/models", headers=AUTH)
        for path, response in responses.items():
            with self.subTest(path=path):
                self.assertEqual(response.status_code, 404, response.text)
                if not path.startswith("/v1/messages"):
                    self.assertEqual(response.json()["error"]["code"], "model_not_found")
        upstream.assert_not_awaited()

    def test_client_credentials_are_not_relayed_to_backends(self) -> None:
        answer = upstream_json("http://127.0.0.1:18080/v1/chat/completions", {"choices": []})
        send = AsyncMock(return_value=answer)
        routes_patch, health_patch, adapter_patch = self.published({"public-model": CHAT_MODEL})
        headers = {**AUTH, "x-api-key": KEY, "cookie": "session=placeholder"}
        with routes_patch, health_patch, adapter_patch, patch("httpx.AsyncClient.send", new=send), TestClient(gateway_app) as gateway:
            gateway.post("/v1/chat/completions", headers=headers, json={"model": "public-model", "messages": []})
            gateway.post("/v1/messages", headers=headers, json={"model": "public-model", "messages": [], "max_tokens": 1})
        self.assertEqual(send.await_count, 2)
        for call in send.await_args_list:
            forwarded = {name.lower() for name in call.args[0].headers}
            self.assertFalse({"authorization", "x-api-key", "cookie"} & forwarded, forwarded)

    def test_a_named_request_only_probes_its_own_backend(self) -> None:
        health = AsyncMock(return_value=True)
        answer = upstream_json("http://127.0.0.1:18080/v1/chat/completions", {"choices": []})
        routes_patch, health_patch, adapter_patch = self.published(
            {"public-model": CHAT_MODEL, "embedder": EMBEDDINGS_MODEL}, health,
        )
        with (
            routes_patch, health_patch, adapter_patch,
            patch("httpx.AsyncClient.send", new=AsyncMock(return_value=answer)),
            TestClient(gateway_app) as gateway,
        ):
            gateway.post("/v1/chat/completions", headers=AUTH, json={"model": "public-model", "messages": []})
        self.assertEqual([call.args[0]["model_alias"] for call in health.await_args_list], ["public-model"])

    def test_a_wrong_endpoint_names_the_one_that_serves_the_model(self) -> None:
        routes_patch, health_patch, adapter_patch = self.published({"embedder": EMBEDDINGS_MODEL})
        with routes_patch, health_patch, adapter_patch, TestClient(gateway_app) as gateway:
            english = gateway.post("/v1/chat/completions", headers=AUTH, json={"model": "embedder", "messages": []})
            spanish = gateway.post(
                "/v1/chat/completions", headers={**AUTH, "x-mydgx-language": "es"},
                json={"model": "embedder", "messages": []},
            )
        self.assertEqual(english.status_code, 400)
        error = english.json()["error"]
        self.assertEqual(error["code"], "capability_not_supported")
        self.assertEqual(error["supported_endpoints"], ["/v1/embeddings"])
        self.assertEqual(error["message"], "Model 'embedder' does not support this endpoint; use /v1/embeddings")
        self.assertEqual(
            spanish.json()["error"]["message"],
            "El modelo 'embedder' no admite este endpoint; usa /v1/embeddings",
        )

    def test_alias_lookup_ignores_case_and_answers_with_the_published_alias(self) -> None:
        answer = upstream_json("http://127.0.0.1:18080/v1/chat/completions", {"choices": []})
        send = AsyncMock(return_value=answer)
        routes_patch, health_patch, adapter_patch = self.published({"public-model": CHAT_MODEL})
        with routes_patch, health_patch, adapter_patch, patch("httpx.AsyncClient.send", new=send), TestClient(gateway_app) as gateway:
            chat = gateway.post("/v1/chat/completions", headers=AUTH, json={"model": "Public-Model", "messages": []})
            listed = gateway.get("/v1/models/PUBLIC-MODEL", headers=AUTH)
            anthropic = gateway.post(
                "/v1/messages", headers=AUTH, json={"model": "PUBLIC-model", "messages": [], "max_tokens": 1},
            )
        self.assertEqual(chat.status_code, 200)
        self.assertEqual(listed.json()["id"], "public-model")
        self.assertEqual(anthropic.status_code, 200)
        self.assertEqual(json.loads(send.await_args_list[1].args[0].read())["model"], "public-model")

    def test_duplicate_aliases_are_reported_instead_of_silently_hidden(self) -> None:
        first = {**CHAT_MODEL, "id": "a-model"}
        second = {**CHAT_MODEL, "id": "b-model", "model_alias": "PUBLIC-MODEL", "port": 18090}
        models = {"profile-a": [first], "profile-b": [second]}
        gateway_module._reported_conflicts.clear()
        with (
            patch("backend.gateway.running_profiles", return_value=[{"id": "profile-a"}, {"id": "profile-b"}]),
            patch("backend.gateway.running_profile_models", side_effect=lambda profile: models[profile["id"]]),
            patch("backend.gateway.managed_comfyui_enabled", return_value=False),
            patch("backend.gateway.cached_model_health", new=AsyncMock(return_value=True)),
            patch("builtins.print") as printed,
            TestClient(gateway_app) as gateway,
        ):
            _, routes = gateway_module.active_routes()
            gateway_module.active_routes()
            running = gateway.get("/running", headers=AUTH).json()
        self.assertEqual(list(routes), ["public-model"])
        self.assertEqual(routes["public-model"]["_profile_id"], "profile-a")
        self.assertEqual(
            running["alias_conflicts"],
            [{"alias": "public-model", "profile_id": "profile-a", "shadowed_profile_id": "profile-b"}],
        )
        reports = [call for call in printed.call_args_list if "public-model" in str(call.args)]
        self.assertEqual(len(reports), 1)

    def test_the_model_list_comes_from_records_not_from_the_runtime(self) -> None:
        upstream = AsyncMock(side_effect=AssertionError("the model list asked a runtime"))
        routes_patch, health_patch, adapter_patch = self.published({"public-model": CHAT_MODEL})
        with (
            routes_patch, health_patch, adapter_patch,
            patch("httpx.AsyncClient.get", new=upstream),
            patch("httpx.AsyncClient.send", new=upstream),
            TestClient(gateway_app) as gateway,
        ):
            listed = gateway.get("/v1/models", headers=AUTH).json()["data"]
        self.assertEqual([item["id"] for item in listed], ["public-model"])
        upstream.assert_not_awaited()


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
            {"model": "k2-fsa/OmniVoice", "input": "hola", "language": "es", "response_format": "wav"},
        )

    def test_library_voice_adds_its_reference_recording_and_language(self) -> None:
        voices = Path(self.directory.name) / "tts-voices"
        voices.mkdir()
        (voices / "narradora-abc123.wav").write_bytes(b"RIFF-reference")
        (voices / "narradora-abc123.json").write_text(json.dumps({
            "id": "narradora-abc123", "name": "Narradora", "language": "es",
            "reference_text": "Hola, esta es mi voz.", "duration_seconds": 4.0,
        }), encoding="utf-8")
        health = service_health(None, {"loaded": "Qwen/Qwen3-TTS-12Hz-1.7B-Base", "reference": "librispeech"})
        send = AsyncMock(return_value=streamed(b"RIFF-audio", "audio/wav"))
        with (
            patch("backend.main.tts_voice_dir", return_value=voices),
            patch("backend.gateway.active_routes", return_value=({"id": "p"}, {})),
            patch("backend.gateway.audio_service_health", new=health),
            patch("httpx.AsyncClient.send", new=send),
            TestClient(gateway_app) as gateway,
        ):
            listed = gateway.get("/v1/audio/voices", headers=AUTH).json()
            gateway.post("/v1/audio/speech", headers=AUTH, json={
                "model": "mydgx-tts", "input": "Buenos días", "voice": "narradora-abc123",
            })
        self.assertEqual(listed["voices"], [
            {"id": "default", "name": "librispeech"},
            {"id": "narradora-abc123", "name": "Narradora"},
        ])
        body = json.loads(send.await_args.args[0].read())
        self.assertEqual(body["language"], "es")
        self.assertEqual(body["reference_text"], "Hola, esta es mi voz.")
        self.assertEqual(body["reference_audio"], "UklGRi1yZWZlcmVuY2U=")
        self.assertNotIn("voice", body)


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
        self.assertIn("mydgx_gateway_model_up", scraped)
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

    def test_usage_sniffer_reads_cached_tokens_in_every_dialect(self) -> None:
        openai = UsageSniffer()
        openai.feed(b'{"usage":{"prompt_tokens":100,"completion_tokens":5,"prompt_tokens_details":{"cached_tokens":80}}}')
        self.assertEqual((openai.usage()["cached"], openai.prompt_total()), (80, 100))
        anthropic = UsageSniffer()
        anthropic.feed(b'{"usage":{"input_tokens":20,"cache_read_input_tokens":80,"output_tokens":5}}')
        self.assertEqual((anthropic.usage()["cached"], anthropic.prompt_total()), (80, 100))
        llama = UsageSniffer()
        llama.feed(b'data: {"choices":[],"timings":{"cache_n":14,"prompt_n":4,"predicted_n":8}}')
        self.assertEqual(llama.usage(), {"cached": 14, "prompt": 18, "completion": 8})

    def test_live_phase_follows_the_stream_and_ignores_quoted_text(self) -> None:
        activity = LiveActivity()
        entry = activity.start("/v1/chat/completions", SimpleNamespace(model_alias="m"))
        phases = []
        for chunk in (
            b'data: {"choices":[{"delta":{"role":"assistant","content":null}}]}',
            b'data: {"choices":[{"delta":{"reasoning_content":"hm"}}]}',
            b'data: {"choices":[{"delta":{"content":"say \\"tool_calls\\":[{ now"}}]}',
            b'data: {"choices":[{"delta":{"tool_ca', b'lls":[{"index":0}]}}]}',
        ):
            entry.feed(chunk)
            phases.append(entry.phase)
        self.assertEqual(phases, ["waiting", "thinking", "writing", "writing", "tool"])
        self.assertNotIn("say", json.dumps(activity.by_model()))
        del entry
        gc.collect()
        self.assertEqual(activity.by_model(), {})

    def test_slots_show_reading_generating_and_time_without_progress(self) -> None:
        activity = LiveActivity()
        slot = {
            "id": 0, "id_task": 5, "is_processing": True, "n_prompt_tokens": 1000, "n_prompt_tokens_cache": 600,
            "n_prompt_tokens_processed": 100, "next_token": [{"n_decoded": 0}], "prompt": "secret",
        }
        with patch("backend.gateway_observability.time.monotonic", side_effect=[10.0, 55.0, 60.0]):
            first = activity.slots("m", [slot, {"id": 1, "is_processing": False}])
            stalled = activity.slots("m", [slot])
            moving = activity.slots("m", [{**slot, "next_token": [{"n_decoded": 3}]}])
        self.assertEqual((first[0]["phase"], first[0]["read_tokens"], first[0]["cached_tokens"]), ("reading", 700, 600))
        self.assertIsNone(first[0]["prompt_tokens"])  # llama.cpp raises n_prompt_tokens as it reads
        self.assertEqual(len(first), 1)
        self.assertEqual(stalled[0]["quiet_seconds"], 45.0)
        self.assertEqual((moving[0]["phase"], moving[0]["quiet_seconds"]), ("generating", 0.0))
        self.assertNotIn("secret", json.dumps(first))

    def test_activity_lists_a_request_while_it_runs_and_its_cache_when_done(self) -> None:
        during: list[dict[str, Any]] = []

        async def send(*_: Any, **__: Any) -> httpx.Response:
            during.append(await gateway_module.live_activity())
            return upstream_json("http://127.0.0.1:18080/v1/chat/completions", {
                "choices": [{"message": {"content": "private answer"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 6}},
            })

        slots = AsyncMock(return_value=[{"phase": "reading"}])
        routes = ({"id": "p"}, {"public-model": CHAT_MODEL})
        with (
            patch("backend.gateway.loaded_routes", new=AsyncMock(return_value=routes)),
            patch("backend.gateway.active_routes", return_value=routes),
            patch("backend.gateway.llama_slots", new=slots),
            patch("httpx.AsyncClient.send", new=send),
            TestClient(gateway_app) as gateway,
        ):
            gateway.post("/v1/chat/completions", headers=AUTH, json={
                "model": "public-model", "messages": [{"role": "user", "content": "secret prompt"}],
            })
            denied = gateway.get("/activity")
            after = gateway.get("/activity", headers=AUTH).json()["models"]
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(during[0]["models"][0]["requests"][0]["phase"], "waiting")
        self.assertEqual(during[0]["models"][0]["slots"], [{"phase": "reading"}])
        self.assertEqual(after[0]["requests"], [])
        self.assertEqual((after[0]["last"]["prompt_tokens"], after[0]["last"]["cached_tokens"]), (10, 6))
        self.assertNotIn("secret prompt", json.dumps([during, after]))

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


if __name__ == "__main__":
    unittest.main()
