import ast
import json
import os
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from backend import gateway, main, openwebui_suggestions as suggestions, prompter, scene_continuity
from backend.test_translate_commands import load_filter


MODEL_REF = "qwen-image-uncensored"
ALIAS = f"comfyui-image:{MODEL_REF}"
MODEL = {"task": "image-generation", "api_protocol": "comfyui", "model_ref": MODEL_REF,
         "model_alias": ALIAS, "_profile_id": "managed-comfyui", "name": "Qwen Omni",
         "comfyui": {"image_workflow": "qwen-image-2.1-uncensored-edit-api.json"}}
IMAGE = "data:image/png;base64,AAAA"


class PromptOverrideTests(unittest.TestCase):
    def test_prompter_tries_loaded_uncensored_text_writers_in_order_after_refusals(self):
        configured, specialist, general = ("profile:p:configured", "profile:p:specialist", "profile:p:general")
        runtime = ("http", "127.0.0.1", 9001, "", "primary")
        models = [
            {"candidate": configured, "_local": True, "_runtime": runtime},
            {"candidate": "profile:p:alias", "uncensored": True, "_local": True, "_runtime": runtime},
            {"candidate": "profile:p:remote", "uncensored": True, "model": "PromptEnhancer-Img2img-Edit"},
            {"candidate": "profile:p:vision", "uncensored": True, "_local": True, "_task": "vision",
             "model": "PromptEnhancer-Img2img-Edit"},
            {"candidate": "profile:p:normal", "_local": True, "model": "PromptEnhancer-Img2img-Edit"},
            {"candidate": general, "uncensored": True, "_local": True, "parameter_size_b": 70},
            {"candidate": specialist, "uncensored": True, "_local": True, "model": "Qwen3.5-9B"},
        ]
        config = {**gateway.gateway_runtime_config(), "prompter_model": configured}
        prompt = "Change the frame to red. Keep the shot and lighting."
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(ALIAS, MODEL))),
            patch.object(gateway, "loaded_prompter_models", return_value=models),
            patch.object(prompter, "loaded_prompter_models", return_value=models),
            patch.object(prompter, "candidate_evidence", return_value="general"),
            patch.object(prompter, "call_assistant_model", new=AsyncMock(side_effect=[
                ({"content": "", "refused": True}, configured),
                ({"content": "NO_PROMPT"}, specialist),
                ({"content": json.dumps({"prompt": prompt})}, general),
            ])) as write,
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": ALIAS, "messages": [
                {"role": "user", "content": "Make a bicycle photo."},
                {"role": "assistant", "content": f"![{ALIAS}]({IMAGE})"},
                {"role": "user", "content": "--prompter Change its frame to red."},
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([call.args[0] for call in write.await_args_list], [configured, specialist, general])
        self.assertTrue(all(call.args[1] == write.await_args.args[1] for call in write.await_args_list))
        render.assert_awaited_once()
        self.assertEqual(render.await_args.args[0].prompt, prompt)
        self.assertEqual(render.await_args.args[0].data_url, IMAGE)

    def test_prompter_never_switches_after_provider_block_or_explicit_api_pin(self):
        candidate, other = "profile:p:m", "profile:p:other"
        models = [{"candidate": model, "_local": True, "uncensored": True} for model in (candidate, other)]
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True, "prompter_model": candidate}
        data = {"input": "A bicycle in the rain.", "model": ALIAS}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "loaded_prompter_models", return_value=models),
            patch.object(prompter, "loaded_prompter_models", return_value=models),
            patch.object(prompter, "candidate_evidence", return_value="general"),
            patch.object(prompter, "local_assistant_fallback", return_value=None),
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for payload, replies, detail in (
                (data, [{"refused": True}, {"blocked": True}], "El proveedor bloqueó"),
                (data, [{"blocked": True}], "El proveedor bloqueó"),
                ({**data, "llm": candidate}, [{"refused": True}], "El modelo del prompter rechazó"),
                (data, [{"refused": True}, {"refused": True}], "El modelo del prompter rechazó"),
            ):
                with self.subTest(payload=payload, replies=replies), patch.object(
                    prompter, "call_assistant_model", new=AsyncMock(side_effect=[(reply, "writer") for reply in replies]),
                ) as write:
                    response = client.post("/v1/prompter", json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn(detail, response.json()["error"]["message"])
                self.assertEqual([call.args[0] for call in write.await_args_list], [candidate, other][:len(replies)])

    def test_prompter_falls_back_to_local_assistant_after_the_only_loaded_writer_refuses(self):
        qwen, llama = "profile:ragkit:qwen", "llama3.2:3b"
        models = [{"candidate": qwen, "_local": True, "_runtime": ("http", "127.0.0.1", 9001, "", "rag")}]
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True, "prompter_model": "auto"}
        prompt = "A red bicycle leaning on a wet brick wall at dusk."
        for ollama_url, writers, status in (
            ("http://127.0.0.1:11434", [qwen, llama], 200),
            ("http://192.168.1.50:11434", [qwen], 422),
        ):
            with (
                self.subTest(ollama_url=ollama_url),
                patch.object(gateway, "gateway_runtime_config", return_value=config),
                patch.object(prompter, "loaded_prompter_models", return_value=models),
                patch.object(prompter, "candidate_evidence", return_value="general"),
                patch.object(prompter.settings, "assistant_model", llama),
                patch.object(prompter.settings, "ollama_url", ollama_url),
                patch.object(prompter, "call_assistant_model", new=AsyncMock(side_effect=[
                    ({"content": "", "refused": True}, qwen),
                    ({"content": json.dumps({"prompt": prompt})}, llama),
                ])) as write,
                TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
            ):
                response = client.post("/v1/prompter", json={"input": "A bicycle in the rain.", "model": ALIAS})
            self.assertEqual(response.status_code, status, response.text)
            self.assertEqual([call.args[0] for call in write.await_args_list], writers)
            if status == 200:
                self.assertEqual(response.json()["prompt"], prompt)
                self.assertEqual(write.await_args_list[0].args[1], write.await_args_list[1].args[1])

    def test_prompter_recovers_invalid_json_and_edits_the_same_image_once(self):
        candidate = "profile:p:m"
        invalid = "Unstructured first reply that must not reach the renderer."
        prompt = "Change the bicycle frame to red. Keep the background and framing."
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": False, "prompter_model": candidate}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(ALIAS, MODEL))),
            patch.object(gateway, "loaded_prompter_models", return_value=[{"candidate": candidate}]),
            patch.object(prompter, "candidate_evidence", return_value="general"),
            patch.object(prompter, "call_assistant_model", new=AsyncMock(side_effect=[
                ({"content": invalid}, "writer"),
                ({"content": f"PROMPT: {prompt}"}, "writer"),
            ])) as write,
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": ALIAS, "messages": [
                {"role": "user", "content": "Make a bicycle photo."},
                {"role": "assistant", "content": f"![{ALIAS}]({IMAGE})"},
                {"role": "user", "content": "—prompter Change its frame to red."},
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        first, retry = write.await_args_list
        self.assertEqual(first.args[0], candidate)
        self.assertEqual(retry.args[0], candidate)
        self.assertIn("JSON object", first.args[1][0]["content"])
        self.assertIn("PROMPT:", retry.args[1][0]["content"])
        self.assertIn("reference image is attached", retry.args[1][1]["content"])
        self.assertNotIn(invalid, str(retry.args[1]))
        render.assert_awaited_once()
        self.assertEqual(render.await_args.args[0].prompt, prompt)
        self.assertEqual(render.await_args.args[0].data_url, IMAGE)

    def test_prompter_does_not_render_partial_output_or_refusals(self):
        candidate = "profile:p:m"
        config = {**gateway.gateway_runtime_config(), "prompter_model": candidate}
        cases = [
            ([{"content": '{"prompt":"partial"}', "truncated": True}, {"content": "Still not formatted"}], 502),
            ([{"content": "", "refused": True}], 422),
            ([{"content": "I'm sorry, but I can't help with that."}], 422),
            ([{"content": '{"prompt":"I cannot generate that."}'}], 422),
            ([{"content": "Malformed JSON"}, {"content": "NO_PROMPT"}], 422),
            ([{"content": "Malformed JSON"}, {"content": "PROMPT: Partial output", "truncated": True}], 502),
        ]
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(ALIAS, MODEL))),
            patch.object(gateway, "loaded_prompter_models", return_value=[{"candidate": candidate}]),
            patch.object(prompter, "candidate_evidence", return_value="general"),
            patch.object(prompter, "loaded_prompter_models", return_value=[]),
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock()) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for replies, status in cases:
                with self.subTest(status=status, replies=replies):
                    with patch.object(prompter, "call_assistant_model", new=AsyncMock(
                        side_effect=[(reply, "writer") for reply in replies],
                    )) as write:
                        response = client.post("/v1/chat/completions", json={"model": ALIAS, "messages": [
                            {"role": "user", "content": "--prompter Make a photo of a bicycle."},
                        ]})
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertEqual(response.json()["error"]["code"], "prompter_error")
                    self.assertEqual(write.await_count, len(replies))
            render.assert_not_awaited()

    def test_force_enhancement_even_when_disabled_then_render_once_with_attachments(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": False, "prompter_model": "profile:p:m"}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(ALIAS, MODEL))),
            patch.object(gateway, "loaded_prompter_models", return_value=[{"candidate": "profile:p:m"}]),
            patch.object(gateway, "enhance_prompt", new=AsyncMock(return_value={"prompt": "Only change the background."})) as enhance,
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for command in ("--enhance", "--prompter", "—PROMPTER", "--mejora", "—MEJORA"):
                with self.subTest(command=command):
                    response = client.post("/v1/chat/completions", json={"model": ALIAS, "messages": [
                        {"role": "user", "content": "previous turn"},
                        {"role": "assistant", "content": "previous result"},
                        {"role": "user", "content": [
                            {"type": "text", "text": "<attached_files>reference.png</attached_files>"},
                            {"type": "text", "text": f"<context>Notes</context>\n<user_query>{command}\nChange the background.</user_query>"},
                            {"type": "image_url", "image_url": {"url": IMAGE}},
                        ]},
                    ]})
                    self.assertEqual(response.status_code, 200, response.text)
                    enhance.assert_awaited_once_with(
                        user_input="Change the background.", model=ALIAS, llm="profile:p:m",
                        has_reference_image=True, images=[IMAGE],
                    )
                    render.assert_awaited_once()
                    self.assertEqual(render.await_args.args[0].prompt, "Only change the background.")
                    self.assertEqual(render.await_args.args[0].data_url, IMAGE)
                    enhance.reset_mock()
                    render.reset_mock()

    def test_streamed_forced_enhancement_shows_progress_and_written_prompt_mid_conversation(self):
        config = {**gateway.gateway_runtime_config(), "prompter_model": "profile:p:m"}
        written = {"prompt": "Show her full body.", "source_model": "PE heretic"}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(ALIAS, MODEL))),
            patch.object(gateway, "loaded_prompter_models", return_value=[{"candidate": "profile:p:m"}]),
            patch.object(gateway, "enhance_prompt", new=AsyncMock(return_value=written)) as enhance,
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": ALIAS, "stream": True, "messages": [
                {"role": "user", "content": "Make a portrait."},
                {"role": "assistant", "content": f"![{ALIAS}]({IMAGE})"},
                {"role": "user", "content": [
                    {"type": "text", "text": "—prompter show the rest of the girl"},
                    {"type": "image_url", "image_url": {"url": IMAGE}},
                ]},
            ]})
            self.assertEqual(response.status_code, 200, response.text)
            deltas = [
                json.loads(line[6:])["choices"][0]["delta"].get("content", "")
                for line in response.text.splitlines() if line.startswith("data: {")
            ]
            self.assertEqual(deltas[0], gateway.CHAT_PROMPTER_STATUS)
            self.assertEqual(deltas[1], "PE heretic prompt: Show her full body.\n\n")
            self.assertTrue(deltas[2].startswith(f"![{ALIAS}](data:image/png;base64,AAAA"))
            self.assertEqual(enhance.await_args.kwargs["images"], [IMAGE])
            self.assertEqual(render.await_args.args[0].prompt, "Show her full body.")
            self.assertEqual(render.await_args.args[0].data_url, IMAGE)

            enhance.return_value = {"prompt": "Show her full body."}
            response = client.post("/v1/chat/completions", json={"model": ALIAS, "messages": [
                {"role": "user", "content": "--prompter show the rest of the girl"},
            ]})
            self.assertTrue(response.json()["choices"][0]["message"]["content"].startswith(
                "MyDGX prompt: Show her full body.\n\n![",
            ))

    def test_force_enhancement_keeps_continuation_video_and_historical_photos(self):
        alias = scene_continuity.ALIAS
        model = {**MODEL, "task": "video-generation", "model_ref": scene_continuity.BASE_ID,
                 "model_alias": alias, "_scene_continuity": True}
        video = "data:video/mp4;base64,AAAAIGZ0eXA="
        with (
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(alias, model))),
            patch.object(gateway, "enhance_prompt", new=AsyncMock(return_value={"prompt": "The person turns slowly."})) as enhance,
            patch.object(gateway, "scene_continuity_chat_response", new=AsyncMock(return_value=Response())) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": alias, "messages": [
                {"role": "user", "content": [{"type": "image_url", "image_url": {"url": IMAGE}}]},
                {"role": "assistant", "content": f"<video>\n{video}\n</video>"},
                {"role": "user", "content": "--mejora Se gira lentamente."},
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(enhance.await_args.kwargs["has_reference_image"])
        render.assert_awaited_once()
        _, payload, media = render.await_args.args
        self.assertEqual(gateway.chat_image_prompt(payload), ("--mejora Se gira lentamente.", False))
        self.assertEqual(render.await_args.kwargs["prompt_override"], "The person turns slowly.")
        self.assertEqual(media, ((IMAGE,), video))

    def test_raw_no_override_and_invalid_force_never_trigger_unrequested_work(self):
        with (
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(ALIAS, MODEL))),
            patch.object(gateway, "enhance_prompt", new=AsyncMock(side_effect=HTTPException(503, "No writer"))) as enhance,
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            def post(text):
                return client.post("/v1/chat/completions", json={"model": ALIAS, "messages": [
                    {"role": "user", "content": text},
                ]})

            for text, rendered in (
                ("--raw --prompter keep this literal", "--prompter keep this literal"),
                ("--raw ### Task:\nFirst line.\n\nSecond line.", "### Task:\nFirst line.\n\nSecond line."),
                ("--raw Print <user_query>this text</user_query>.", "Print <user_query>this text</user_query>."),
                ("--rawhide horse", "--rawhide horse"),
                ("draw a tree", "draw a tree"),
            ):
                response = post(text)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(render.await_args.args[0].prompt, rendered)
            self.assertEqual(render.await_count, 5)
            enhance.assert_not_awaited()
            for command in ("--enhance", "--prompter", "--raw", "--mejora"):
                self.assertIn("Add a prompt", post(command).text)
            response = post("--prompter render a lake")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["code"], "prompter_error")
            self.assertEqual(render.await_count, 5)
            enhance.assert_awaited_once()

    def test_video_chat_handles_commands_without_a_filter_and_keeps_starting_still(self):
        alias = "comfyui-video:minimax-h3-10eros"
        model = {**MODEL, "task": "video-generation", "model_alias": alias, "model_ref": "minimax-h3-10eros"}
        with (
            patch.object(gateway, "resolve_route", new=AsyncMock(return_value=(alias, model))),
            patch.object(gateway, "enhance_prompt", new=AsyncMock(return_value={"prompt": "The cyclist pedals slowly."})) as enhance,
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA", "content_type": "video/mp4"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for command, instruction in (("--prompter", "The cyclist pedals slowly."), ("--raw", "Slowly.\n\nNo cuts.")):
                response = client.post("/v1/chat/completions", json={"model": alias, "stream": True, "messages": [
                    {"role": "user", "content": [
                        {"type": "text", "text": f"{command} Slowly.\n\nNo cuts."},
                        {"type": "image_url", "image_url": {"url": IMAGE}},
                    ]},
                ]})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn("data:video/mp4;base64,AAAA", response.text)
                self.assertEqual(render.await_args.args[0].prompt, instruction)
                self.assertEqual(render.await_args.args[0].data_url, IMAGE)
            enhance.assert_awaited_once()
            self.assertTrue(enhance.await_args.kwargs["has_reference_image"])
            self.assertEqual(render.await_count, 2)

    def test_older_filters_calling_automatic_endpoint_get_the_original_command_back(self):
        with (
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for command in ("--raw", "--enhance", "--prompter", "--mejora"):
                prompt = f"{command} A bicycle in the rain"
                response = client.post("/v1/prompter", json={"input": prompt, "model": ALIAS})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertFalse(response.json()["enhanced"])
                self.assertEqual(response.json()["prompt"], prompt)
            enhance.assert_not_awaited()


class PromptFilterOverrideTests(unittest.IsolatedAsyncioTestCase):
    async def test_writer_uses_its_active_runtime_port_and_alias(self):
        model = {"id": "m", "engine": "llama.cpp", "task": "chat", "model_ref": "writer", "port": 9001}
        response = httpx.Response(200, request=httpx.Request("POST", "http://127.0.0.1:9002"),
                                  json={"choices": [{"message": {"content": "Ready"}}]})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.return_value = response
        with (
            patch.object(main.db, "rows", return_value=[{"id": "p"}]),
            patch.object(main, "profile_models", return_value=[model]),
            patch.object(main, "runtime_state", return_value=(
                ["p"], {"p": {"m": "shared"}}, {"shared": {"port": 9002, "model_alias": "running-writer"}}, {},
            )),
            patch.object(main.httpx, "AsyncClient", return_value=client),
        ):
            reply, _ = await main.call_assistant_model("profile:p:m", [], tools_enabled=False)
        self.assertEqual(reply["content"], "Ready")
        self.assertEqual(client.post.await_args.args[0], "http://127.0.0.1:9002/v1/chat/completions")
        self.assertEqual(client.post.await_args.kwargs["json"]["model"], "running-writer")

    async def test_writer_provider_flags_refusals_without_forwarding_internal_metadata(self):
        with patch.object(main, "ollama_payload", new=AsyncMock(return_value={
            "message": {"content": "", "refusal": "Declined"}, "done_reason": "stop",
        })):
            reply, _ = await main.call_assistant_model(
                "writer", [{"role": "user", "content": "Rewrite an image prompt."}], tools_enabled=False,
            )
        self.assertTrue(reply["refused"])
        self.assertNotIn("refused", main.assistant_provider_messages([reply], "ollama")[0])

    async def test_openai_connector_keeps_content_filter_separate_from_refusal(self):
        model = {"engine": "openai-compatible", "model_ref": "writer", "endpoint_url": "http://127.0.0.1:9001"}
        request = httpx.Request("POST", model["endpoint_url"] + "/v1/chat/completions")
        for response in (
            httpx.Response(200, request=request, json={"choices": [{"finish_reason": "content_filter"}]}),
            httpx.Response(400, request=request, json={"error": {"code": "content_filter"}}),
        ):
            client = AsyncMock()
            client.__aenter__.return_value = client
            client.post.return_value = response
            with patch.object(main, "assistant_profile_model", return_value=model), patch.object(
                main.httpx, "AsyncClient", return_value=client,
            ):
                reply, _ = await main.call_assistant_model("profile:p:m", [], tools_enabled=False)
            self.assertTrue(reply["blocked"])
            self.assertFalse(reply.get("refused"))
            self.assertNotIn("blocked", main.assistant_provider_messages([reply], "openai")[0])

    async def test_optional_filter_runs_forced_commands_visibly_and_leaves_failures_to_the_gateway(self):
        plugin = load_filter("prompter")
        for enabled in (False, True):
            flt = plugin.Filter()
            flt.valves.enabled = enabled
            for command in ("--raw", "--enhance", "—prompter", "--mejora"):
                text = f"<context>Notes</context>\n<user_query>{command} paint a bicycle</user_query>"
                for reply in (None, {"prompt": "A red bicycle at dusk.", "source_model": "writer"}):
                    with self.subTest(enabled=enabled, command=command, reply=bool(reply)):
                        body = {"model": ALIAS, "messages": [{"role": "user", "content": text}]}
                        metadata: dict = {}
                        with patch.object(plugin.requests, "post") as post:
                            post.return_value.json.return_value = reply
                            result = await flt.inlet(body, __metadata__=metadata)
                        content = result["messages"][0]["content"]
                        if command == "--raw":
                            post.assert_not_called()
                            self.assertEqual(content, text)
                            continue
                        self.assertEqual(post.call_args.kwargs["json"]["input"], "paint a bicycle")
                        if reply:
                            self.assertEqual(content, "--raw A red bicycle at dusk.")
                            self.assertEqual(metadata["mydgx_prompter"]["prompt"], "A red bicycle at dusk.")
                        else:
                            self.assertEqual(content, text)
        continuation = {"model": ALIAS, "messages": [
            {"role": "user", "content": "paint a bicycle"},
            {"role": "assistant", "content": f"![{ALIAS}](/api/v1/files/abc/content)"},
            {"role": "user", "content": "—prompter make it red"},
        ]}
        with patch.object(plugin.requests, "post") as post:
            result = await plugin.Filter().inlet(continuation)
        post.assert_not_called()
        self.assertEqual(result["messages"][-1]["content"], "—prompter make it red")
        other = {"model": "llama3.2:3b", "messages": [{"role": "user", "content": "--prompter paint a bicycle"}]}
        with patch.object(plugin.requests, "post") as post:
            await plugin.Filter().inlet(other)
        post.assert_not_called()


PNG = "data:image/png;base64," + __import__("base64").b64encode(b"\x89PNG\r\n\x1a\n" + bytes(16)).decode()
PE_T2I = "mozophe/Qwen-Image-2.1-PE-MTP-GGUF qwen3.5_9b_qwen_image_2.1_pe_t2i_heretic.mtp.Q4_K_M.gguf"
PE_I2I = "mozophe/Qwen-Image-2.1-PE-MTP-GGUF qwen3.5_9b_qwen_image_2.1_pe_i2i.mtp.Q4_K_M.gguf"


class PrompterWriterTests(unittest.IsolatedAsyncioTestCase):
    def test_qwen_image_pe_only_writes_for_qwen_image_and_never_as_a_general_model(self):
        models = [
            {"candidate": "profile:p:pe", "_evidence": PE_T2I, "uncensored": True, "_local": True},
            {"candidate": "profile:p:pe-edit", "_evidence": PE_I2I, "_local": True},
            {"candidate": "profile:p:writer", "_evidence": "unsloth/Qwen3.5-9B-GGUF", "_local": True},
        ]

        def first(target, dialect):
            return [(m["candidate"], w.id) for m, w in prompter.ranked_loaded_writers(target, models, dialect)]

        self.assertEqual(first("image", "qwen-image")[0], ("profile:p:pe", "qwen-image-pe-t2i"))
        self.assertEqual(first("edit", "qwen-image")[0], ("profile:p:pe-edit", "qwen-image-pe-i2i"))
        self.assertNotIn("profile:p:pe", [candidate for candidate, _ in first("edit", "qwen-image")])
        # Without the i2i PE, the uncensored t2i PE writes Omni edits before any general model.
        del models[1]
        self.assertEqual(first("edit", "qwen-image")[0], ("profile:p:pe", "qwen-image-pe-t2i"))
        self.assertEqual(first("edit", "flux"), [("profile:p:writer", "qwen3.5-9b")])
        blind = prompter.ranked_loaded_writers("edit", models, "qwen-image", fallback=False)
        self.assertEqual([m["candidate"] for m, _ in blind], ["profile:p:writer"])
        for target, dialect, writer in (
            ("image", "flux", "qwen3.5-9b"), ("video", "minimax", "qwen3.5-9b"), ("translation", "", "general"),
        ):
            self.assertEqual(first(target, dialect), [("profile:p:writer", writer)])
        self.assertIsNone(prompter.writer_for_evidence(PE_T2I, "video"))

    async def test_qwen_image_pe_uses_the_official_recipe_and_reads_the_json_answer(self):
        model = {"engine": "llama.cpp", "task": "vision", "model_ref": "pe", "port": 9001}
        answer = '<think>plan {"draft": 1}</think>\n{"rewritten_prompt": "A red bicycle on wet cobbles.", "wh_ratio": "3:2"}'
        response = httpx.Response(200, request=httpx.Request("POST", "http://127.0.0.1:9001"),
                                  json={"choices": [{"finish_reason": "stop", "message": {"content": answer}}]})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.return_value = response
        writer = next(w for w in prompter.PROMPTER_WRITERS if w.id == "qwen-image-pe-i2i")
        with (
            patch.object(prompter, "assistant_profile_model", return_value=model),
            patch.object(prompter, "model_endpoint", return_value="http://127.0.0.1:9001"),
            patch.object(prompter, "qwen_pe_system_prompt", new=AsyncMock(return_value="OFFICIAL")),
            patch.object(prompter.httpx, "AsyncClient", return_value=client),
        ):
            parsed, _ = await prompter._write_with_qwen_pe("profile:p:pe", writer, "make it red", [PNG])
        self.assertEqual((parsed["prompt"], parsed["wh_ratio"]), ("A red bicycle on wet cobbles.", "3:2"))
        body = client.post.await_args.kwargs["json"]
        self.assertEqual(body["messages"][0], {"role": "system", "content": "OFFICIAL"})
        self.assertEqual(body["messages"][1]["content"][0]["image_url"]["url"], PNG)
        self.assertEqual(body["messages"][1]["content"][-1], {"type": "text", "text": "make it red"})
        self.assertEqual((body["temperature"], body["top_k"], body["presence_penalty"]), (1.0, 20, 0.0))
        self.assertTrue(body["chat_template_kwargs"]["enable_thinking"])
        for content, status in (('{"note": "no prompt"}', 502), ("I can't help with that.", 422)):
            client.post.return_value = httpx.Response(200, request=response.request, json={
                "choices": [{"finish_reason": "stop", "message": {"content": content}}]})
            with (
                self.subTest(content=content),
                patch.object(prompter, "assistant_profile_model", return_value=model),
                patch.object(prompter, "model_endpoint", return_value="http://127.0.0.1:9001"),
                patch.object(prompter, "qwen_pe_system_prompt", new=AsyncMock(return_value="OFFICIAL")),
                patch.object(prompter.httpx, "AsyncClient", return_value=client),
                self.assertRaises(HTTPException) as raised,
            ):
                await prompter._write_with_qwen_pe("profile:p:pe", writer, "make it red", [])
            self.assertEqual(raised.exception.status_code, status)
        t2i = next(w for w in prompter.PROMPTER_WRITERS if w.id == "qwen-image-pe-t2i")
        client.post.return_value = response
        with (
            patch.object(prompter, "assistant_profile_model", return_value=model),
            patch.object(prompter, "model_endpoint", return_value="http://127.0.0.1:9001"),
            patch.object(prompter, "qwen_pe_system_prompt", new=AsyncMock(return_value="OFFICIAL")) as system,
            patch.object(prompter.httpx, "AsyncClient", return_value=client),
        ):
            await prompter._write_with_qwen_pe("profile:p:pe", t2i, "make it red", [PNG], "edit")
        system.assert_awaited_once_with("t2i")
        body = client.post.await_args.kwargs["json"]
        text = body["messages"][1]["content"][-1]["text"]
        self.assertTrue(text.startswith("Describe the final picture: the attached image after the change below."))
        self.assertTrue(text.endswith("Change: make it red"))
        self.assertEqual(body["presence_penalty"], 1.5)

    def test_reference_images_accept_only_small_inline_pictures(self):
        fake = "data:image/png;base64," + __import__("base64").b64encode(b"not a png").decode()
        self.assertEqual(prompter.reference_images([PNG, "https://example.com/a.png", fake, 7, "data:image/png;base64,@@"]), [PNG])
        self.assertEqual(len(prompter.reference_images([PNG] * 9)), prompter.PROMPTER_MAX_IMAGES)

    async def test_only_vision_writers_receive_the_reference_images(self):
        reply = ({"content": json.dumps({"prompt": "Paint the frame red."})}, "writer")
        for task, sees in (("vision", True), ("chat", False)):
            with (
                self.subTest(task=task),
                patch.object(prompter, "loaded_prompter_models", return_value=[{"candidate": "profile:p:m", "_task": task}]),
                patch.object(prompter, "assistant_profile_model", return_value={"task": task}),
                patch.object(prompter, "active_comfy_choice", return_value=None),
                patch.object(prompter, "call_assistant_model", new=AsyncMock(return_value=reply)) as write,
            ):
                await prompter.enhance_prompt(user_input="make the frame red", model=ALIAS, images=[PNG], llm="profile:p:m")
            content = write.await_args.args[1][1]["content"]
            self.assertEqual(isinstance(content, list), sees)
            text = content[-1]["text"] if sees else content
            self.assertEqual("cannot see" in text, not sees)

    def test_ollama_writers_get_images_in_their_own_field(self):
        message = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": PNG}}, {"type": "text", "text": "hi"}]}
        converted = main.assistant_provider_messages([message], "ollama")[0]
        self.assertEqual(converted["content"], "hi")
        self.assertEqual(converted["images"], [PNG.partition(",")[2]])
        self.assertEqual(main.assistant_provider_messages([message], "openai")[0]["content"], message["content"])

    async def test_filter_forwards_attached_images_to_the_prompter(self):
        plugin = load_filter("prompter")
        flt = plugin.Filter()
        body = {"model": ALIAS, "messages": [{"role": "user", "content": [
            {"type": "text", "text": "make the frame red"}, {"type": "image_url", "image_url": {"url": PNG}},
            {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
        ]}]}
        reply = type("Reply", (), {"raise_for_status": lambda self: None, "json": lambda self: {"prompt": "Red frame."}})()
        with patch.object(plugin.requests, "post", return_value=reply) as post:
            await flt.inlet(body)
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["images"], [PNG])
        self.assertTrue(sent["has_reference_image"])


class PrompterInstallerTests(unittest.TestCase):
    def test_updating_the_managed_filter_preserves_an_admins_off_switch(self):
        script = (suggestions.CATALOG.parents[2] / "scripts" / "install-openwebui.sh").read_text()
        source = script.split("<<'PY'", 1)[1].split("\nPY\n", 1)[0].strip()
        names = {"json_object", "with_prompter_default_filter", "upsert_managed_filter", "apply_prompter_filter"}
        functions = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name in names]
        scope = {"closing": closing, "sqlite3": sqlite3, "pathlib": pathlib, "json": json, "os": os,
                 "PROMPTER_FILTER_ID": "mydgx-prompter", "PROMPTER_FILTER_VERSION": "test", "print": lambda *_: None}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<openwebui installer>", "exec"), scope)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "webui.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute("""CREATE TABLE function(id TEXT PRIMARY KEY, user_id, name, type, content, meta,
                              valves, is_active, is_global, updated_at, created_at)""")
                apply = scope["apply_prompter_filter"]
                self.assertTrue(apply(path, "http://127.0.0.1:4000/v1", "old code"))
                self.assertEqual(db.execute("SELECT is_active,is_global FROM function").fetchone(), (1, 1))
                db.execute("UPDATE function SET is_active=0,is_global=0,valves=?", (json.dumps({"enabled": False}),))
                db.commit()
                self.assertTrue(apply(path, "http://127.0.0.1:4010/v1", "new code"))
                active, global_, content, raw = db.execute("SELECT is_active,is_global,content,valves FROM function").fetchone()
                self.assertEqual((active, global_, content), (0, 0, "new code"))
                self.assertIs(json.loads(raw)["enabled"], False)
                self.assertEqual(json.loads(raw)["gateway_url"], "http://127.0.0.1:4010/v1")


class StarterSuggestionsTests(unittest.TestCase):
    def test_every_builtin_visual_model_has_localized_starters(self):
        catalog = suggestions.suggestion_catalog()
        for kind in ("image", "video"):
            source = suggestions.CATALOG.parents[1] / "comfyui" / f"{kind}-models.json"
            for item in json.loads(source.read_text())["models"]:
                with self.subTest(model=item["id"]):
                    self.assertIn(item["id"], catalog)
                    starters = suggestions.suggestions_for(item["id"])
                    for locale in suggestions.LOCALES:
                        prompts = starters[locale]
                        self.assertGreaterEqual(len(prompts), 3)
                        self.assertTrue(all(len(item["title"]) == 2 and all(item["title"]) and item["content"] for item in prompts))
        continuation = suggestions.model_suggestion_info({
            **MODEL, "_scene_continuity": True,
            "task": "video-generation", "model_ref": scene_continuity.BASE_ID,
        })
        self.assertIn("Same chat branch", json.dumps(continuation))
        self.assertNotIn("<Picture 2>", json.dumps(continuation))

    def test_gateway_exposes_openwebui_metadata_only_for_managed_models(self):
        normal = {"task": "chat", "model_ref": "text", "name": "Text", "model_alias": "text"}
        choice = main.comfyui_model_choice("image", MODEL_REF)
        route = main.managed_comfyui_choice_model("image", choice, alias=ALIAS)
        routes = {ALIAS: {**route, "_profile_id": "managed-comfyui"}, "text": normal}
        with (
            patch.object(gateway, "loaded_routes", new=AsyncMock(return_value=({"id": "p"}, routes))),
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            listed = {model["id"]: model for model in client.get("/v1/models").json()["data"]}
            detailed = client.get(f"/v1/models/{ALIAS}").json()
            self.assertEqual(listed[ALIAS]["name"], "Qwen-Image 2.1 Uncensored Omni")
            self.assertEqual(listed["text"]["name"], "text")
            self.assertNotIn("info", listed["text"])
            self.assertEqual(listed[ALIAS]["info"], detailed["info"])
            metadata = listed[ALIAS]["info"]["meta"]
            self.assertEqual(metadata["suggestion_prompts"][0]["content"], "--character-sheet")
            self.assertEqual(metadata["i18n"]["es"]["suggestion_prompts"][0]["content"], "--ficha-personaje")

    def test_shared_model_starters_follow_the_gateway_and_keep_custom_translations(self):
        first = suggestions.model_suggestion_info(MODEL)["info"]["meta"]
        second = suggestions.model_suggestion_info({**MODEL, "model_ref": "z-image-turbo"})["info"]["meta"]
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / "data").mkdir()
            with closing(sqlite3.connect(root / "data" / "webui.db")) as db:
                db.executescript("""
                    CREATE TABLE user(id TEXT, role TEXT, created_at INTEGER);
                    CREATE TABLE model(id TEXT PRIMARY KEY, user_id, base_model_id, name, params, meta,
                        is_active, updated_at, created_at);
                    CREATE TABLE access_grant(id TEXT PRIMARY KEY, resource_type, resource_id,
                        principal_type, principal_id, permission, created_at);
                    INSERT INTO user VALUES ('owner', 'admin', 0);
                """)
                def row():
                    name, meta = db.execute("SELECT name, meta FROM model WHERE id=?", (ALIAS,)).fetchone()
                    return name, json.loads(meta)

                self.assertEqual(main.share_openwebui_models({ALIAS: "First"}, root, model_suggestions={ALIAS: first}), [ALIAS])
                self.assertEqual(row()[1]["i18n"], first["i18n"])
                self.assertEqual(main.share_openwebui_models({ALIAS: "First"}, root, model_suggestions={ALIAS: first}), [])
                main.share_openwebui_models({ALIAS: "Second"}, root, model_suggestions={ALIAS: second})
                name, meta = row()
                self.assertEqual(name, "Second")
                self.assertEqual(meta["suggestion_prompts"], second["suggestion_prompts"])
                meta["i18n"]["es"] = {"suggestion_prompts": [], "description": "Personalizado"}
                db.execute("UPDATE model SET meta=? WHERE id=?", (json.dumps(meta), ALIAS))
                db.commit()
                main.share_openwebui_models({ALIAS: "First"}, root, model_suggestions={ALIAS: first})
                name, meta = row()
                self.assertEqual(name, "Second")
                self.assertEqual(meta["suggestion_prompts"], first["suggestion_prompts"])
                self.assertEqual(meta["i18n"]["es"], {"suggestion_prompts": [], "description": "Personalizado"})
                self.assertEqual(db.execute("SELECT resource_id, permission FROM access_grant").fetchall(), [(ALIAS, "read")])

    def test_installer_replaces_global_starters_and_preserves_other_interface_settings(self):
        script = (suggestions.CATALOG.parents[2] / "scripts" / "install-openwebui.sh").read_text()
        source = script.split("<<'PY'", 1)[1].split("\nPY\n", 1)[0].strip()
        names = {"json_object", "with_editable_suggestions", "apply_prompt_suggestions",
                 "localized_prompt_suggestions", "seed_first_run_suggestions"}
        functions = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name in names]
        scope = {"closing": closing, "sqlite3": sqlite3, "pathlib": pathlib, "json": json}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<openwebui installer>", "exec"), scope)
        apply = scope["apply_prompt_suggestions"]
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "webui.db"
            starters = suggestions.suggestions_for("global")
            seed = scope["seed_first_run_suggestions"]
            import_file = path.with_name("config.json")
            seed(path, starters)
            self.assertEqual(json.loads(import_file.read_text()), {
                "ui.prompt_suggestions_i18n": {"es": {"suggestion_prompts": starters["es"]}},
            })
            import_file.write_text('{"import_in_progress": true}')
            seed(path, starters)
            self.assertEqual(json.loads(import_file.read_text()), {"import_in_progress": True})
            self.assertFalse(apply(path, starters))
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE config(key TEXT UNIQUE, value TEXT)")
                db.executemany("INSERT INTO config VALUES (?,?)", [
                    ("ui.prompt_suggestions", json.dumps([{"content": "old"}])),
                    ("ui.default_interface_settings", json.dumps({"params": {"tool_approval_mode": "ask"}})),
                    ("other.config", json.dumps({"keep": True})),
                ])
                db.commit()
                self.assertTrue(apply(path, starters))
                config = {key: json.loads(value) for key, value in db.execute("SELECT key,value FROM config")}
                self.assertEqual(config["ui.prompt_suggestions"], starters["en"])
                self.assertEqual(config["ui.prompt_suggestions_i18n"], {"es": {"suggestion_prompts": starters["es"]}})
                self.assertEqual(config["ui.default_interface_settings"], {
                    "insertSuggestionPrompt": True, "params": {"tool_approval_mode": "ask"},
                })
                self.assertEqual(config["other.config"], {"keep": True})
