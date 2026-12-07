from __future__ import annotations

import unittest

from backend.i18n import push_request_language, reset_request_language
from backend.model_cards import BENCHMARK_CARDS, CARDS, CATEGORIES, SPECIALTIES, curated_model_card


class ModelCardTests(unittest.TestCase):
    def test_every_card_has_a_real_category_and_both_languages(self) -> None:
        self.assertGreaterEqual(len(CARDS), 69)
        for repo_id, card in CARDS.items():
            self.assertIn(card["category"], CATEGORIES, repo_id)
            self.assertTrue(set(card["specialties"]) <= SPECIALTIES, repo_id)
            self.assertGreater(len(card["es"]), 80, repo_id)
            self.assertGreater(len(card["en"]), 80, repo_id)
            if card["category"] in {"text", "code", "vision"}:
                self.assertTrue(card["specialties"], repo_id)
            else:
                self.assertEqual(card["specialties"], (), repo_id)
        for key, card in BENCHMARK_CARDS.items():
            self.assertIn(card["category"], CATEGORIES, key)
            self.assertTrue(set(card["specialties"]) <= SPECIALTIES, key)
            self.assertGreater(len(card["es"]), 80, key)
            self.assertTrue(card.get("author"), key)

    def test_known_models_keep_the_researched_category(self) -> None:
        self.assertEqual(CARDS["openai/privacy-filter"]["category"], "privacy")
        self.assertEqual(CARDS["openai/whisper-large-v3-turbo"]["category"], "audio")
        self.assertEqual(CARDS["BAAI/bge-m3"]["category"], "embeddings")
        self.assertEqual(CARDS["BAAI/bge-reranker-v2-m3"]["category"], "embeddings")
        self.assertEqual(CARDS["Comfy-Org/MiniMax-H3"]["category"], "video")
        self.assertEqual(CARDS["TenStrip/10Eros-Max"]["category"], "video")
        self.assertEqual(CARDS["fishaudio/s2-pro"]["category"], "audio")
        self.assertEqual(CARDS["ggml-org/medgemma-2-26B-A4B-it-GGUF"]["specialties"], ("medical",))
        self.assertEqual(CARDS["mmp2055/Qwen3.8-27B-Uncensored-bughunter-v7"]["specialties"], ("cyber",))
        self.assertEqual(CARDS["unsloth/Kimi-Dev-72B-GGUF"]["category"], "code")
        self.assertIn("coding", CARDS["peculiar-ragdoll/Cyber-Tiel-Coder-35B-A3B-GGUF"]["specialties"])
        self.assertIn("cyber", CARDS["peculiar-ragdoll/Cyber-Tiel-Coder-35B-A3B-GGUF"]["specialties"])

    def test_the_page_uses_the_language_of_the_request(self) -> None:
        token = push_request_language("en")
        try:
            card = curated_model_card("openai/whisper-large-v3-turbo")
        finally:
            reset_request_language(token)
        self.assertIsNotNone(card)
        assert card is not None
        self.assertIn("OpenAI", card["description"])
        self.assertNotIn("reconocedor", card["description"])
        self.assertEqual(card["category"], "audio")


if __name__ == "__main__":
    unittest.main()
