import ast
import asyncio
import base64
import importlib.util
import json
import pathlib
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import gateway, main, prompter, scene_continuity as continuity


WORKFLOW = "minimax-h3-10eros-ref2va-t2v-api.json"
ROOT = Path(__file__).resolve().parents[1]
IMAGE = "data:image/png;base64,iVBORw0KGgo="
VIDEO = "data:video/mp4;base64,AAAAIGZ0eXA="


def reference_turn(text, *urls):
    return {"role": "user", "content": [
        {"type": "text", "text": text},
        *[{"type": "image_url", "image_url": {"url": url}} for url in urls],
    ]}


def clip_turn(url):
    return {"role": "assistant", "content": f"Generando…\n\n<video>\n{url}\n</video>\n"}


def video_turn(url, *images):
    turn = reference_turn("turn", *images)
    turn["content"].append({"type": "video_url", "video_url": {"url": url}})
    return turn


class SceneUploadFilterTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        source = ROOT / "config" / "openwebui" / "mydgx-scene-upload-filter.py"
        spec = importlib.util.spec_from_file_location("scene_upload_filter", source)
        assert spec is not None and spec.loader is not None
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    async def test_only_current_turn_reaches_local_continuation_and_keeps_reference_photos(self):
        flt = self.module.Filter()
        self.assertFalse(getattr(flt, "toggle", False))
        file_id = str(uuid4())
        clip = {"id": file_id, "name": "scene.mp4", "type": "file", "content_type": "video/mp4"}
        other = {"id": "other", "name": "photo.png"}
        model = {"urlIdx": 0}
        body = {"model": continuity.ALIAS, "messages": [reference_turn("turn", IMAGE)], "files": [clip, other]}
        metadata = {"user_message": {"files": [clip]}, "files": [clip, other]}
        user = {"id": "owner"}
        with (
            patch.object(self.module, "_uses_local_gateway", new=AsyncMock(return_value=True)) as local,
            patch.object(self.module, "_owned_video", new=AsyncMock(return_value=VIDEO)) as load,
        ):
            await flt.inlet(body, __user__=user, __metadata__={}, __model__=model)
            await flt.inlet({**body, "model": "comfyui-video"}, __user__=user, __metadata__=metadata, __model__=model)
            load.assert_not_awaited()
            local.return_value = False
            with self.assertRaisesRegex(ValueError, "local MyDGX gateway"):
                await flt.inlet(body, __user__=user, __metadata__=metadata, __model__=model)
            load.assert_not_awaited()
            local.return_value = True
            result = await flt.inlet(body, __user__=user, __metadata__=metadata, __model__=model)
        load.assert_awaited_once_with(file_id, "owner")
        self.assertEqual(result["files"], [other])
        self.assertEqual(metadata["user_message"]["files"], [clip])
        self.assertEqual(continuity.uploaded_source(result["messages"]), VIDEO)
        self.assertEqual(continuity.chat_media(result["messages"]), ((IMAGE,), ""))

    async def test_video_becomes_an_image_only_for_qwen_omni_and_keeps_the_instruction(self):
        flt = self.module.Filter()
        self.assertLess(flt.valves.priority, 0)
        file_id = str(uuid4())
        clip = {"id": file_id, "name": "scene.mp4", "type": "file"}
        upstream = {"urlIdx": 0, "openai": {"capabilities": {"video_reference_frame": True}}}
        user = {"id": "owner"}
        with (
            patch.object(self.module, "_uses_local_gateway", new=AsyncMock(return_value=True)),
            patch.object(self.module, "_owned_frame", new=AsyncMock(return_value=IMAGE)) as extract,
        ):
            for alias, model, expected in (
                ("comfyui-image:ideogram-4.6", upstream, []),
                ("comfyui-image", {"urlIdx": 0}, []),
                (self.module.QWEN_OMNI, {"urlIdx": 0}, [IMAGE]),
                ("comfyui-image", upstream, [IMAGE]),
            ):
                body = {"model": alias, "messages": [reference_turn("Make a frontal portrait")], "files": [clip]}
                metadata = {"user_message": {"files": [clip]}, "files": [clip]}
                result = await flt.inlet(body, __user__=user, __metadata__=metadata, __model__=model)
                self.assertEqual(gateway.chat_image_prompt(result), ("Make a frontal portrait", False))
                self.assertEqual(gateway.chat_image_attachments(result), expected)
                self.assertEqual(continuity.uploaded_source(result["messages"]), "")
                self.assertEqual(result["files"], [] if expected else [clip])
                self.assertEqual(metadata["user_message"]["files"], [clip])
            self.assertEqual(extract.await_count, 2)
            body = {"model": self.module.QWEN_OMNI, "messages": [reference_turn("edit", IMAGE)]}
            with self.assertRaisesRegex(ValueError, "not both"):
                await flt.inlet(body, __user__=user, __metadata__=metadata, __model__=upstream)
            self.assertEqual(extract.await_count, 2)

    async def test_opening_frame_video_models_replay_the_last_drawn_image_the_user_owns(self):
        flt = self.module.Filter()
        file_id = str(uuid4())
        stored = f"/api/v1/files/{file_id}/content"
        upstream = {"urlIdx": 0, "openai": {"capabilities": {"video_start_frame": True}}}
        user = {"id": "owner"}

        def body(last):
            return {"model": "comfyui-video:minimax-h3-extreme-realism", "messages": [
                {"role": "user", "content": "Una mujer en la playa"},
                {"role": "assistant", "content": f"![comfyui-image:ideogram-4.6]({stored})"},
                last,
            ]}

        with (
            patch.object(self.module, "_uses_local_gateway", new=AsyncMock(return_value=True)),
            patch.object(self.module, "_owned_saved_image", new=AsyncMock(return_value=IMAGE)) as load,
        ):
            result = await flt.inlet(body(reference_turn("Que camine")), __user__=user, __metadata__={}, __model__=upstream)
            self.assertEqual(result["messages"][1]["content"], f"![comfyui-image:ideogram-4.6]({IMAGE})")
            load.assert_awaited_once_with(file_id, "owner")
            attached = await flt.inlet(
                body(reference_turn("Que camine", IMAGE)), __user__=user, __metadata__={}, __model__=upstream,
            )
            self.assertEqual(attached["messages"][1]["content"], f"![comfyui-image:ideogram-4.6]({stored})")
            plain = await flt.inlet(body(reference_turn("Que camine")), __user__=user, __metadata__={}, __model__={"urlIdx": 0})
            self.assertEqual(plain["messages"][1]["content"], f"![comfyui-image:ideogram-4.6]({stored})")
            self.assertEqual(load.await_count, 1)
            after_video = body(reference_turn("continua"))
            after_video["messages"][2:2] = [reference_turn("Que camine"), clip_turn(VIDEO)]
            kept = await flt.inlet(after_video, __user__=user, __metadata__={}, __model__=upstream)
            self.assertEqual(kept["messages"][1]["content"], f"![comfyui-image:ideogram-4.6]({stored})")
            self.assertEqual(load.await_count, 1)

    def test_latest_visual_is_the_newest_clip_drawing_or_photo_before_the_current_turn(self):
        drawing = {"role": "assistant", "content": f"![comfyui-image:qwen-image-uncensored]({IMAGE})"}
        photo = "data:image/png;base64,cGhvdG8="
        self.assertEqual(continuity.latest_visual([drawing, reference_turn("x", photo), clip_turn(VIDEO),
                                                   reference_turn("continua")]), ("video", VIDEO))
        self.assertEqual(continuity.latest_visual([drawing, reference_turn("anima", photo),
                                                   reference_turn("continua")]), ("image", photo))
        self.assertEqual(continuity.latest_visual([clip_turn(VIDEO), reference_turn("x"), drawing,
                                                   reference_turn("anima")]), ("image", IMAGE))
        both = {"role": "assistant", "content": f"<video>\n{VIDEO}\n</video>\n\n![sheet]({IMAGE})"}
        self.assertEqual(continuity.latest_visual([both, reference_turn("x")]), ("image", IMAGE))
        preview = {"role": "assistant", "content": f"{continuity.PREVIEW_LABEL} <video>\n{VIDEO}\n</video>"}
        self.assertEqual(continuity.latest_visual([drawing, preview, reference_turn("x")]), ("image", IMAGE))
        self.assertEqual(continuity.latest_visual([reference_turn("solo texto", photo)]), ("", ""))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_last_frame_is_the_final_picture_of_the_clip(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for ext, codec, mime in (("mp4", "libx264", "video/mp4"), ("webm", "libvpx-vp9", "video/webm")):
                with self.subTest(format=ext):
                    clip = root / f"source.{ext}"
                    subprocess.run([
                        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=64x64:r=12:d=2",
                        "-vf", "drawbox=color=blue:t=fill:enable='gte(n,23)'", "-c:v", codec, str(clip),
                    ], check=True)
                    frame = continuity.last_frame(mime, clip.read_bytes())
                    pixels = subprocess.check_output([
                        "ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "crop=2:2,format=rgb24",
                        "-frames:v", "1", "-f", "rawvideo", "pipe:1",
                    ], input=frame)
                    self.assertTrue(all(blue > 200 for blue in pixels[2::3]))
                    self.assertTrue(all(red < 30 for red in pixels[0::3]))
        with self.assertRaises(HTTPException) as caught:
            continuity.last_frame("video/mp4", b"not a video")
        self.assertEqual(caught.exception.status_code, 415)

    def test_gateway_only_advertises_video_reference_frame_for_managed_qwen_omni(self):
        model = {"model_ref": "qwen-image-uncensored", "_profile_id": "managed-comfyui"}
        self.assertTrue(gateway.model_capabilities(model)["video_reference_frame"])
        self.assertNotIn("video_reference_frame", gateway.model_capabilities({**model, "model_ref": "ideogram-4.6"}))
        self.assertNotIn("video_reference_frame", gateway.model_capabilities({**model, "_profile_id": "other"}))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    async def test_mp4_and_webm_reference_is_the_first_frame_even_if_only_one_frame_differs(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for ext, codec, mime in (("mp4", "libx264", "video/mp4"), ("webm", "libvpx-vp9", "video/webm")):
                with self.subTest(format=ext):
                    clip = root / f"source.{ext}"
                    subprocess.run([
                        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:r=12:d=2",
                        "-vf", "drawbox=color=blue:t=fill:enable='gte(n,1)'",
                        "-c:v", codec, str(clip),
                    ], check=True)
                    url = await asyncio.to_thread(self.module._first_frame_from_video, clip, root, mime)
                    self.assertTrue(url.startswith("data:image/png;base64,"))
                    frame = base64.b64decode(url.split(",", 1)[1], validate=True)
                    pixels = subprocess.check_output([
                        "ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "crop=2:2,format=rgb24",
                        "-frames:v", "1", "-f", "rawvideo", "pipe:1",
                    ], input=frame)
                    self.assertEqual(len(pixels), 12)
                    self.assertTrue(all(red > 200 for red in pixels[0::3]))
                    self.assertTrue(all(blue < 30 for blue in pixels[2::3]))

    async def test_local_file_encoding_rejects_escape_symlink_and_oversize(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            uploads = root / "uploads"
            uploads.mkdir()
            outside = root / "outside.mp4"
            outside.write_bytes(b"\x00\x00\x00 ftyp")
            clip = uploads / "video.mp4"
            clip.write_bytes(outside.read_bytes())
            self.assertEqual(self.module._encode_local_video(clip, uploads, "video/mp4"), VIDEO)
            link = uploads / "link.mp4"
            link.symlink_to(outside)
            for path in (outside, link):
                with self.assertRaisesRegex(ValueError, "local upload"):
                    self.module._encode_local_video(path, uploads, "video/mp4")
            with patch.object(self.module, "MAX_BYTES", 4), self.assertRaisesRegex(ValueError, "larger"):
                self.module._encode_local_video(clip, uploads, "video/mp4")

    async def test_installer_registers_filter_separately_and_can_update_it(self):
        source = (ROOT / "scripts" / "install-openwebui.sh").read_text().split("<<'PY'", 1)[1].split("\nPY\n", 1)[0].strip()
        names = {"upsert_managed_filter", "apply_scene_upload_filter"}
        functions = [node for node in ast.parse(source).body
                     if isinstance(node, ast.FunctionDef) and node.name in names]
        scope = {"closing": closing, "sqlite3": sqlite3, "pathlib": pathlib, "json": json}
        exec(compile(ast.Module(body=functions, type_ignores=[]), "<openwebui installer>", "exec"), scope)
        apply = scope["apply_scene_upload_filter"]
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "webui.db"
            with closing(sqlite3.connect(path)) as db:
                self.assertFalse(apply(path, "http://127.0.0.1:4000/v1", "first"))
                db.execute("CREATE TABLE function (id TEXT PRIMARY KEY, user_id, name, type, content, "
                           "meta, valves, is_active, is_global, updated_at, created_at)")
                self.assertTrue(apply(path, "http://127.0.0.1:4000/v1", "first"))
                self.assertTrue(apply(path, "http://127.0.0.1:4000/v1", "updated"))
                self.assertEqual(db.execute("SELECT id, content, is_active, is_global FROM function").fetchall(),
                                 [("mydgx-scene-upload", "updated", 1, 1)])


class SceneContinuityTests(unittest.TestCase):
    def test_graph_connects_references_and_temporal_guide_to_participating_nodes(self):
        workflow = json.loads((Path(__file__).resolve().parents[1] / "config" / "comfyui" / WORKFLOW).read_text())
        first = continuity.wire_workflow(json.loads(json.dumps(workflow)), ["front.png"], "")
        self.assertEqual(first["6"]["inputs"]["length"], 124)
        self.assertEqual(first["2"]["inputs"]["clip_name"], Path(continuity.ENCODER["filename"]).name)
        self.assertNotEqual(first["2"]["inputs"]["clip_name"], workflow["2"]["inputs"]["clip_name"])
        self.assertEqual(first["11"]["inputs"], workflow["11"]["inputs"])
        self.assertEqual(first["15"]["inputs"], workflow["15"]["inputs"])
        self.assertIn("<Picture 1>", first["6"]["inputs"]["prompt"])

        updated = continuity.wire_workflow(workflow, ["front.png", "profile.png", "body.png"], "tail.mp4")
        for index, filename in enumerate(("front.png", "profile.png", "body.png")):
            linked = updated["6"]["inputs"][f"ref_images.ref_image_{index}"]
            self.assertEqual(updated[linked[0]]["inputs"]["image"], filename)
        condition = updated[updated["11"]["inputs"]["conditioning"][0]]
        self.assertEqual(condition["class_type"], "MiniMaxH3AddGuide")
        self.assertEqual(condition["inputs"]["latent"], updated["12"]["inputs"]["latent_image"])
        self.assertEqual(condition["inputs"]["frame_idx"], 0)
        split = updated[condition["inputs"]["image"][0]]
        self.assertEqual(updated[split["inputs"]["video"][0]]["inputs"]["file"], "tail.mp4")
        self.assertEqual(condition["inputs"]["audio"], [condition["inputs"]["image"][0], 1])
        image_slice = updated[updated["15"]["inputs"]["images"][0]]
        audio_slice = updated[updated["15"]["inputs"]["audio"][0]]
        self.assertEqual(image_slice["inputs"]["batch_index"], continuity.OVERLAP)
        self.assertEqual(image_slice["inputs"]["length"], 124)
        self.assertAlmostEqual(audio_slice["inputs"]["start_index"], continuity.OVERLAP / 24)
        self.assertGreaterEqual(updated["6"]["inputs"]["length"], 124 + continuity.OVERLAP)
        self.assertEqual((updated["6"]["inputs"]["length"] - 5) % 17, 0)

    def test_longer_continuation_trims_the_overlap_without_shortening_the_requested_clip(self):
        preset = main.comfyui_workflow("video-generation", "Continue.", frames=175, spec={"workflow": WORKFLOW})
        graph = continuity.wire_workflow(preset, [], "tail.mp4")
        output = graph["15"]["inputs"]
        video = graph[output["images"][0]]["inputs"]
        audio = graph[output["audio"][0]]["inputs"]
        self.assertEqual((video["batch_index"], video["length"]), (continuity.OVERLAP, 175))
        self.assertAlmostEqual(audio["duration"], 175 / continuity.FPS)
        self.assertGreaterEqual(graph["6"]["inputs"]["length"], continuity.OVERLAP + 175)

    def test_history_keeps_latest_clip_and_most_recent_reference_set(self):
        second = IMAGE + "AAAA"
        newer = VIDEO + "AAAA"
        messages = [
            reference_turn("first", IMAGE, IMAGE),
            clip_turn(VIDEO),
            reference_turn("replace identity", second),
            {**clip_turn(newer), "content": [{"type": "text", "text": clip_turn(newer)["content"]}]},
            {"role": "assistant", "content": "not a clip"},
            reference_turn("continue"),
        ]
        self.assertEqual(continuity.chat_media(messages), ((second,), newer))
        self.assertEqual(continuity.chat_media([clip_turn(VIDEO), reference_turn("new", IMAGE)]), ((IMAGE,), VIDEO))
        self.assertEqual(continuity.chat_media([reference_turn(clip_turn(VIDEO)["content"])]), ((), ""))
        self.assertEqual(continuity.chat_media([clip_turn(VIDEO)]), ((), ""))

    def test_explicit_upload_is_current_turn_only_and_urls_are_rejected(self):
        self.assertEqual(continuity.uploaded_source([video_turn(VIDEO)]), VIDEO)
        self.assertEqual(continuity.uploaded_source([video_turn(VIDEO), reference_turn("new")]), "")
        with self.assertRaises(HTTPException):
            continuity.uploaded_source([video_turn("https://example.com/scene.mp4")])
        turn = video_turn(VIDEO)
        turn["content"].append(turn["content"][-1])
        with self.assertRaises(HTTPException):
            continuity.uploaded_source([turn])

    def test_gateway_only_publishes_continuity_with_ref2va(self):
        with (
            patch.object(gateway, "running_profiles", return_value=[]),
            patch.object(gateway, "managed_comfyui_enabled", return_value=True),
            patch.object(gateway, "managed_comfyui_models", return_value={"comfyui-video": {}}) as models,
            patch.object(gateway, "comfyui_scene_continuity_available", return_value=False) as encoder,
        ):
            _, without = gateway.active_routes()
            self.assertNotIn(continuity.ALIAS, without)
            models.return_value = {"comfyui-video": {}, continuity.BASE_ALIAS: {"task": "video-generation"}}
            _, without_encoder = gateway.active_routes()
            self.assertNotIn(continuity.ALIAS, without_encoder)
            encoder.return_value = True
            _, with_ref = gateway.active_routes()
        self.assertEqual(with_ref[continuity.ALIAS]["model_alias"], continuity.ALIAS)
        self.assertEqual(with_ref["comfyui-video"]["_profile_id"], "managed-comfyui")
        self.assertNotIn("_scene_continuity", with_ref[continuity.BASE_ALIAS])

    def test_enhance_prompt_treats_the_photos_as_identity_not_start_frames(self):
        target = prompter.infer_prompter_target(continuity.ALIAS, "auto", has_reference_image=True)
        self.assertEqual(target, "video")
        messages = prompter.build_prompter_messages(
            user_input="gira hacia cámara", target=target, model=continuity.ALIAS,
            preserve_identity=True, language="en", has_reference_image=True,
        )
        self.assertIn("identity references only", messages[1]["content"])
        self.assertIn("describe only what happens next", messages[0]["content"])

    def test_webui_first_turn_and_continuation_use_separate_options_and_playable_replies(self):
        alias = continuity.ALIAS
        route = {
            "id": alias, "name": "Continuar escena", "model_alias": alias, "model_ref": alias,
            "engine": "comfyui", "api_protocol": "comfyui", "task": "video-generation",
            "input_modalities": ["text", "image"],
            "comfyui": {"workflow": WORKFLOW}, "_scene_continuity": True,
        }
        config = {**gateway.gateway_runtime_config(), "max_request_mb": 1}
        test_key = secrets.token_urlsafe(24)
        generate = AsyncMock(return_value={"data_base64": VIDEO.split(",", 1)[1], "content_type": "video/mp4"})
        regular = {
            **route, "_scene_continuity": False, "name": "ComfyUI Video",
            "model_alias": "comfyui-video", "model_ref": continuity.BASE_ID,
        }
        with (
            patch.object(gateway, "loaded_routes", new=AsyncMock(
                return_value=({"id": "test"}, {alias: route, "comfyui-video": regular}),
            )),
            patch.object(gateway, "gateway_runtime_config", return_value=config),
            patch.object(gateway.settings, "gateway_api_key", test_key),
            patch.object(gateway, "execute_managed_comfyui", new=generate),
            patch.object(gateway, "start_managed_video", return_value="job-id") as start_native,
            patch.object(gateway, "managed_video_payload", return_value={"id": "job-id"}),
            patch.object(continuity, "prepare_overlap", return_value=b"tail") as prepare,
            TestClient(
                gateway.app, base_url="http://127.0.0.1:4000",
                headers={"Authorization": f"Bearer {test_key}"},
            ) as client,
        ):
            first = client.post("/v1/chat/completions", json={"model": alias, "messages": [reference_turn("walk", IMAGE)]})
            self.assertEqual(first.status_code, 200, first.text)
            assistant = first.json()["choices"][0]["message"]
            self.assertIn(VIDEO, assistant["content"])
            next_clip = client.post("/v1/chat/completions", json={
                "model": alias, "stream": True,
                "messages": [
                    reference_turn("older"),
                    clip_turn("data:video/mp4;base64," + "A" * 1_100_000),
                    reference_turn("walk", IMAGE), assistant, reference_turn("turn"),
                ],
            })
            self.assertEqual(next_clip.status_code, 200)
            self.assertIn("Continuando la escena", next_clip.text)
            self.assertIn(VIDEO, next_clip.text)
            uploaded = client.post("/v1/chat/completions", json={
                "model": alias, "stream": True,
                "messages": [reference_turn("older", IMAGE), assistant,
                             video_turn("data:video/webm;base64,GkXfow==")],
            })
            self.assertEqual(uploaded.status_code, 200)
            self.assertIn("Continuando la escena", uploaded.text)
            self.assertIn(VIDEO, uploaded.text)
            self.assertEqual(client.post("/v1/chat/completions", json={
                "model": alias, "messages": [video_turn("https://example.com/scene.mp4")],
            }).status_code, 400)
            title = client.post("/v1/chat/completions", json={"model": alias, "messages": [reference_turn("### Task: title")]})
            self.assertEqual(title.json()["choices"][0]["message"]["content"], "{}")
            native = client.post("/v1/videos/generations", json={"model": alias, "prompt": "not a chat"})
            self.assertEqual(native.status_code, 409)
            existing = client.post("/v1/videos", json={"prompt": "normal generation"})
            self.assertEqual(existing.status_code, 202)
            start_native.assert_called_once_with(regular, "normal generation")
            model_list = {model["id"]: model for model in client.get("/v1/models").json()["data"]}
            self.assertEqual(model_list[alias]["name"], "Continuar escena")
            self.assertTrue(model_list[alias]["capabilities"]["vision"])
            remote = client.post("/v1/chat/completions", json={"model": alias, "messages": [reference_turn("test", "https://example.com/image.jpg")]})
            self.assertEqual(remote.status_code, 400)
        self.assertEqual(generate.await_count, 3)
        a, b, uploaded = [call.kwargs for call in generate.await_args_list]
        self.assertEqual(a["scene_inputs"].references, b["scene_inputs"].references)
        self.assertEqual(a["scene_inputs"].references[0][0], "image/png")
        self.assertEqual(a["scene_inputs"].overlap, b"")
        self.assertEqual(b["scene_inputs"].overlap, b"tail")
        self.assertFalse(b["persist_output"])
        self.assertEqual(uploaded["scene_inputs"], b["scene_inputs"])
        self.assertEqual([call.args for call in prepare.call_args_list], [
            ("video/mp4", b"\x00\x00\x00 ftyp"), ("video/webm", b"\x1a\x45\xdf\xa3"),
        ])

    def test_partial_upload_failure_removes_inputs_already_sent_to_comfyui(self):
        uploaded = {"filename": "identity.png", "subfolder": "", "type": "input"}
        upload = AsyncMock(side_effect=[("identity.png", uploaded), HTTPException(503, "failed")])
        client = AsyncMock()
        client.__aenter__.return_value = client
        with (
            patch.object(main.httpx, "AsyncClient", return_value=client),
            patch.object(main, "upload_comfyui_input", upload),
            patch.object(main, "delete_managed_comfyui_output") as cleanup,
            self.assertRaises(HTTPException),
        ):
            asyncio.run(main.execute_managed_comfyui(
                "video-generation", "turn", 10, "http://127.0.0.1:8188",
                spec={"workflow": WORKFLOW}, persist_output=False,
                scene_inputs=continuity.SceneInputs((("image/png", b"picture"),), b"tail"),
            ))
        self.assertEqual(upload.await_args.kwargs["suffix"], ".mp4")
        cleanup.assert_called_once_with(uploaded)
        client.post.assert_not_awaited()

    def test_continuation_returns_the_render_not_the_uploaded_guide_preview(self):
        uploaded = {"filename": "tail.mp4", "subfolder": "", "type": "input"}
        rendered = {"filename": "result.mp4", "subfolder": "video", "type": "output"}
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.return_value = Mock(json=Mock(return_value={"prompt_id": "test-prompt-id"}))
        client.get.return_value = Mock(json=Mock(return_value={"test-prompt-id": {"outputs": {
            "17": {"videos": [uploaded]},
            "16": {"videos": [rendered]},
        }}}))
        with (
            patch.object(main.httpx, "AsyncClient", return_value=client),
            patch.object(main, "upload_comfyui_input", AsyncMock(return_value=("tail.mp4", uploaded))),
            patch.object(main, "fetch_comfyui_view", AsyncMock(return_value=(b"render", "video/mp4"))) as fetch,
            patch.object(main, "delete_managed_comfyui_output") as cleanup,
        ):
            result = asyncio.run(main.execute_managed_comfyui(
                "video-generation", "turn", 10, "http://127.0.0.1:8188",
                spec={"workflow": WORKFLOW}, persist_output=False,
                scene_inputs=continuity.SceneInputs((), b"tail"),
            ))
        self.assertEqual(fetch.await_args.args[2], rendered)
        self.assertEqual([call.args[0] for call in cleanup.call_args_list], [rendered, uploaded])
        self.assertEqual(result["size_bytes"], len(b"render"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_real_ffmpeg_takes_22_frames_from_the_end(self):
        clip = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:r=24:d=2",
            "-f", "lavfi", "-i", "color=blue:s=64x64:r=24:d=2",
            "-f", "lavfi", "-i", "sine=f=440:r=32000:d=4",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[video]",
            "-map", "[video]", "-map", "2:a:0", "-c:v", "libx264", "-c:a", "aac",
            "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1",
        ])
        tail = continuity.prepare_overlap("video/mp4", clip)
        pixels = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "crop=2:2,format=rgb24", "-f", "rawvideo", "pipe:1",
        ], input=tail)
        self.assertEqual(len(pixels), continuity.OVERLAP * 2 * 2 * 3)
        self.assertTrue(all(blue > 200 for blue in pixels[2::3]))
        audio = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", "pipe:0", "-map", "0:a:0", "-ac", "1", "-f", "s16le", "pipe:1",
        ], input=tail)
        self.assertAlmostEqual(len(audio) / (32000 * 2), continuity.OVERLAP / 24, delta=0.07)
        with self.assertRaises(HTTPException) as bad:
            continuity.prepare_overlap("video/mp4", b"invalid")
        self.assertEqual(bad.exception.status_code, 415)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools unavailable")
    def test_overlap_scales_to_the_selected_output_without_changing_frame_count(self):
        clip = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=2",
            "-c:v", "libx264", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1",
        ])
        tail = continuity.prepare_overlap("video/mp4", clip, (1280, 736))
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "overlap.mp4"
            path.write_bytes(tail)
            properties = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                "stream=width,height,nb_read_frames,r_frame_rate", "-of", "json", str(path),
            ]))["streams"][0]
        self.assertEqual(properties, {"width": 1280, "height": 736, "nb_read_frames": "22", "r_frame_rate": "24/1"})

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_silent_webm_uses_ending_not_opening(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "silent.webm"
            subprocess.run([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:r=24:d=4",
                "-f", "lavfi", "-i", "color=blue:s=64x64:r=24:d=2",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "libvpx-vp9", str(path),
            ], check=True)
            overlap = continuity.prepare_overlap("video/webm", path.read_bytes())
        pixels = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", "crop=2:2,format=rgb24", "-f", "rawvideo", "pipe:1",
        ], input=overlap)
        self.assertEqual(len(pixels), continuity.OVERLAP * 2 * 2 * 3)
        self.assertTrue(all(blue > 200 for blue in pixels[2::3]))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_webm_without_duration_does_not_continue_its_opening(self):
        clip = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:r=24:d=4",
            "-c:v", "libvpx-vp9", "-live", "1", "-f", "webm", "pipe:1",
        ])
        with self.assertRaises(HTTPException) as bad:
            continuity.prepare_overlap("video/webm", clip)
        self.assertIn("no indica su duración", bad.exception.detail)
