import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from backend import gateway, main, qwen_image_continuity, visual_chat_commands as commands
from backend.test_translate_commands import load_filter


OMNI = qwen_image_continuity.ALIAS
IDEOGRAM = "comfyui-image:ideogram-4.6"
PHOTO = "data:image/png;base64,AAAA"
PHOTO_2 = "data:image/jpeg;base64,AQID"
PHOTO_3 = "data:image/webp;base64,BAUG"


def message(text, *images):
    return {"role": "user", "content": [
        {"type": "text", "text": text},
        *({"type": "image_url", "image_url": {"url": url}} for url in images),
    ]}


def model(alias):
    kind, ref = alias.split(":", 1)
    if kind == "comfyui-image":
        workflow = {OMNI: qwen_image_continuity.EDIT_WORKFLOW, IDEOGRAM: commands.IDEOGRAM_EDIT}.get(alias)
        task = "image-generation"
    else:
        workflow, task = None, "video-generation"
    return {"model_alias": alias, "model_ref": ref, "comfyui": {"image_workflow": workflow},
            "task": task, "api_protocol": "comfyui"}


class GatewayVisualCommandTests(unittest.TestCase):
    def test_help_completes_even_if_selected_model_is_unavailable(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", new_callable=AsyncMock) as route,
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for name, title in (("-ayuda", "Comandos de MyDGX"), ("--help", "MyDGX commands")):
                response = client.post("/v1/chat/completions", json={"model": "unavailable", "messages": [
                    message(f"<attached_files>notes</attached_files>\n<user_query> {name} </user_query>", PHOTO),
                ], "stream": name == "--help"})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn(title, response.text)
                self.assertIn("Ref2VA", response.text)
                self.assertIn("--script show N", response.text)
                self.assertIn("--reference-sheet", response.text)
                self.assertIn("--character-sheet", response.text)
                if name == "--help":
                    self.assertIn("data: [DONE]", response.text)
            route.assert_not_awaited()
            enhance.assert_not_awaited()

    def test_help_covers_every_shipped_visual_model(self):
        self.assertEqual(set(commands.catalog_names()), set(commands.IMAGE_HELP) | set(commands.VIDEO_HELP))
        for language in ("es", "en"):
            text = commands.help_text(language)
            for name in commands.catalog_names().values():
                self.assertIn(name, text)

    def test_qwen_uses_the_same_turns_three_photos_without_enhancement(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", AsyncMock(return_value=(OMNI, model(OMNI)))),
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            patch.object(gateway, "execute_multimodal_request", AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": OMNI, "messages": [
                message("Earlier edit"),
                {"role": "assistant", "content": f"![{OMNI}](/api/v1/files/unavailable/content)"},
                message("—character-sheet character: Keep freckles.\nUse a blue outfit.", PHOTO, PHOTO_2, PHOTO_3),
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(f"![{OMNI}]", response.json()["choices"][0]["message"]["content"])
        enhance.assert_not_awaited()
        render.assert_awaited_once()
        args, kwargs = render.await_args
        self.assertEqual(args[0].data_url, PHOTO)
        self.assertEqual(kwargs["extra_reference_urls"], (PHOTO_2, PHOTO_3))
        self.assertTrue(kwargs["character_sheet"])
        self.assertIn("Keep freckles.\nUse a blue outfit.", args[0].prompt)
        self.assertIn("Image 1", args[0].prompt)
        for view in ("Straight front", "Exact side profile", "Front three-quarter", "Straight back"):
            self.assertIn(view, args[0].prompt)

    def test_reference_sheet_takes_precedence_over_the_prompter(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "resolve_route", AsyncMock(return_value=(OMNI, model(OMNI)))),
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            patch.object(gateway, "execute_multimodal_request", AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for prefix in ("--reference-sheet", "--prompter --reference-sheet", "--reference-sheet --prompter"):
                with self.subTest(prefix=prefix):
                    render.reset_mock()
                    response = client.post("/v1/chat/completions", json={"model": OMNI, "messages": [
                        message(f"<user_query>{prefix} character: Keep freckles.</user_query>", PHOTO),
                    ]})
                    self.assertEqual(response.status_code, 200, response.text)
                    render.assert_awaited_once()
                    args, kwargs = render.await_args
                    self.assertTrue(kwargs["character_sheet"])
                    self.assertEqual(args[0].data_url, PHOTO)
                    self.assertEqual(args[0].prompt, commands.sheet_prompt("Keep freckles.", 1))
            enhance.assert_not_awaited()

    def test_six_panel_sheet_uses_its_own_prompt_and_square_layout(self):
        self.assertEqual(commands.parse("—ficha-personaje-6b personaje: Gafas"), ("sheet", "ficha-personaje-6b", "personaje: Gafas"))
        self.assertEqual(commands.parse("--reference-sheet-6b")[1], "reference-sheet-6b")
        self.assertIsNone(commands.parse("--reference-sheet-6bx"))
        prompt = commands.sheet_prompt("Keep the glasses.", 1, "6b")
        for detail in ("six equal panels", "Top row", "Bottom row", "Back close-up", "Keep the glasses."):
            self.assertIn(detail, prompt)
        self.assertNotIn("three-quarter", prompt)
        self.assertEqual(commands.sheet_size("6b"), (1280, 1280))
        self.assertEqual(commands.sheet_size(True), commands.SHEET_SIZE)
        with (
            patch.object(gateway, "resolve_route", AsyncMock(return_value=(OMNI, model(OMNI)))),
            patch.object(gateway, "execute_multimodal_request", AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": OMNI, "messages": [
                message("--prompter --reference-sheet-6b character: Keep the glasses.", PHOTO),
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        args, kwargs = render.await_args
        self.assertEqual(kwargs["character_sheet"], "6b")
        self.assertEqual(args[0].prompt, prompt)
        for language in ("es", "en"):
            self.assertIn("--reference-sheet-6b", commands.help_text(language))

    def test_missing_excess_or_unsupported_references_get_guidance_without_rendering(self):
        with (
            patch.object(gateway, "resolve_route", new_callable=AsyncMock) as route,
            patch.object(gateway, "execute_multimodal_request", new_callable=AsyncMock) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for alias, photos, guidance in (
                (OMNI, (), "Adjunta las fotos a este mismo mensaje"),
                (OMNI, ("https://example.test/portrait.png",), "No se usan vídeos, enlaces"),
                (OMNI, (PHOTO, PHOTO, PHOTO, PHOTO), "hasta 3 fotos"),
                (IDEOGRAM, (PHOTO, PHOTO_2), "hasta 1 foto"),
                ("comfyui-image:z-image-turbo", (PHOTO,), "selecciona"),
                ("comfyui-video:ltx-2.5", (PHOTO,), "selecciona"),
            ):
                with self.subTest(alias=alias, photos=photos):
                    route.return_value = (alias, model(alias))
                    response = client.post("/v1/chat/completions", json={"model": alias, "messages": [
                        message("Earlier", PHOTO),
                        {"role": "assistant", "content": f"![{OMNI}]({PHOTO})"},
                        message("--ficha-personaje", *photos),
                    ]})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertIn(guidance, response.json()["choices"][0]["message"]["content"])
            render.assert_not_awaited()

    def test_ideogram_accepts_one_photo_without_custom_description(self):
        with (
            patch.object(gateway, "resolve_route", AsyncMock(return_value=(IDEOGRAM, model(IDEOGRAM)))),
            patch.object(gateway, "execute_multimodal_request", AsyncMock(return_value={"data_base64": "AAAA"})) as render,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.post("/v1/chat/completions", json={"model": IDEOGRAM, "messages": [
                message("--ficha-personaje", PHOTO),
            ]})
        self.assertEqual(response.status_code, 200, response.text)
        args, kwargs = render.await_args
        self.assertEqual(args[0].data_url, PHOTO)
        self.assertIn("Preserve the reference outfit", args[0].prompt)
        self.assertNotIn("extra_reference_urls", kwargs)

    def test_older_prompter_filters_get_commands_back_unchanged(self):
        config = {**gateway.gateway_runtime_config(), "prompter_enabled": True}
        with (
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway, "enhance_prompt", new_callable=AsyncMock) as enhance,
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            for command in ("-ayuda", "--help", "--ficha-personaje personaje: Pecas", "--reference-sheet", "--prompter --reference-sheet"):
                response = client.post("/v1/prompter", json={"input": command, "model": OMNI})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIs(response.json()["enhanced"], False)
                self.assertEqual(response.json()["prompt"], command)
            enhance.assert_not_awaited()

    def test_does_not_consume_command_like_prefixes_or_background_tasks(self):
        for text in (
            "--helpful tips", "Explain --help", "### Task:\nSummarize --character-sheet", "--character-sheeting",
            "--reference-sheeting", "--prompter a collage about --reference-sheet",
        ):
            self.assertIsNone(commands.parse(text))


class VisualCommandFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_filter_does_not_call_enhancer_or_reload_previous_image(self):
        prompter = load_filter("prompter")
        upload = load_filter("scene-upload")
        status = AsyncMock()
        with (
            patch.object(prompter.requests, "post") as enhance,
            patch.object(upload, "_replay_omni_image", new_callable=AsyncMock) as replay,
        ):
            for text in (
                "-ayuda", "<user_query> --character-sheet\ncharacter: same outfit </user_query>",
                "--reference-sheet", "<user_query> —mejora --reference-sheet character: same outfit </user_query>",
                "--reference-sheet --prompter character: same outfit",
            ):
                payload = {"model": OMNI, "messages": [message(text)]}
                self.assertEqual(await prompter.Filter().inlet(payload, __event_emitter__=status), payload)
                self.assertEqual(await upload.Filter().inlet(payload, __metadata__={}), payload)
            enhance.assert_not_called()
            status.assert_not_awaited()
            replay.assert_not_awaited()

    async def test_help_does_not_decode_a_video_and_sheet_rejects_it(self):
        upload = load_filter("scene-upload")
        metadata = {"user_message": {"files": [{"type": "video"}]}}
        with patch.object(upload, "_owned_frame", new_callable=AsyncMock) as frame:
            help_payload = {"model": OMNI, "messages": [message("--help")]}
            self.assertEqual(await upload.Filter().inlet(help_payload, __metadata__=metadata), help_payload)
            for command in ("--character-sheet", "--reference-sheet", "--prompter --reference-sheet"):
                with self.assertRaisesRegex(ValueError, "Attach photos"):
                    await upload.Filter().inlet(
                        {"model": OMNI, "messages": [message(command)]}, __metadata__=metadata,
                    )
            frame.assert_not_awaited()


class SheetComfyUIGraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_sheet_overrides_output_canvas_only_for_this_generation(self):
        for alias in (OMNI, IDEOGRAM):
            with self.subTest(alias=alias):
                client = AsyncMock()
                client.__aenter__.return_value = client
                client.post.return_value = Mock(json=Mock(return_value={"prompt_id": "test-sheet-prompt"}))
                client.get.return_value = Mock(json=Mock(return_value={"test-sheet-prompt": {
                    "outputs": {"1": {"images": [{"filename": "sheet.png"}]}},
                }}))
                choice = next(
                    choice for choice in main._comfyui_model_catalog("image", "")["models"]
                    if choice["id"] == alias.split(":", 1)[1]
                )
                route = main.managed_comfyui_choice_model("image", choice, alias=alias)
                with (
                    patch.object(main, "active_model_by_alias", return_value=route),
                    patch.object(main, "comfyui_generation_override") as saved,
                    patch.object(main, "image_dimensions", return_value=(800, 1200)),
                    patch.object(main.httpx, "AsyncClient", return_value=client),
                    patch.object(main, "upload_comfyui_input", AsyncMock(return_value=("ref.png", {}))),
                    patch.object(main, "fetch_comfyui_view", AsyncMock(return_value=(b"sheet", "image/png"))),
                    patch.object(main, "delete_managed_comfyui_output"),
                ):
                    await main.execute_multimodal_request(main.MultimodalRunRequest(
                        task="image-generation", model=alias, prompt="turnaround", data_url=PHOTO,
                    ), character_sheet=True, persist_output=False)
                    saved.assert_not_called()
                graph = client.post.await_args_list[0].kwargs["json"]["prompt"]
                if route["comfyui"]["image_workflow"] == commands.IDEOGRAM_EDIT:
                    pad = graph["6"]["inputs"]
                    fit = graph[pad["image"][0]]["inputs"]
                    self.assertEqual(graph["6"]["class_type"], "ImagePadForOutpaint")
                    self.assertEqual((fit["width"], fit["height"]), (576, 864))
                    self.assertEqual(fit["width"] + pad["left"] + pad["right"], 1536)
                    self.assertEqual(fit["height"] + pad["top"] + pad["bottom"], 864)
                    self.assertEqual(graph["10"]["inputs"]["images.image0"], ["6", 0])
                    self.assertEqual(json.loads(graph["9"]["inputs"]["text"])["instruction_caption"]["high_level_instruction"], "turnaround")
                else:
                    for node in ("4", "9"):
                        self.assertEqual((graph[node]["inputs"]["width"], graph[node]["inputs"]["height"]), (1536, 864))
                    client.post.reset_mock()
                    with (
                        patch.object(main, "active_model_by_alias", return_value=route),
                        patch.object(main, "image_dimensions", return_value=(800, 1200)),
                        patch.object(main.httpx, "AsyncClient", return_value=client),
                        patch.object(main, "upload_comfyui_input", AsyncMock(return_value=("ref.png", {}))),
                        patch.object(main, "fetch_comfyui_view", AsyncMock(return_value=(b"sheet", "image/png"))),
                        patch.object(main, "delete_managed_comfyui_output"),
                    ):
                        await main.execute_multimodal_request(main.MultimodalRunRequest(
                            task="image-generation", model=alias, prompt="six panels", data_url=PHOTO,
                        ), character_sheet="6b", persist_output=False)
                    square = client.post.await_args_list[0].kwargs["json"]["prompt"]
                    for node in ("4", "9"):
                        self.assertEqual((square[node]["inputs"]["width"], square[node]["inputs"]["height"]), (1280, 1280))
