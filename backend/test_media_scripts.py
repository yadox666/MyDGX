import asyncio
import base64
import hashlib
import hmac
import json
import os
import pathlib
import secrets
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend import gateway, media_scripts as scripts, qwen_image_continuity, scene_continuity
from backend.main import Database
from backend.test_translate_commands import load_filter


EXAMPLE = """--script Rainy street

--prompt 1 Create a medium shot of the character in a red coat under a streetlight.
--prompt2
Change only the coat to dark blue. Keep the face, framing and lighting.
--prompt3 Start on this still. The character walks slowly toward the camera.
--prompt4 Continue the same shot. The character stops and looks to the left.
"""
PNG = "image/png"
MP4 = "video/mp4"
PHOTO = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="


def signed(key, text, *, owner="user-a", chat="chat-a", turn="turn-1", images=(), offset=0):
    envelope = dict(owner=owner, chat=chat, turn=turn, text=text, time=int(time.time()) + offset,
                    models=sorted(set(scripts.ALIASES.values())),
                    images=[hashlib.sha256(url.encode()).hexdigest() for url in images])
    encoded = base64.urlsafe_b64encode(json.dumps(envelope).encode())
    return encoded.decode() + "." + hmac.new(key, encoded, hashlib.sha256).hexdigest()


class MediaScriptFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Database(str(self.root / "mydgx.db"))
        self.db.initialize()
        self.store = scripts.Store(self.db, self.root / "media-scripts")
        self.store.initialize()
        self.key = secrets.token_bytes(32)
        self.key_path = self.root / scripts.SIGNING_FILE
        self.key_path.parent.mkdir(parents=True)
        self.key_path.touch(mode=0o600)
        self.key_path.write_bytes(self.key)

    def apply(self, text, turn="turn-1", *, owner="user-a", chat="chat-a", refs=(), check=lambda _: None):
        return self.store.apply(owner, chat, turn, scripts.parse(text), refs, check)


class MediaScriptStateTests(MediaScriptFixture, unittest.TestCase):
    def test_exact_example_routes_multiline_and_fails_closed_for_ambiguity(self):
        steps = scripts.plan(list(scripts.parse(EXAMPLE).steps))
        self.assertEqual([step["kind"] for step in steps], ["image", "image", "animate", "continue"])
        self.assertTrue(steps[1]["prompt"].startswith("Change only the coat"))
        for text, error in (
            ("--script", "Start with"),
            ("--script Empty\n--prompt 0 A face", "steps 1"),
            ("--script Gaps\n--prompt2 A face", "missing"),
            ("--script Unclear\n--prompt1 A face\n--prompt2 Continue changing it", "Is step 2"),
            ("--script No source\n--prompt1 Continue the same clip", "preceding video"),
            ("--script Duplicates\n--prompt1 A face\n--prompt 1 A different face", "different number"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(scripts.ScriptError, error):
                scripts.plan(list(scripts.parse(text).steps))
        self.assertEqual(scripts.plan(list(scripts.parse("--script Clip\n--prompt1 Generate a video of rain").steps))[0]["kind"], "video")

    def test_draft_validation_and_route_check_happen_before_any_claim(self):
        script, _ = self.apply("--script Rainy street", refs=((PNG, b"reference"),))
        self.assertEqual(script["status"], "draft")
        self.apply("--prompt2 Something different", "turn-2")
        self.assertIn("missing", self.apply("--script run", "turn-3")[1])
        self.apply("--prompt1 A portrait", "turn-4")
        self.assertIn("Is step 2", self.apply("--script run", "turn-5")[1])
        self.apply("--prompt2 image Something different", "turn-6")
        self.assertIsNone(self.store.claim())

        def unavailable(steps):
            self.assertEqual([step["number"] for step in steps], [1, 2])
            raise scripts.ScriptError("No matching profile")

        self.assertEqual(self.apply("--script run", "turn-7", check=unavailable)[1], "No matching profile")
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.apply("--script run", "turn-8")[0]["status"], "queued")

    def test_deduplicates_turns_and_isolates_users_and_chats(self):
        first, _ = self.apply(EXAMPLE, refs=((PNG, b"reference"),))
        duplicate, _ = self.apply(EXAMPLE, refs=((PNG, b"reference"),))
        self.assertEqual(duplicate["id"], first["id"])
        self.assertEqual(len(list((self.store.directory / first["id"]).iterdir())), 1)
        self.assertEqual((self.store.directory / first["id"] / first["references"][0]).stat().st_mode & 0o777, 0o600)
        self.assertIsNone(self.apply("--script status", owner="user-b")[0])
        self.assertIsNone(self.apply("--script show 1", chat="chat-b")[0])
        self.assertEqual(self.apply("--script cancel", "turn-2")[0]["status"], "paused")
        self.assertIsNone(self.store.claim())

    def test_recover_pause_and_invalidate_only_affected_outputs(self):
        script, _ = self.apply(EXAMPLE)
        ident = self.store.claim()["id"]
        self.assertEqual(ident, script["id"])
        self.store.finish_step(ident, 1, self.store.asset(ident, PNG, b"first"))
        self.store.recover()
        self.assertEqual(self.store.get(ident)["status"], "failed")
        self.apply("--script run 2", "turn-2")
        self.store.claim()
        paused = self.store.finish_step(ident, 2, self.store.asset(ident, PNG, b"second"))
        self.assertEqual(paused["status"], "paused")
        edited, _ = self.apply("--prompt2 Change only the coat to green", "turn-3")
        self.assertEqual(edited["status"], "draft")
        self.assertEqual(set(edited["outputs"]), {"1"})
        self.assertEqual(self.apply("--script retry", "turn-4")[0]["status"], "queued")


class MediaScriptGatewayTests(MediaScriptFixture, unittest.IsolatedAsyncioTestCase):
    async def test_real_filter_envelope_and_gateway_without_calling_selected_model(self):
        plugin = load_filter("media-script")
        owned = AsyncMock(return_value=object())
        gateway_url = "http://127.0.0.1:4000/v1"
        modules = {
            "open_webui.models.chats": SimpleNamespace(Chats=SimpleNamespace(get_chat_by_id_and_user_id=owned)),
            "open_webui.models.config": SimpleNamespace(Config=SimpleNamespace(get=AsyncMock(
                return_value=[gateway_url, "https://example.invalid/v1"],
            ))),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(Path, "home", return_value=self.root),
            patch.object(plugin, "_permitted_models", new=AsyncMock(return_value=list(plugin.RENDER_MODELS))),
            patch.object(gateway, "media_script_store", return_value=self.store),
            patch.object(gateway, "media_script_routes", return_value={}),
            patch.object(gateway, "benchmark_gate_active", return_value=False),
            patch.object(gateway, "resolve_route", new_callable=AsyncMock) as route,
        ):
            body = {"model": "chosen-model", "stream": True, "messages": [
                {"role": "user", "content": "previous conversation"},
                {"role": "assistant", "content": "previous answer"},
                {"role": "user", "content": [{"type": "text", "text": "<attached_files>photo.png</attached_files>\n"},
                                            {"type": "text", "text": EXAMPLE},
                                            {"type": "image_url", "image_url": {"url": PHOTO}}]},
            ], "features": {"web_search": True}, "tools": [{"type": "function"}], "files": ["old file"]}
            meta = {"user_message": {"id": "turn-1"}, "chat_id": "chat-a", "tool_ids": ["custom-tool"]}
            result = await plugin.Filter().inlet(
                body, __user__={"id": "user-a"}, __metadata__=meta, __model__={"owned_by": "openai", "urlIdx": 0},
            )
            owned.assert_awaited_once_with("chat-a", "user-a")
            self.assertTrue(meta["mydgx_media_script"])
            self.assertFalse(meta["include_file_context"])
            self.assertEqual(meta["params"]["function_calling"], "native")
            self.assertNotIn("tool_ids", meta)
            self.assertNotIn("features", result)
            self.assertEqual(result["tools"], [])
            client = TestClient(gateway.app, base_url=gateway_url.removesuffix("/v1"), client=("127.0.0.1", 50000))
            response = client.post("/v1/chat/completions", json=result)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("queued, 0/4 rendered", response.text)
            self.assertTrue(response.text.endswith("data: [DONE]\n\n"))
            script, _ = self.apply("--script status")
            self.assertEqual(len(script["references"]), 1)
            self.assertTrue(script["steps"][1]["prompt"].startswith("Change only"))
            route.assert_not_awaited()

            external_model = {"owned_by": "openai", "urlIdx": 1}
            with self.assertRaisesRegex(ValueError, "local MyDGX gateway"):
                await plugin.Filter().inlet({"messages": [{"role": "user", "content": EXAMPLE}]}, __model__=external_model)
            owned.return_value = None
            with self.assertRaisesRegex(ValueError, "saved chat"):
                await plugin.Filter().inlet({"messages": [{"role": "user", "content": EXAMPLE}]},
                                            __user__={"id": "user-a"}, __metadata__=meta,
                                            __model__={"owned_by": "openai", "urlIdx": 0})

    async def test_preview_access_and_standalone_continuity_are_separate(self):
        queued, _ = self.apply(EXAMPLE)
        self.store.claim()
        ident = queued["id"]
        self.store.finish_step(ident, 1, self.store.asset(ident, PNG, b"still"))
        self.store.finish_step(ident, 2, self.store.asset(ident, PNG, b"edit"))
        self.store.finish_step(ident, 3, self.store.asset(ident, MP4, b"video"))
        with (
            patch.object(Path, "home", return_value=self.root),
            patch.object(gateway, "media_script_store", return_value=self.store),
            patch.object(gateway, "benchmark_gate_active", return_value=False),
        ):
            client = TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000))

            def preview(number, **identity):
                command = scripts.SIGNED_PREFIX + signed(self.key, f"--script show {number}", **identity)
                response = client.post("/v1/chat/completions", json={
                    "model": "chosen-model", "messages": [{"role": "user", "content": command}],
                })
                return response.json()["choices"][0]["message"]["content"]

            img, clip = preview(1), preview(3)
            self.assertIn("![Media script step 1](data:image/png;base64,c3RpbGw=)", img)
            self.assertIn("<video>\ndata:video/mp4;base64,dmlkZW8=\n</video>", clip)
            self.assertEqual(preview(1, owner="user-b"), "That step has no saved result yet.")
            self.assertEqual(preview(3, chat="chat-b"), "That step has no saved result yet.")
            self.assertEqual(scene_continuity.chat_media([
                {"role": "user", "content": [{"type": "text", "text": EXAMPLE},
                                             {"type": "image_url", "image_url": {"url": PHOTO}}]},
                {"role": "assistant", "content": clip},
                {"role": "user", "content": "Continue my standalone clip"},
            ]), ((), ""))

    async def test_ignores_forged_stale_and_modified_attachment_envelopes(self):
        for token, images in (
            (signed(secrets.token_bytes(32), EXAMPLE), []),
            (signed(self.key, EXAMPLE, offset=-121), []),
            (signed(self.key, EXAMPLE, images=[PHOTO]), []),
        ):
            with self.subTest(images=images), self.assertRaisesRegex(scripts.ScriptError, "not be verified"):
                scripts.read_signed(token, images, self.key)
        self.assertIsNone(self.store.claim())

    async def test_worker_saves_before_advancing_and_resumes_with_correct_render_inputs(self):
        routes = {
            scripts.ALIASES["image"]: {"_profile_id": "managed-comfyui", "model_ref": qwen_image_continuity.MODEL_ID,
                                      "comfyui": {"image_workflow": qwen_image_continuity.EDIT_WORKFLOW}},
            scripts.ALIASES["animate"]: {"_profile_id": "managed-comfyui", "comfyui": {"image_workflow": "i2v.json"}},
            scripts.ALIASES["continue"]: {"_profile_id": "managed-comfyui", "_scene_continuity": True,
                                         "comfyui": {"workflow": "scene.json"}},
        }
        refs = ((PNG, b"photo one"), (PNG, b"photo two"), (PNG, b"photo three"))
        script, _ = self.apply(EXAMPLE, refs=refs)
        ident = script["id"]

        def result(mime, content):
            return {"content_type": mime, "data_base64": base64.b64encode(content).decode()}

        async def run_until_stored(status):
            async def wait_for_status():
                while self.store.get(ident)["status"] != status:
                    await asyncio.sleep(.01)

            worker = asyncio.create_task(gateway.media_script_worker(self.store))
            try:
                await asyncio.wait_for(wait_for_status(), timeout=5)
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker

        with (
            patch.object(Path, "home", return_value=self.root),
            patch.object(gateway, "db", self.db),
            patch.object(gateway, "active_routes", return_value=({}, routes)),
            patch.object(gateway, "comfyui_generation_override", return_value=None),
            patch.object(gateway, "benchmark_gate_active", return_value=False),
            patch.object(gateway, "mark_gateway_inference"),
            patch.object(gateway.scene_continuity, "prepare_overlap", return_value=b"tail") as overlap,
            patch.object(gateway, "execute_managed_comfyui", new=AsyncMock(side_effect=[
                result(PNG, b"red coat"), result(PNG, b"blue coat"), RuntimeError("private renderer failure"),
                result(MP4, b"first clip"), result(MP4, b"second clip"),
            ])) as render,
        ):
            with self.assertRaisesRegex(scripts.ScriptError, "not available to your Open WebUI account"):
                gateway.media_script_routes(script["steps"], allowed=[scripts.ALIASES["image"]])
            await run_until_stored("failed")
            failed = self.store.get(ident)
            self.assertEqual(set(failed["outputs"]), {"1", "2"})
            self.assertNotIn("private renderer failure", failed["error"])
            self.apply("--script retry", "turn-2", check=gateway.media_script_routes)
            await run_until_stored("complete")
            self.assertEqual(set(self.store.get(ident)["outputs"]), {"1", "2", "3", "4"})
            first, edit, failed_try, retry, continuation = render.await_args_list
            self.assertEqual(first.kwargs["image"], refs[0])
            self.assertEqual(first.kwargs["extra_images"], refs[1:])
            self.assertEqual(edit.kwargs["image"], (PNG, b"red coat"))
            self.assertEqual(failed_try.kwargs["image"], (PNG, b"blue coat"))
            self.assertEqual(retry, failed_try)
            self.assertEqual(continuation.kwargs["scene_inputs"], scene_continuity.SceneInputs(refs, b"tail"))
            overlap.assert_called_once_with(MP4, b"first clip")
            self.assertTrue(all(call.kwargs["persist_output"] is False for call in render.await_args_list))


class MediaScriptInstallerTests(unittest.TestCase):
    def test_installs_global_filter_and_keeps_signing_file_on_reinstall(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "scripts/install-openwebui.sh").read_text()
        helpers = source[source.index("def upsert_managed_filter("):source.index("def apply_prompter_filter(")]
        namespace = dict(sqlite3=sqlite3, os=os, pathlib=pathlib, secrets=secrets, json=json,
                         SIGNING_FILE=scripts.SIGNING_FILE, closing=closing)
        exec(helpers, namespace)
        with tempfile.TemporaryDirectory() as directory, patch.object(Path, "home", return_value=Path(directory)):
            database = Path(directory) / "webui.db"
            with closing(sqlite3.connect(database)) as conn:
                conn.execute("""CREATE TABLE function(id TEXT PRIMARY KEY, user_id, name, type, content, meta,
                                valves, is_active, is_global, updated_at, created_at)""")
            plugin = (root / "config/openwebui/mydgx-media-script-filter.py").read_text()
            install = namespace["apply_media_script_filter"]
            install(database, "http://127.0.0.1:4000/v1", plugin)
            key = Path(directory) / scripts.SIGNING_FILE
            old = key.read_bytes()
            self.assertEqual(len(old), 32)
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            install(database, "http://127.0.0.1:4000/v1", plugin)
            self.assertEqual(key.read_bytes(), old)
            with closing(sqlite3.connect(database)) as conn:
                self.assertEqual(conn.execute("SELECT id,is_active,is_global FROM function").fetchall(),
                                 [("mydgx-media-script", 1, 1)])
