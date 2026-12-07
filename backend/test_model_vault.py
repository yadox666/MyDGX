"""Unit tests for removable-volume model vault helpers."""

from __future__ import annotations

import json
import sqlite3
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
            {
                "repo_id": "org/ok",
                "size": 10,
                "formats": ["GGUF"],
                "quantizations": ["Q4_K_M"],
                "tasks": ["chat"],
                "pipeline_tag": "text-generation",
                "configuration": {"model_type": "qwen2"},
                "file_count": 3,
                "downloaded_at": "2026-01-01T00:00:00+00:00",
            },
            {"repo_id": "../evil", "size": 1, "formats": []},
        ])
        self.assertEqual([item["repo_id"] for item in items], ["org/ok"])
        self.assertEqual(items[0]["quantizations"], ["Q4_K_M"])
        self.assertEqual(items[0]["file_count"], 3)
        self.assertEqual(items[0]["model_type"], "qwen2")
        self.assertNotIn("path", items[0])

    def test_shared_hub_blob_and_companion_are_copied(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mount = root / "usb"
            mount.mkdir()
            hub = root / "hub"
            blob = hub / "blobs" / "ab" / "abc123"
            blob.parent.mkdir(parents=True)
            blob.write_bytes(b"shared-weights")
            embed = hub / "models--org--embed"
            snap = embed / "snapshots" / "rev"
            snap.mkdir(parents=True)
            (snap / "model.safetensors").symlink_to(blob)
            (snap / "config.json").write_text("{}", encoding="utf-8")
            main = hub / "models--org--main" / "snapshots" / "rev"
            main.mkdir(parents=True)
            (main / "config.json").write_text('{"kind":"main"}', encoding="utf-8")
            (main / "dflash2").mkdir()
            (main / "dflash2" / "draft.safetensors").write_bytes(b"bundled-draft")
            draft = hub / "models--org--draft" / "snapshots" / "rev"
            draft.mkdir(parents=True)
            (draft / "config.json").write_text('{"kind":"dflash"}', encoding="utf-8")
            outside = root / "secret.bin"
            outside.write_bytes(b"nope")
            (snap / "tokenizer.json").symlink_to(outside)
            models = [
                {"repo_id": "org/embed", "size": 1, "formats": ["Safetensors"], "revision": "rev"},
                {"repo_id": "org/main", "size": 1, "formats": ["Safetensors"], "revision": "rev"},
                {"repo_id": "org/draft", "size": 1, "formats": ["Safetensors"], "revision": "rev"},
            ]
            profiles = [{
                "id": "p1", "name": "Main", "engine": "vllm", "model_repo": "org/main",
                "model_ref": "main", "mmproj_repo": "org/mmproj",
                "draft_filename": "dflash2/draft.safetensors", "vllm_recipe": "cyber-frost-35b-nvfp4-dflash2",
                "flash_attention": 1, "additional_models_json": "[]",
            }]
            with patch.object(model_vault, "is_allowed_mount", return_value=True):
                with self.assertRaises(ValueError):
                    model_vault.export_vault(
                        mountpoint=str(mount), repo_ids=["org/embed"], hub_dir=hub,
                        local_models=models, profiles=[], specialties={}, model_settings={},
                        hf_pins=[], vllm_recipes=None,
                    )
                (snap / "tokenizer.json").unlink()
                manifest = model_vault.export_vault(
                    mountpoint=str(mount), repo_ids=["org/main"], hub_dir=hub,
                    local_models=models, profiles=profiles, specialties={"huggingface:org/main": ["cyber"]},
                    model_settings={"org/main": {"spec_type": "draft-dflash"}},
                    hf_pins=[{"repo_id": "org/main", "filename": "config.json", "revision": "rev"}],
                    vllm_recipes=None,
                    dependencies={"org/main": ["org/draft", "org/missing"]},
                )
            vault_hub = mount / model_vault.VAULT_DIRNAME / "huggingface" / "hub"
            self.assertEqual((vault_hub / "models--org--main" / "snapshots" / "rev" / "dflash2" / "draft.safetensors").read_bytes(), b"bundled-draft")
            self.assertEqual((vault_hub / "models--org--draft" / "snapshots" / "rev" / "config.json").read_text(encoding="utf-8"), '{"kind":"dflash"}')
            self.assertEqual(manifest["models"][1]["dependency_of"], "org/main")
            self.assertEqual(manifest["missing_dependencies"], [{"repo_id": "org/missing", "dependency_of": "org/main"}])
            saved = json.loads((mount / model_vault.VAULT_DIRNAME / "configs" / "profiles.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["profiles"][0]["draft_filename"], "dflash2/draft.safetensors")
            self.assertEqual(saved["profiles"][0]["vllm_recipe"], "cyber-frost-35b-nvfp4-dflash2")
            kept = hub / "models--org--embed"
            (kept / "stay.txt").write_text("current", encoding="utf-8")
            with patch.object(model_vault, "is_allowed_mount", return_value=True):
                model_vault.export_vault(
                    mountpoint=str(mount), repo_ids=["org/embed"], hub_dir=hub,
                    local_models=models, profiles=[], specialties={}, model_settings={},
                    hf_pins=[], vllm_recipes=None,
                )
                restored = root / "restored-hub"
                model_vault.import_vault(mountpoint=str(mount), repo_ids=["org/embed"], hub_dir=restored)
            copied = restored / "models--org--embed" / "snapshots" / "rev" / "model.safetensors"
            self.assertEqual(copied.read_bytes(), b"shared-weights")
            self.assertFalse(copied.is_symlink())

    def test_failed_restore_leaves_the_current_tree(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hub = root / "hub"
            source = hub / "models--org--demo" / "snapshots" / "rev"
            source.mkdir(parents=True)
            (source / "model.safetensors").write_bytes(b"new")
            destination = root / "live" / "models--org--demo"
            destination.mkdir(parents=True)
            (destination / "stay.txt").write_text("current", encoding="utf-8")
            with patch.object(model_vault, "copy_tree", side_effect=OSError("full")):
                with self.assertRaises(OSError):
                    model_vault._copy_repo(source.parent.parent, destination, hub)
            self.assertEqual((destination / "stay.txt").read_text(encoding="utf-8"), "current")
            self.assertFalse(any(destination.parent.glob(".mydgx-incoming-*")))

    def test_saved_profile_returns_on_restore(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.execute(
            """
            CREATE TABLE profiles (
                id TEXT PRIMARY KEY, name TEXT UNIQUE, engine TEXT NOT NULL,
                model_repo TEXT, model_ref TEXT, port INTEGER, context_size INTEGER,
                active INTEGER, draft_filename TEXT, vllm_recipe TEXT, flash_attention INTEGER
            )
            """
        )
        connection.execute(
            "INSERT INTO profiles VALUES ('p1','Main','vllm','org/main','main',8001,8192,0,'','',1)"
        )
        saved = [{
            "id": "p1", "name": "Main", "engine": "vllm", "model_repo": "org/main",
            "model_ref": "main", "port": 8003, "context_size": 131072, "active": 1,
            "draft_filename": "dflash2/draft.safetensors",
            "vllm_recipe": "cyber-frost-35b-nvfp4-dflash2", "flash_attention": 1,
        }, {
            "id": "other", "name": "Other", "engine": "vllm", "model_repo": "org/other",
            "model_ref": "other", "port": 1, "context_size": 1, "active": 0,
        }]
        result = model_vault.apply_saved_profiles(connection, saved, {"org/main"})
        connection.commit()
        row = connection.execute(
            "SELECT port, draft_filename, vllm_recipe, active FROM profiles WHERE id='p1'"
        ).fetchone()
        self.assertEqual(result["profiles"], 1)
        self.assertEqual(row, (8003, "dflash2/draft.safetensors", "cyber-frost-35b-nvfp4-dflash2", 1))
        self.assertIsNone(connection.execute("SELECT id FROM profiles WHERE id='other'").fetchone())


if __name__ == "__main__":
    unittest.main()
