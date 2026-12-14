import pathlib
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException

from backend import comfyui_generation as presets, gateway, main, scene_continuity


class GenerationSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_persistence_is_per_model_and_reset_preserves_original_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            db = main.Database(str(pathlib.Path(directory) / "mydgx.db"))
            db.initialize()
            with patch.object(main, "db", db):
                result = await main.set_comfyui_generation(
                    "image", "qwen-image-uncensored", main.ComfyUIGenerationPayload(resolution="1536x1536"),
                )
                self.assertEqual(result["resolution"], "1536x1536")
                qwen = main.comfyui_model_choice("image", "qwen-image-uncensored")
                default = main.comfyui_model_choice("image", "z-image-turbo")
                for alias in ("comfyui-image", "comfyui-image:qwen-image-uncensored"):
                    route = main.managed_comfyui_choice_model("image", qwen, alias=alias)
                    self.assertEqual(main.comfyui_generation_override(route), presets.OutputOverride((1536, 1536)))
                with patch.object(main, "comfyui_model_choice_installed", return_value=True):
                    report = main.comfyui_models_report("image")
                by_id = {model["id"]: model["generation"] for model in report["models"]}
                self.assertEqual(by_id[qwen["id"]]["resolution"], "1536x1536")
                self.assertIsNone(by_id[default["id"]]["resolution"])
                self.assertIsNone(main.comfyui_generation_override(
                    main.managed_comfyui_choice_model("image", default, alias="comfyui-image"),
                ))
                await main.set_comfyui_generation("image", "qwen-image-uncensored", main.ComfyUIGenerationPayload())
                self.assertIsNone(main.comfyui_generation_override(route))

    async def test_user_model_inherits_options_but_not_its_base_models_saved_settings(self):
        base_id = "wan2.1-1.3b"
        user_choice = {"id": "user-other-wan", "base": base_id, "user": True}
        base_choice = {"id": base_id}
        self.assertEqual(presets.output_profile("video", user_choice), presets.output_profile("video", base_choice))
        preferences = {presets.preference_key("video", base_id): '{"frames":49}'}
        routes = [main.managed_comfyui_choice_model("video", choice, alias=f"comfyui-video:{choice['id']}")
                  for choice in (base_choice, user_choice)]
        with patch.object(main, "preference_value", side_effect=preferences.get):
            self.assertEqual(main.comfyui_generation_override(routes[0]), presets.OutputOverride(frames=49))
            self.assertIsNone(main.comfyui_generation_override(routes[1]))

    async def test_incompatible_settings_do_not_overwrite_a_valid_selection(self):
        model_id = scene_continuity.BASE_ID
        with tempfile.TemporaryDirectory() as directory:
            db = main.Database(str(pathlib.Path(directory) / "mydgx.db"))
            db.initialize()
            with patch.object(main, "db", db), patch.object(main, "comfyui_scene_continuity_available", return_value=True):
                await main.set_comfyui_generation("video", model_id, main.ComfyUIGenerationPayload(frames=175))
                await main.set_comfyui_generation(
                    "video", scene_continuity.MODEL_ID, main.ComfyUIGenerationPayload(resolution="1280x736"),
                )
                with self.assertRaises(HTTPException) as error:
                    await main.set_comfyui_generation(
                        "video", model_id, main.ComfyUIGenerationPayload(resolution="1280x736", frames=175),
                    )
                self.assertEqual(error.exception.status_code, 422)
                route = {"task": "video-generation", "model_ref": model_id, "_comfyui_generation_base": model_id}
                self.assertEqual(main.comfyui_generation_override(route), presets.OutputOverride(frames=175))
                continuity_route = {**route, "model_ref": scene_continuity.MODEL_ID,
                                    "_comfyui_generation_base": scene_continuity.MODEL_ID}
                self.assertEqual(main.comfyui_generation_override(continuity_route), presets.OutputOverride((1280, 736)))

    async def test_managed_multimodal_passes_settings_to_comfyui_not_an_unmanaged_route(self):
        model_id = "wan2.1-1.3b"
        route = main.managed_comfyui_choice_model("video", {"id": model_id}, alias="comfyui-video")
        payload = main.MultimodalRunRequest(task="video-generation", model="comfyui-video", prompt="A train")
        with (
            patch.object(main, "active_model_by_alias", return_value=route) as resolve,
            patch.object(main, "preference_value", return_value='{"frames":49}') as preference,
            patch.object(main, "execute_managed_comfyui", AsyncMock(return_value={})) as execute,
        ):
            await main.execute_multimodal_request(payload)
            self.assertEqual(execute.await_args.kwargs["generation"], presets.OutputOverride(frames=49))
            preference.assert_called_once_with(presets.preference_key("video", model_id))
            resolve.return_value = {key: value for key, value in route.items() if key != "_comfyui_generation_base"}
            await main.execute_multimodal_request(payload)
            self.assertNotIn("generation", execute.await_args.kwargs)

    async def test_gateway_uses_the_same_geometry_for_the_overlap_and_render(self):
        override = presets.OutputOverride((1280, 736))
        with (
            patch.object(gateway, "comfyui_generation_override", return_value=override),
            patch.object(gateway.scene_continuity, "prepare_overlap", return_value=b"tail") as overlap,
            patch.object(gateway, "execute_managed_comfyui", AsyncMock(return_value={"data_base64": "AAAA"})) as call,
        ):
            response = await gateway.scene_continuity_chat_response(
                {"comfyui": {}}, {"messages": [{"role": "user", "content": "continue"}]},
                ((), "data:video/mp4;base64,AAAA"),
            )
        self.assertEqual(response.status_code, 200)
        overlap.assert_called_once_with("video/mp4", b"\x00\x00\x00", (1280, 736))
        self.assertEqual(call.await_args.kwargs["generation"], override)
        self.assertEqual(call.await_args.kwargs["scene_inputs"].overlap, b"tail")

    async def test_real_graphs_keep_auxiliary_inputs_and_output_in_sync(self):
        for loader, task, override, verify in (
            ("ltx-2.5-distilled-t2v-api.json", "video-generation", presets.OutputOverride((1024, 576), 145),
             lambda graph: (graph["9"]["inputs"]["width"], graph["9"]["inputs"]["height"],
                            graph["9"]["inputs"]["length"], graph["10"]["inputs"]["frames_number"])),
            ("minimax-h3-10eros-t2v-api.json", "video-generation", presets.OutputOverride((960, 544), 175),
             lambda graph: (graph["6"]["inputs"]["width"], graph["6"]["inputs"]["height"],
                            graph["7"]["inputs"]["length"], graph["6"]["inputs"]["length"])),
        ):
            with self.subTest(workflow=loader):
                client = AsyncMock()
                client.__aenter__.return_value = client
                client.post.return_value = Mock(json=Mock(return_value={"prompt_id": "test-prompt-id"}))
                client.get.return_value = Mock(json=Mock(return_value={"test-prompt-id": {
                    "outputs": {"1": {"videos": [{"filename": "test.mp4"}]}}
                }}))
                with (
                    patch.object(main.httpx, "AsyncClient", return_value=client),
                    patch.object(main, "fetch_comfyui_view", AsyncMock(return_value=(b"render", "video/mp4"))),
                    patch.object(main, "delete_managed_comfyui_output"),
                ):
                    await main.execute_managed_comfyui(
                        task, "turn", 10, "http://127.0.0.1:8188",
                        spec={"workflow": loader}, persist_output=False, generation=override,
                    )
                args = client.post.await_args_list[0].kwargs["json"]["prompt"]
                width, height = override.size
                if loader.startswith("ltx"):
                    width, height = width // 2, height // 2
                self.assertEqual(verify(args), (width, height, override.frames, override.frames))

    def test_ideogram_editor_receives_selected_scale_without_replacing_reference(self):
        graph = main.load_comfyui_spec_workflow("ideogram-4.6-edit-api.json", image=True)
        self.assertEqual(graph["6"]["class_type"], "ResizeImageMaskNode")
        main.apply_generation_auxiliary_sizes(graph, width=768, height=1376, frames=None, portrait=False)
        self.assertEqual(graph["6"]["class_type"], "ImageScale")
        self.assertEqual(graph["6"]["inputs"]["image"], ["5", 0])
        self.assertEqual(graph["7"]["inputs"]["image"], ["6", 0])
        self.assertEqual((graph["6"]["inputs"]["width"], graph["6"]["inputs"]["height"]), (768, 1376))
