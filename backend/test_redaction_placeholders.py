from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "services" / "privacy-filter" / "placeholders.py"
_spec = importlib.util.spec_from_file_location("privacy_placeholders", _PATH)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
index_redaction = _module.index_redaction


class PlaceholderTests(unittest.TestCase):
    def test_the_same_value_reuses_one_marker_and_a_new_value_gets_the_next(self) -> None:
        source = "Ana y Ana vieron a Luis."
        redacted, spans = index_redaction(source, [
            {"label": "private_person", "start": 0, "end": 3},
            {"label": "private_person", "start": 6, "end": 9},
            {"label": "private_person", "start": 19, "end": 23},
        ])
        self.assertEqual(redacted, "<PRIVATE_PERSON_1> y <PRIVATE_PERSON_1> vieron a <PRIVATE_PERSON_2>.")
        self.assertEqual([span["placeholder"] for span in spans], ["<PRIVATE_PERSON_1>", "<PRIVATE_PERSON_1>", "<PRIVATE_PERSON_2>"])
        self.assertNotIn("text", spans[0])

    def test_known_secrets_get_a_type_and_a_card_does_not_keep_its_digits(self) -> None:
        source = "Clave AKIAIOSFODNN7EXAMPLE y otra AKIAIOSFODNN7EXAMPLE. Tarjeta 4111 1111 1111 1111."
        redacted, spans = index_redaction(source, [])
        self.assertEqual(redacted, "Clave <AWS_KEY_1> y otra <AWS_KEY_1>. Tarjeta <CARD_1>.")
        self.assertEqual(spans[0]["label"], "aws_key")
        self.assertEqual(spans[2]["label"], "card")
        self.assertNotIn("4111", redacted)
        self.assertNotIn("AKIA", redacted)

    def test_a_model_span_that_is_a_credential_is_relabeled(self) -> None:
        source = "token ghp_abcdefghijklmnopqrstuvwxyz0123456789"
        redacted, spans = index_redaction(source, [{"label": "account_number", "start": 6, "end": len(source)}])
        self.assertEqual(redacted, "token <GITHUB_TOKEN_1>")
        self.assertEqual(spans[0]["label"], "github_token")


if __name__ == "__main__":
    unittest.main()
