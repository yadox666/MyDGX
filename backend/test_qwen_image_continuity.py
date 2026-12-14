import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import gateway, main, qwen_image_continuity as qwen
from backend.test_translate_commands import load_filter


MODEL = {
    "id": qwen.MODEL_ID, "name": "Qwen Omni", "model_ref": qwen.MODEL_ID,
    "model_alias": qwen.ALIAS, "task": "image-generation", "engine": "comfyui",
    "api_protocol": "comfyui",
    "comfyui": {"workflow": "qwen-image-2.1-uncensored-turbo-api.json", "image_workflow": qwen.EDIT_WORKFLOW},
}
FIRST, SECOND, THIRD = ("data:image/png;base64," + token for token in ("AAAA", "AAAAAA==", "AAABAA=="))


def user(text, *urls):
    return {"role": "user", "content": [
        {"type": "text", "text": text},
        *[{"type": "image_url", "image_url": {"url": url}} for url in urls],
    ]}


def assistant(url, label=qwen.ALIAS):
    return {"role": "assistant", "content": f"MyDGX prompt: example\n\n![{label}]({url})"}


def gateway_client():
    return TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000))


class QwenChatTests(unittest.TestCase):
    def test_multiple_refs_then_reuse_the_actual_edit_and_respect_the_branch(self):
        requests = AsyncMock(side_effect=[
            {"data_base64": next_url.split(",")[1]} for next_url in (SECOND, THIRD, FIRST, FIRST)
        ])
        generic = {**MODEL, "model_alias": "comfyui-image"}
        routes = ({"id": "managed-comfyui"}, {qwen.ALIAS: MODEL, "comfyui-image": generic})
        with (
            patch.object(gateway, "loaded_routes", new=AsyncMock(return_value=routes)),
            patch.object(gateway, "execute_multimodal_request", new=requests),
            gateway_client() as client,
        ):
            start = [user("Create a portrait", FIRST, SECOND, THIRD)]
            initial = client.post("/v1/chat/completions", json={"model": "comfyui-image", "messages": start})
            self.assertEqual(initial.status_code, 200)
            image = initial.json()["choices"][0]["message"]
            self.assertEqual(image["content"], f"![{qwen.ALIAS}]({SECOND})")
            branch = [*start, image, user("Change the jacket")]
            edit = client.post("/v1/chat/completions", json={"model": qwen.ALIAS, "messages": branch})
            updated = edit.json()["choices"][0]["message"]
            retry = client.post("/v1/chat/completions", json={"model": qwen.ALIAS, "messages": branch})
            self.assertEqual(retry.status_code, 200)
            follow = [*branch, updated, user("Change the background")]
            self.assertEqual(client.post("/v1/chat/completions", json={"model": qwen.ALIAS, "messages": follow}).status_code, 200)
        one, two, three, four = requests.await_args_list
        self.assertEqual(one.args[0].data_url, FIRST)
        self.assertEqual(one.kwargs["extra_reference_urls"], (SECOND, THIRD))
        self.assertEqual([call.args[0].data_url for call in (two, three, four)], [SECOND, SECOND, THIRD])
        self.assertNotIn("extra_reference_urls", four.kwargs)

    def test_old_output_survives_history_compaction_but_other_models_and_users_are_not_sources(self):
        url = "data:image/png;base64," + "A" * 1_100_000
        messages = [
            user("create", FIRST),
            assistant(url),
            user("a quoted image"),
            {**assistant(THIRD), "role": "user"},
            assistant(FIRST, "comfyui-image"),
            user("--raw change the lighting"),
        ]
        config = {**gateway.gateway_runtime_config(), "max_request_mb": 1}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "loaded_routes", new=AsyncMock(return_value=({}, {qwen.ALIAS: MODEL}))),
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as call,
            gateway_client() as client,
        ):
            edited = client.post("/v1/chat/completions", json={"model": qwen.ALIAS, "messages": messages})
            self.assertEqual(edited.status_code, 200)
            self.assertEqual(call.await_args.args[0].data_url, url)
            self.assertEqual(call.await_args.args[0].prompt, "change the lighting")
            fresh = client.post("/v1/chat/completions", json={
                "model": qwen.ALIAS, "messages": [assistant(FIRST, "comfyui-image"), user("new scene")],
            })
            self.assertEqual(fresh.status_code, 200)
            self.assertEqual(call.await_args.args[0].data_url, "")

    def test_explicit_uploads_win_and_more_than_three_are_rejected(self):
        with (
            patch.object(gateway, "execute_multimodal_request", new=AsyncMock(return_value={"data_base64": "AAAA"})) as call,
            patch.object(gateway, "loaded_routes", new=AsyncMock(return_value=({}, {qwen.ALIAS: MODEL}))),
            gateway_client() as client,
        ):
            for urls, status in [((FIRST, SECOND), 200), ((FIRST, SECOND, THIRD, FIRST), 400)]:
                reply = client.post("/v1/chat/completions", json={
                    "model": qwen.ALIAS, "messages": [user("initial"), assistant(THIRD), user("edit", *urls)],
                })
                self.assertEqual(reply.status_code, status)
        self.assertEqual(call.await_count, 1)
        self.assertEqual(call.await_args.args[0].data_url, FIRST)
        self.assertEqual(call.await_args.kwargs["extra_reference_urls"], (SECOND,))

    def test_unavailable_previous_image_never_falls_back_to_an_older_image_or_text_to_image(self):
        stored = f"/api/v1/files/{uuid4()}/content"
        with (
            patch.object(gateway, "execute_multimodal_request", new_callable=AsyncMock) as render,
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            patch.object(gateway, "loaded_routes", new=AsyncMock(return_value=({}, {qwen.ALIAS: MODEL}))),
            gateway_client() as client,
        ):
            for url in (stored, "https://example.invalid/reference.png"):
                response = client.post("/v1/chat/completions", json={
                    "model": qwen.ALIAS,
                    "messages": [user("create"), assistant(FIRST), user("edit"), assistant(url), user("--enhance change coat")],
                })
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(response.json()["error"]["code"], "reference_image_unavailable")
            render.assert_not_awaited()
            enhance.assert_not_awaited()


class QwenSavedImageFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_openwebui_output_reaches_qwen_as_the_primary_edit_reference(self):
        plugin = load_filter("scene-upload")
        file_id = str(uuid4())
        old = assistant(FIRST)
        stored = assistant(f"/api/v1/files/{file_id}/content")
        # Open WebUI can replay the stored result as an assistant text part.
        stored["content"] = [{"type": "text", "text": stored["content"]}]
        follow = user("--raw Change only the coat.")
        qwen_url = "http://127.0.0.1:4000/v1"
        config = SimpleNamespace(get=AsyncMock(return_value=[qwen_url, "https://example.invalid/v1"]))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "approved.png"
            approved = b"\x89PNG\r\n\x1a\n" + b"approved reference"
            path.write_bytes(approved)
            owned = AsyncMock(return_value=SimpleNamespace(path=str(path), filename=path.name))
            modules = {
                "open_webui.models.config": SimpleNamespace(Config=config),
                "open_webui.models.files": SimpleNamespace(Files=SimpleNamespace(get_file_by_id_and_user_id=owned)),
                "open_webui.config": SimpleNamespace(UPLOAD_DIR=root),
            }
            with patch.dict(sys.modules, modules):
                flt = plugin.Filter()
                body = {"model": qwen.ALIAS, "messages": [user("create"), old, user("edit"), stored, follow]}
                meta = {}
                await flt.inlet(body, __user__={"id": "owner"}, __metadata__=meta, __model__={"urlIdx": 1})
                owned.assert_not_awaited()
                await flt.inlet(body, __user__={"id": "owner"}, __metadata__=meta, __model__={"urlIdx": 0})
                owned.assert_awaited_once_with(file_id, "owner")

            expected = f"data:image/png;base64,{base64.b64encode(approved).decode()}"
            self.assertEqual(qwen.previous_image(body["messages"]), expected)
            self.assertEqual(body["messages"][-1], user("--raw Change only the coat."))
            self.assertEqual(body["messages"][1], assistant(FIRST))
            with (
                patch.object(gateway, "loaded_routes", new=AsyncMock(return_value=({}, {qwen.ALIAS: MODEL}))),
                patch.object(gateway, "execute_multimodal_request",
                             new=AsyncMock(return_value={"data_base64": "AAAA"})) as render,
                gateway_client() as client,
            ):
                response = client.post("/v1/chat/completions", json=body)
                self.assertEqual(response.status_code, 200, response.text)
                render.assert_awaited_once()
                self.assertEqual(render.await_args.args[0].data_url, expected)
                self.assertEqual(render.await_args.args[0].prompt, "Change only the coat.")

    async def test_saved_image_requires_ownership_and_never_resolves_external_or_overridden_sources(self):
        plugin = load_filter("scene-upload")
        file_id = str(uuid4())
        local = f"/api/v1/files/{file_id}/content"
        owned = AsyncMock(return_value=None)
        with (
            patch.object(plugin, "_owned_saved_image", new=owned),
            patch.object(plugin, "_uses_local_gateway", new=AsyncMock(return_value=True)),
        ):
            flt = plugin.Filter()
            for url, turn, reads in (
                ("https://example.invalid" + local, user("edit"), 0),
                (local, user("edit", SECOND), 0),
                (local, user("edit"), 1),
            ):
                stored = assistant(url)
                body = {"model": qwen.ALIAS, "messages": [user("create"), assistant(FIRST), stored, turn]}
                await flt.inlet(body, __user__={"id": "another-user"}, __metadata__={}, __model__={"urlIdx": 0})
                self.assertEqual(owned.await_count, reads)
                self.assertEqual(qwen.previous_image(body["messages"]), url)
            owned.assert_awaited_once_with(file_id, "another-user")


class QwenWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_graph_binds_all_uploaded_inputs_in_order_and_cleans_up(self):
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.return_value = Mock(json=Mock(return_value={"prompt_id": "test-prompt-id"}))
        output = {"filename": "test.png"}
        client.get.return_value = Mock(json=Mock(return_value={"test-prompt-id": {
            "outputs": {"12": {"images": [output]}},
        }}))
        records = [{"filename": f"ref{i}.png", "type": "input"} for i in range(3)]
        uploads = AsyncMock(side_effect=[(record["filename"], record) for record in records])
        with (
            patch.object(main, "active_model_by_alias", return_value=MODEL),
            patch.object(main.httpx, "AsyncClient", return_value=client),
            patch.object(main, "upload_comfyui_input", new=uploads),
            patch.object(main, "fetch_comfyui_view", new=AsyncMock(return_value=(b"render", "image/png"))),
            patch.object(main, "delete_managed_comfyui_output") as cleanup,
        ):
            await main.execute_multimodal_request(
                main.MultimodalRunRequest(task="image-generation", model=qwen.ALIAS, prompt="edit", data_url=FIRST),
                persist_output=False, extra_reference_urls=(SECOND, THIRD),
            )
        graph = client.post.await_args_list[0].kwargs["json"]["prompt"]
        encoder = graph["8"]["inputs"]
        self.assertEqual(
            [graph[encoder[f"images.image_{i}"][0]]["inputs"]["image"] for i in range(1, 4)],
            [record["filename"] for record in records],
        )
        self.assertEqual([call.args[2] for call in uploads.await_args_list],
                         [base64.b64decode(url.split(",")[1]) for url in (FIRST, SECOND, THIRD)])
        self.assertEqual([call.args[0] for call in cleanup.call_args_list], [output, *records])

    async def test_text_to_image_profile_cannot_receive_extra_references(self):
        with patch.object(main, "active_model_by_alias", return_value={**MODEL, "model_ref": "z-image-turbo"}):
            with self.assertRaises(HTTPException) as error:
                await main.execute_multimodal_request(
                    main.MultimodalRunRequest(task="image-generation", model=qwen.ALIAS, data_url=FIRST),
                    extra_reference_urls=(SECOND,),
                )
        self.assertEqual(error.exception.status_code, 400)

    async def test_enhancer_treats_the_follow_up_as_an_edit(self):
        module = load_filter("prompter")
        for alias, metadata in (
            (qwen.ALIAS, {}),
            ("comfyui-image", {"openai": {"capabilities": {"video_reference_frame": True}}}),
        ):
            body = {"model": alias, "messages": [user("generate"), assistant(FIRST), user("change the jacket")]}
            with patch.object(module.requests, "post", return_value=Mock(json=lambda: {"prompt": "new prompt"})) as post:
                edited = await module.Filter().inlet(body, __model__=metadata)
            self.assertTrue(post.call_args.kwargs["json"]["has_reference_image"])
            self.assertIn("new prompt", json.dumps(edited["messages"][-1]))
