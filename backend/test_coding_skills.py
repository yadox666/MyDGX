from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import backend.coding_skills as skills
from backend.i18n import translate_payload, translate_text
from backend.main import app, settings


SKILL = """---
name: demo-skill
description: Keeps a character sheet for a story.
---

# Demo

Stay inside the project.
"""


def skill_zip(name: str = "demo-skill", markdown: str = SKILL, extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{name}/SKILL.md", markdown)
        for path, data in (extra or {}).items():
            archive.writestr(f"{name}/{path}", data)
    return buffer.getvalue()


class CodingSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Path(self.directory.name) / "coding-skills.json"
        self.environment = patch.dict(os.environ, {"MYDGX_CODING_SKILLS_FILE": str(self.store)})
        self.environment.start()

    def tearDown(self) -> None:
        self.environment.stop()
        self.directory.cleanup()

    def test_a_zip_is_stored_disabled_and_the_bundle_waits_until_it_is_enabled(self) -> None:
        ids = skills.import_zip(skill_zip())
        self.assertEqual(ids, ["demo-skill"])
        stored = skills.get_skill("demo-skill")
        self.assertFalse(stored["opencode"] or stored["claude"])
        self.assertEqual(stored["invoke"], "manual")
        self.assertNotIn("demo-skill", [item["id"] for item in skills.bundle("claude")["skills"]])
        skills.update_skill("demo-skill", skills.SkillUpdate(
            markdown=SKILL, categories=["writing"], opencode=False, claude=True, invoke="manual",
        ))
        bundle = skills.bundle("claude")
        demo = next(item for item in bundle["skills"] if item["id"] == "demo-skill")
        text = __import__("base64").b64decode(demo["files"][0]["content_base64"]).decode()
        self.assertIn("Only when the user explicitly asks", text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertNotIn("disable-model-invocation", skills.get_skill("demo-skill")["markdown"])

    def test_a_zip_cannot_escape_or_carry_a_private_key(self) -> None:
        slipped = io.BytesIO()
        with zipfile.ZipFile(slipped, "w") as archive:
            archive.writestr("../SKILL.md", SKILL)
        with self.assertRaises(skills.SkillError):
            skills.import_zip(slipped.getvalue())
        secret = SKILL.replace("Stay inside the project.", "-----BEGIN PRIVATE KEY-----\nsecret\n-----END PRIVATE KEY-----")
        with self.assertRaises(skills.SkillError):
            skills.import_zip(skill_zip(markdown=secret))
        with self.assertRaises(skills.SkillError):
            skills.assert_public_https("https://user:token@github.com/a/b")
        with self.assertRaises(skills.SkillError):
            skills.assert_public_https("https://127.0.0.1/SKILL.md")
        with self.assertRaises(skills.SkillError):
            skills.assert_public_https("http://github.com/a/b/SKILL.md")

    def test_a_github_url_imports_the_pinned_commit_and_stays_off(self) -> None:
        blob = io.BytesIO()
        with __import__("tarfile").open(fileobj=blob, mode="w:gz") as archive:
            data = SKILL.encode()
            info = __import__("tarfile").TarInfo("demo-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/SKILL.md")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        sha = "a" * 40

        def fetch(url: str) -> bytes:
            if "/commits/" in url:
                return json.dumps({"sha": sha}).encode()
            if url.endswith(f"/tar.gz/{sha}"):
                return blob.getvalue()
            raise AssertionError(url)

        with patch.object(skills, "assert_public_https", side_effect=lambda url: url):
            ids = skills.import_url("https://github.com/someone/demo", fetch=fetch)
        self.assertEqual(ids, ["demo-skill"])
        stored = skills.get_skill("demo-skill")
        self.assertEqual(stored["revision"], sha)
        self.assertFalse(stored["claude"])

    def test_the_tray_directory_replaces_only_the_skills_it_installed(self) -> None:
        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / "scripts"))
        spec = importlib.util.spec_from_file_location("opencode_workspace_skills", root / "scripts" / "opencode_workspace.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            target = Path(directory) / "skills"
            (source / "demo-skill").mkdir(parents=True)
            (source / "demo-skill" / "SKILL.md").write_text(SKILL, encoding="utf-8")
            link = source / "demo-skill" / "escape"
            link.symlink_to("/etc/passwd")
            target.mkdir()
            (target / "old-skill").mkdir()
            (target / "kept-by-hand").mkdir()
            (target / module.SKILLS_LEDGER).write_text(json.dumps({"names": ["old-skill"]}), encoding="utf-8")
            with patch.dict(os.environ, {"MYDGX_SKILLS_DIR": str(source)}):
                module.install_skills(target)
            self.assertTrue((target / "demo-skill" / "SKILL.md").is_file())
            self.assertFalse((target / "demo-skill" / "escape").exists())
            self.assertFalse((target / "old-skill").exists())
            self.assertTrue((target / "kept-by-hand").is_dir())

    def test_skill_errors_and_the_page_have_english(self) -> None:
        samples = {
            "Skill desconocido": "Unknown skill",
            "demo.md supera el tamaño permitido": "demo.md exceeds the allowed size",
            "notas.txt: compresión anómala": "notas.txt: abnormal compression",
            "La descarga respondió 404": "The download responded 404",
        }
        for source, english in samples.items():
            self.assertEqual(translate_text(source, "en"), english)
        kept = translate_payload(
            {"description": "Skill desconocido", "markdown": "Skill desconocido"},
            "en",
            "/api/coding-skills/demo",
        )
        self.assertEqual(kept["description"], "Skill desconocido")
        self.assertEqual(kept["markdown"], "Skill desconocido")
        frontend = json.loads((Path(__file__).resolve().parents[1] / "frontend" / "src" / "locales" / "en.json").read_text(encoding="utf-8"))
        for key in ("Skills", "Ver HTML", "Solo si lo pido", "Ciber", "Importar URL"):
            self.assertIn(key, frontend)
            self.assertNotEqual(frontend[key], "")

    def test_the_api_rejects_a_bad_zip_and_documents_the_routes(self) -> None:
        settings.trusted_hosts = "testserver"
        with TestClient(app) as client:
            imported = client.post(
                "/api/coding-skills/import",
                files={"file": ("skills.zip", skill_zip(), "application/zip")},
            )
            self.assertEqual(imported.status_code, 200, imported.text)
            refused = client.post(
                "/api/coding-skills/import",
                files={"file": ("skills.zip", b"not a zip", "application/zip")},
            )
            self.assertEqual(refused.status_code, 400)
        for language in ("es", "en"):
            text = (Path(__file__).resolve().parents[1] / "docs" / language / "api.md").read_text(encoding="utf-8")
            self.assertIn("| GET | `/api/coding-skills/bundle` |", text)


if __name__ == "__main__":
    unittest.main()
