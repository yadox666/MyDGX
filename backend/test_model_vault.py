"""Unit tests for removable-volume model vault helpers."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import model_vault


class ModelVaultTests(unittest.TestCase):
    def test_hub_folder_roundtrip(self) -> None:
        self.assertEqual(model_vault.hub_folder_name("Blackfrost-AI/Cyber-Frost-35B-NVFP4"), "models--Blackfrost-AI--Cyber-Frost-35B-NVFP4")
        self.assertEqual(model_vault.repo_from_hub_folder("models--org--model"), "org/model")

    def test_rejects_system_mounts(self) -> None:
        self.assertFalse(model_vault.is_allowed_mount("/"))
        self.assertFalse(model_vault.is_allowed_mount("/home"))
        self.assertFalse(model_vault.is_allowed_mount("/snap/foo"))

    def test_export_and_import_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mount = root / "usb"
            mount.mkdir(parents=True)
            hub = root / "hub"
            source = hub / "models--org--demo"
            (source / "snapshots" / "abc").mkdir(parents=True)
            weight = source / "snapshots" / "abc" / "model.safetensors"
            weight.write_bytes(b"weights-demo")
            (source / "refs").mkdir()
            (source / "refs" / "main").write_text("abc", encoding="utf-8")

            models = [{
                "repo_id": "org/demo",
                "size": weight.stat().st_size,
                "formats": ["Safetensors"],
                "revision": "abc",
                "path": str(source),
            }]
            profiles = [{
                "id": "p1",
                "name": "Demo",
                "engine": "vllm",
                "model_repo": "org/demo",
                "model_ref": "demo",
                "runtime_backend": "managed",
                "vllm_recipe": "custom",
            }]
            with patch.object(model_vault, "is_allowed_mount", return_value=True):
                manifest = model_vault.export_vault(
                    mountpoint=str(mount),
                    repo_ids=["org/demo"],
                    hub_dir=hub,
                    local_models=models,
                    profiles=profiles,
                    specialties={"huggingface:org/demo": ["cyber"]},
                    model_settings={"org/demo": {"context_size": 8192}},
                    hf_pins=[{"repo_id": "org/demo", "filename": "model.safetensors", "revision": "abc"}],
                    vllm_recipes={"version": 1, "recipes": []},
                )
                vault = mount / model_vault.VAULT_DIRNAME
                self.assertTrue((vault / "manifest.json").is_file())
                self.assertEqual(manifest["schema"], model_vault.SCHEMA)
                self.assertEqual(len(manifest["models"]), 1)
                self.assertTrue((vault / "huggingface" / "hub" / "models--org--demo" / "snapshots" / "abc" / "model.safetensors").is_file())
                configs = json.loads((vault / "configs" / "profiles.json").read_text(encoding="utf-8"))
                self.assertEqual(configs["profiles"][0]["model_repo"], "org/demo")

                restored_hub = root / "hub-restored"
                result = model_vault.import_vault(
                    mountpoint=str(mount),
                    repo_ids=["org/demo"],
                    hub_dir=restored_hub,
                )
            self.assertEqual(result["restored"], ["org/demo"])
            restored = restored_hub / "models--org--demo" / "snapshots" / "abc" / "model.safetensors"
            self.assertEqual(restored.read_bytes(), b"weights-demo")

    def test_inventory_filters_invalid_repos(self) -> None:
        items = model_vault.inventory_models([
            {"repo_id": "org/ok", "size": 10, "formats": ["GGUF"]},
            {"repo_id": "../evil", "size": 1, "formats": []},
        ])
        self.assertEqual([item["repo_id"] for item in items], ["org/ok"])


if __name__ == "__main__":
    unittest.main()
