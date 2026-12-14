import ast
import importlib.util
import json
import pathlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import gateway, prompter


ROOT = Path(__file__).resolve().parents[1]
IMAGE_MODEL = "comfyui-image:qwen-image-uncensored"
CANDIDATE = "profile:writer:qwen"


def load_filter(name):
    source = ROOT / "config" / "openwebui" / f"mydgx-{name}-filter.py"
    spec = importlib.util.spec_from_file_location(name, source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TranslationGatewayTests(unittest.TestCase):
    def test_prompter_leaves_translation_commands_unchanged_when_enhancement_is_enabled(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for command in ("--traduce She says hello", "/translate Hola", "—TRADUCE\nHello"):
                response = client.post("/v1/prompter", json={"input": command, "model": IMAGE_MODEL})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIs(response.json()["enhanced"], False)
                self.assertEqual(response.json()["prompt"], command)
            enhance.assert_not_awaited()

    def test_explicit_commands_return_only_translation_without_resolving_selected_model(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": False, "prompter_model": CANDIDATE}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "loaded_prompter_models", return_value=[{"candidate": CANDIDATE}]),
            patch.object(gateway, "resolve_route", new_callable=AsyncMock) as route,
            patch.object(prompter, "call_assistant_model", new_callable=AsyncMock) as writer,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            system_prompts = set()
            for alias, command, text, translated, stream in (
                (IMAGE_MODEL, "--traduce", "She says hello", "Ella dice hola", True),
                (IMAGE_MODEL, "--translate", "She says hello", "Ella dice hola", True),
                ("some-chat-model", "--traduce", "Hola\n\n¿Qué tal?", "Hello\n\nHow are you?", False),
                ("some-chat-model", "--translate", "Hola\n\n¿Qué tal?", "Hello\n\nHow are you?", False),
                ("some-chat-model", "/translate", "Hola\n\n¿Qué tal?", "Hello\n\nHow are you?", False),
                ("comfyui-video:minimax-h3-continue", "—TRADUCE", "Please sit", "Siéntate", False),
            ):
                with self.subTest(alias=alias, command=command, text=text):
                    writer.return_value = ({"content": f"<think>not shown</think>{translated}"}, CANDIDATE)
                    result = client.post("/v1/chat/completions", json={
                        "model": alias, "stream": stream,
                        "messages": [
                            {"role": "system", "content": "unrelated system message"},
                            {"role": "user", "content": "unrelated prior question"},
                            {"role": "assistant", "content": "unrelated prior answer"},
                            {"role": "user", "content": [
                                {"type": "text", "text": f"{command}\n{text}"},
                                {"type": "image_url", "image_url": {"url": "unrelated image"}},
                            ]},
                        ],
                        "tools": [{"type": "function"}],
                    })
                    self.assertEqual(result.status_code, 200, result.text)
                    if stream:
                        chunk = json.loads(result.text.splitlines()[0][len("data: "):])
                        self.assertEqual(chunk["choices"][0]["delta"]["content"], translated)
                        self.assertTrue(result.text.endswith("data: [DONE]\n\n"))
                    else:
                        self.assertEqual(result.json()["choices"][0]["message"]["content"], translated)
                    selected, messages = writer.await_args.args
                    self.assertEqual(selected, CANDIDATE)
                    self.assertEqual(len(messages), 2)
                    system_prompts.add(messages[0]["content"])
                    self.assertEqual(messages[1], {"role": "user", "content": text})
                    self.assertFalse(writer.await_args.kwargs["tools_enabled"])
            self.assertEqual(len(system_prompts), 1)
            instruction = system_prompts.pop()
            self.assertIn("Detect the source language", instruction)
            self.assertIn("If it is Spanish, translate it into English.", instruction)
            self.assertIn("If it is English, translate it into Spanish.", instruction)
            route.assert_not_awaited()

    def test_empty_oversize_and_failed_translation_never_dispatch_to_selected_model(self):
        with (
            patch.object(gateway, "resolve_route", new_callable=AsyncMock) as route,
            patch.object(gateway, "translate_with_prompter", new=AsyncMock(
                side_effect=HTTPException(503, "No translation model is available"),
            )) as writer,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for text, status in (
                ("/traduce", 200), ("--translate", 200),
                ("--translate " + "x" * (prompter.PROMPTER_MAX_INPUT_CHARS + 1), 400),
                ("--translate Hola", 503),
            ):
                response = client.post("/v1/chat/completions", json={
                    "model": IMAGE_MODEL, "messages": [{"role": "user", "content": text}],
                })
                self.assertEqual(response.status_code, status, response.text)
                if status == 200:
                    self.assertIn("Add English or Spanish text", response.json()["choices"][0]["message"]["content"])
            writer.assert_awaited_once()
            route.assert_not_awaited()

    def test_only_a_command_at_the_start_of_the_current_user_turn_is_intercepted(self):
        for messages in (
            [{"role": "user", "content": "Explain --traduce in English."}],
            [{"role": "user", "content": "--translate-file test"}],
            [{"role": "user", "content": "--traduce hello"}, {"role": "user", "content": "generate an image"}],
            [{"role": "user", "content": "--traduce hello"}, {"role": "tool", "content": "a result"}],
            [{"role": "user", "content": "### Task:\n--traduce hello"}],
        ):
            self.assertIsNone(gateway.chat_translation_command({"messages": messages}))


class PrompterTranslationTests(unittest.IsolatedAsyncioTestCase):
    async def test_auto_retries_with_the_prompter_fallback_instead_of_returning_partial_text(self):
        primary = (CANDIDATE, prompter.GENERAL_WRITER)
        with (
            patch.object(prompter, "resolve_prompter_candidate", new=AsyncMock(return_value=primary)),
            patch.object(prompter, "assistant_fallback_candidate", return_value="llama"),
            patch.object(prompter, "call_assistant_model", new=AsyncMock(side_effect=[
                ({"content": "Partial translation", "truncated": True}, CANDIDATE),
                ({"content": "Hello"}, "llama"),
            ])) as writer,
        ):
            self.assertEqual(await prompter.translate_with_prompter("Hola"), "Hello")
            self.assertEqual([call.args[0] for call in writer.await_args_list], [CANDIDATE, "llama"])
            self.assertTrue(all(call.kwargs["tools_enabled"] is False for call in writer.await_args_list))


class OpenWebUITranslationFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_enhance_prompt_skips_commands_without_the_translation_filter_or_metadata(self):
        enhancer = load_filter("prompter")
        self.assertEqual(enhancer._TRANSLATION_PREFIX.pattern, prompter.TRANSLATION_PREFIX.pattern)
        emit = AsyncMock()
        with patch.object(enhancer.requests, "post") as post:
            for content in (
                "--traduce She says hello",
                "/translate",
                [{"type": "text", "text": "<attached_files>notes</attached_files>\n—translate\nHola"}],
            ):
                body = {"model": IMAGE_MODEL, "messages": [{"role": "user", "content": content}]}
                result = await enhancer.Filter().inlet(body, __event_emitter__=emit)
                self.assertIs(result, body)
                self.assertEqual(result["messages"][-1]["content"], content)
            post.assert_not_called()
            emit.assert_not_awaited()

    async def test_translation_takes_precedence_over_enhancement_and_uploads(self):
        translator = load_filter("translate")
        scene_upload = load_filter("scene-upload")
        enhancer = load_filter("prompter")
        self.assertEqual(translator.TRANSLATION_PREFIX.pattern, prompter.TRANSLATION_PREFIX.pattern)
        self.assertLess(translator.Filter().valves.priority, scene_upload.Filter().valves.priority)
        files = [{"id": "untouched", "name": "clip.mp4"}]
        metadata = {"user_message": {"files": files}, "files": files}
        body = {
            "model": IMAGE_MODEL,
            "messages": [{"role": "user", "content": "old"}, {"role": "user", "content": "--traduce She says hello"}],
            "files": files,
            "features": {"image_generation": True, "web_search": True},
            "tool_ids": ["other-tool"],
        }
        with (
            patch.object(translator, "_uses_local_gateway", new=AsyncMock(return_value=True)),
            patch.object(scene_upload, "_owned_frame", new_callable=AsyncMock) as frame,
            patch.object(enhancer.requests, "post") as enhance,
        ):
            safe = await translator.Filter().inlet(body, __metadata__=metadata)
            self.assertEqual(safe, {
                "model": IMAGE_MODEL, "messages": [{"role": "user", "content": "--traduce She says hello"}],
            })
            self.assertEqual(metadata["user_message"]["files"], files)
            self.assertIs(await scene_upload.Filter().inlet(safe, __metadata__=metadata), safe)
            self.assertIs(await enhancer.Filter().inlet(safe, __metadata__=metadata), safe)
            enhance.assert_not_called()
            frame.assert_not_awaited()

    async def test_other_providers_do_not_receive_commands_and_ordinary_messages_are_unchanged(self):
        translator = load_filter("translate")
        with patch.object(translator, "_uses_local_gateway", new=AsyncMock(return_value=False)) as local:
            normal = {"messages": [{"role": "user", "content": "normal question"}]}
            self.assertIs(await translator.Filter().inlet(normal), normal)
            local.assert_not_awaited()
            with self.assertRaisesRegex(ValueError, "connected to the MyDGX gateway"):
                await translator.Filter().inlet({"messages": [{"role": "user", "content": "--translate Hola"}]})

    def test_installer_registers_translation_as_an_active_global_filter(self):
        script = (ROOT / "scripts" / "install-openwebui.sh").read_text().split("<<'PY'", 1)[1].split("\nPY\n", 1)[0].strip()
        names = {"upsert_managed_filter", "apply_translate_filter"}
        functions = [node for node in ast.parse(script).body if isinstance(node, ast.FunctionDef) and node.name in names]
        scope = {"closing": closing, "sqlite3": sqlite3, "pathlib": pathlib, "json": json}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<openwebui installer>", "exec"), scope)
        with tempfile.TemporaryDirectory() as name, closing(sqlite3.connect(Path(name) / "webui.db")) as db:
            db.execute("CREATE TABLE function (id TEXT PRIMARY KEY, user_id, name, type, content, "
                       "meta, valves, is_active, is_global, updated_at, created_at)")
            apply = scope["apply_translate_filter"]
            path = Path(name) / "webui.db"
            self.assertTrue(apply(path, "http://127.0.0.1:4000/v1", "first"))
            self.assertTrue(apply(path, "http://127.0.0.1:4000/v1", "updated"))
            self.assertEqual(db.execute("SELECT id, content, is_active, is_global FROM function").fetchall(),
                             [("mydgx-translate", "updated", 1, 1)])
