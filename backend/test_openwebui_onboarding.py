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
                        has_reference_image=True,
                    )
                    render.assert_awaited_once()
                    self.assertEqual(render.await_args.args[0].prompt, "Only change the background.")
                    self.assertEqual(render.await_args.args[0].data_url, IMAGE)
                    enhance.reset_mock()
                    render.reset_mock()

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

    async def test_optional_filter_does_not_consume_or_rewrite_explicit_commands(self):
        plugin = load_filter("prompter")
        for enabled in (False, True):
            flt = plugin.Filter()
            flt.valves.enabled = enabled
            for command in ("--raw", "--enhance", "--prompter", "--mejora"):
                text = f"<context>Notes</context>\n<user_query>{command} paint a bicycle</user_query>"
                body = {"model": ALIAS, "messages": [{"role": "user", "content": text}]}
                with patch.object(plugin.requests, "post") as post:
                    result = await flt.inlet(body)
                    post.assert_not_called()
                    self.assertEqual(result["messages"][0]["content"], text)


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
            self.assertEqual(metadata["suggestion_prompts"][0]["title"][0], "Character reference")
            self.assertEqual(metadata["i18n"]["es"]["suggestion_prompts"][0]["title"][0], "Ficha de personaje")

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
