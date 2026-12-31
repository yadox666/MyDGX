from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend import gateway, gateway_catalog, main
from backend.model_cards import BENCHMARK_CARDS, CARDS, MODEL_FACTS, curated_model_card
from backend.model_profiles import MMS_PROFILE, PROFILES

TIEL = "peculiar-ragdoll/Cyber-Tiel-Coder-35B-A3B-GGUF"
BASE = {"id": "primary", "engine": "llama.cpp", "task": "chat", "jinja": 1, "reasoning_off": 1}
ROUTES = {
    "tiel": {
        **BASE, "name": "Tiel", "model_ref": "tiel", "model_repo": TIEL, "task": "vision",
        "model_filename": "Cyber-Tiel-Coder-35B-A3B-UD-Q5_K_XL.gguf",
        "model_file": "/private/place/Cyber-Tiel-Coder-35B-A3B-UD-Q5_K_XL.gguf",
        "input_modalities": ["text", "image"], "context_size": 32768,
    },
    "unknown": {**BASE, "name": "X", "engine": "openai-compatible", "model_ref": "in-house", "endpoint_url": "http://10.0.0.9:9"},
    "voice": {
        **BASE, "name": "Voz", "engine": "openai-compatible", "model_ref": "somewhere", "task": "tts",
        "output_modalities": ["audio"],
    },
}
CLASSIC = {
    "id", "object", "created", "owned_by", "name", "display_name", "task", "input_modalities",
    "output_modalities", "context_length", "capabilities",
}


class GatewayCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        original = main.db.path
        main.db.path = Path(directory.name) / "catalog.db"
        self.addCleanup(setattr, main.db, "path", original)
        main.db.initialize()
        gateway_catalog._cache.clear()
        self.addCleanup(gateway_catalog._cache.clear)

    def get(self, path: str = "/v1/models", routes: dict | None = None, language: str = "es") -> dict:
        async def loaded(alias: str | None = None) -> tuple[dict, dict]:
            return {"id": "p"}, routes or ROUTES

        with (
            patch.object(main.settings, "gateway_api_key", None),
            patch.object(gateway, "loaded_routes", new=AsyncMock(side_effect=loaded)),
            TestClient(gateway.app, base_url="http://127.0.0.1:4000", client=("127.0.0.1", 50000)) as client,
        ):
            response = client.get(path, headers={"Accept-Language": language})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_every_model_has_a_description_and_the_classic_fields_stay(self) -> None:
        payload = self.get()
        self.assertEqual(payload["object"], "list")
        listed = {item["id"]: item for item in payload["data"]}
        self.assertEqual(set(listed), set(ROUTES))
        for item in listed.values():
            self.assertLessEqual(CLASSIC, set(item))
            self.assertIsInstance(item["description"], str)
            self.assertTrue(item["description"])
            self.assertNotIn("info", item)
        tiel = listed["tiel"]
        self.assertEqual(tiel["context_length"], 32768)
        self.assertEqual(tiel["architecture"]["modality"], "text+image->text")
        self.assertIn("tools", tiel["supported_parameters"])
        self.assertNotIn("supported_parameters", listed["voice"])
        card = tiel["model_card"]
        self.assertEqual((card["parameters_b"], card["active_parameters_b"]), (35.0, 3.0))
        self.assertEqual(card["specialties"], ["coding", "cyber"])
        self.assertIs(card["uncensored"], True)
        self.assertIn("Abliteración", card["uncensored_method"])
        self.assertIn("exploit-db", card["training_data"])
        self.assertIs(card["tool_calling"], True)
        self.assertIn("Especialidad: Programar como agente", tiel["description"])
        self.assertEqual(listed["voice"]["description"], "Convierte texto en voz.")

    def test_single_model_matches_the_list_and_follows_the_language(self) -> None:
        listed = next(item for item in self.get(language="en")["data"] if item["id"] == "tiel")
        single = self.get("/v1/models/tiel", language="en")
        for key in ("description", "architecture", "supported_parameters", "model_card"):
            self.assertEqual(single[key], listed[key])
        self.assertIn("agentic coding", single["description"])
        self.assertIn("Abliteration", single["model_card"]["uncensored_method"])

    def test_paths_and_endpoints_are_not_published(self) -> None:
        text = json.dumps(self.get())
        self.assertNotIn("/private/place", text)
        self.assertNotIn("10.0.0.9", text)

    def test_a_failing_card_never_breaks_the_list(self) -> None:
        with patch.object(gateway_catalog, "_build", side_effect=RuntimeError("boom")):
            listed = {item["id"]: item for item in self.get()["data"]}
        self.assertEqual(set(listed), set(ROUTES))
        self.assertLessEqual(CLASSIC, set(listed["tiel"]))
        self.assertNotIn("model_card", listed["tiel"])

    def test_hub_text_is_plain_and_generated_text_is_skipped(self) -> None:
        def store(repo: str, text: str, source: str) -> None:
            main.db.execute(
                "INSERT INTO model_descriptions(source,source_id,revision,description,metadata_json,fetched_at) "
                "VALUES('huggingface',?,'main',?,?,'2026-12-31')",
                (repo, text, json.dumps({
                    "license": "mit", "base_model": ["org/base"], "_mydgx_description_source": source,
                })),
            )

        prose = "<script>x()</script>A **small** [assistant](https://example.com) that answers questions about cooking and recipes."
        store("org/plain", f"# Title\n\n{prose}", "huggingface_readme")
        store("org/generated", "Descripción generada automáticamente por MyDGX a partir de los metadatos públicos.", "generated_public_metadata")
        routes = {name: {**BASE, "name": name, "model_ref": name, "model_repo": f"org/{name}"} for name in ("plain", "generated")}
        listed = {item["id"]: item for item in self.get(routes=routes)["data"]}
        self.assertIn("A small assistant that answers", listed["plain"]["description"])
        self.assertNotIn("<script", listed["plain"]["description"])
        self.assertEqual(listed["plain"]["model_card"]["license"], "mit")
        self.assertEqual(listed["plain"]["model_card"]["base_model"], "org/base")
        self.assertEqual(listed["generated"]["description"], "Modelo de chat y texto.")

    def test_user_comfyui_models_keep_their_repository_private(self) -> None:
        choice = {
            "id": "mine", "name": "Mío", "user": True, "repo": "someone/private-lora", "license": "other",
            "description": {"es": "", "en": ""},
        }
        route = {
            "engine": "comfyui", "task": "image-generation", "model_ref": "mine", "name": "ComfyUI · Mío",
            "output_modalities": ["image"],
        }
        with patch.object(gateway_catalog, "comfyui_model_choice", return_value=choice):
            payload = self.get(routes={"comfyui-image:mine": route})
        self.assertNotIn("private-lora", json.dumps(payload))
        self.assertEqual(payload["data"][0]["description"], "Genera imágenes.")

    def test_real_catalog_text_keeps_underscores_and_tags(self) -> None:
        text = "Usa moss_xvstyle y <Picture 1> como referencia."
        choice = {"id": "z", "license": "MIT", "size_gb": 3, "description": {"es": text, "en": text}}
        route = {"engine": "comfyui", "task": "video-generation", "model_ref": "other-name", "model_alias": "z", "name": "Z"}
        with patch.object(gateway_catalog, "comfyui_model_choice", side_effect=lambda kind, name: choice if name == "z" else None):
            item = self.get(routes={"z": route})["data"][0]
        self.assertEqual(item["description"], f"Genera vídeo. {text}")
        self.assertEqual(item["model_card"], {"license": "MIT", "size_gb": 3})

    def test_installed_models_do_not_carry_installation_notes(self) -> None:
        pattern = re.compile(r"HF_TOKEN|MiB|\d MB\b|Recomendado|Recommended|solicita acceso|request access|ComfyUI ≥")
        for kind in ("image", "video"):
            for choice in main.comfyui_model_catalog(kind)["models"]:
                for text in choice["description"].values():
                    kept = gateway_catalog._without_install_notes(text)
                    self.assertGreater(len(kept), 40, choice["id"])
                    self.assertIsNone(pattern.search(kept), (choice["id"], kept))

    def test_named_license_and_published_parameters_replace_vague_values(self) -> None:
        self.assertEqual(gateway_catalog._license({"license": "other", "license_name": "qwen-research"}), "qwen-research")
        self.assertEqual(gateway_catalog._license({"license": "other"}), "other")
        repo = "bartowski/huihui-ai_Qwen3-Coder-Next-abliterated-GGUF"
        route = {**BASE, "name": "c", "model_ref": "c", "model_repo": repo}
        with patch.object(gateway_catalog, "estimated_parameter_counts", return_value=(80.1, None, True)):
            card = self.get(routes={"c": route})["data"][0]["model_card"]
        self.assertEqual((card["parameters_b"], card["active_parameters_b"]), (80.0, 3.0))
        self.assertNotIn("parameters_estimated", card)

    def test_quantized_copies_share_the_original_card(self) -> None:
        route = {**BASE, "name": "bge", "model_ref": "bge-m3", "model_repo": "gpustack/bge-m3-GGUF", "task": "embeddings"}
        item = self.get(routes={"bge-m3": route})["data"][0]
        self.assertIn("BAAI", item["description"])
        self.assertNotIn("supported_parameters", item)

    def test_a_generic_stored_specialty_does_not_hide_the_reviewed_one(self) -> None:
        repo = "mmp2055/Qwen3.5-35B-A3B-uncensored-bughunter-v8"
        route = {**BASE, "name": "bh", "model_ref": "bh", "model_repo": repo}
        for stored, expected in ((["general"], ["cyber"]), (["coding"], ["coding"])):
            gateway_catalog._cache.clear()
            main.save_model_specialty_assignments({f"huggingface:{repo.casefold()}": stored})
            self.assertEqual(self.get(routes={"bh": route})["data"][0]["model_card"]["specialties"], expected)

    def test_facts_belong_to_a_card_and_have_both_languages(self) -> None:
        for repo, facts in MODEL_FACTS.items():
            self.assertIsNotNone(curated_model_card(repo), repo)
            if facts["method"]:
                self.assertEqual(len(facts["method"]), 2, repo)
                self.assertTrue(all(facts["method"]), repo)

    def test_every_card_and_catalog_model_has_a_complete_profile(self) -> None:
        catalog = {f"comfyui:{item['id']}" for kind in ("image", "video") for item in main.comfyui_model_catalog(kind)["models"]}
        # Paramita is a RAGKit project, not a model with training of its own.
        self.assertEqual((set(CARDS) | set(BENCHMARK_CARDS) | catalog) - set(PROFILES), {"huggingface:paramita"})
        self.assertEqual(set(PROFILES) - set(CARDS) - set(BENCHMARK_CARDS) - catalog, set())
        for key, profile in [*PROFILES.items(), ("mms", MMS_PROFILE)]:
            for name in ("specialization", "training", "tools_note"):
                text = profile[name]
                if text is None and name == "tools_note":
                    self.assertIsNotNone(profile["tools"], key)
                    continue
                self.assertEqual(len(text), 2, key)
                for value in text:
                    self.assertTrue(value and not value.endswith("."), key)
            category = (CARDS.get(key) or BENCHMARK_CARDS.get(key) or {}).get("category")
            if category in {"text", "code", "vision"} and profile["tools"] is False:
                self.assertIsNotNone(profile["tools_note"], key)

    def test_dashboard_card_lists_the_profile(self) -> None:
        text = curated_model_card("terrorswift/REDCELL-26B-A4B-OSINT-Cyber-APEX-GGUF")["description"]
        self.assertIn("- **Datos de entrenamiento:** Unos 6.500 ejemplos", text)
        self.assertIn("- **Llamada a herramientas:** Sí", text)
        self.assertNotIn("herramientas", curated_model_card("SWivid/F5-TTS")["description"])


if __name__ == "__main__":
    unittest.main()
