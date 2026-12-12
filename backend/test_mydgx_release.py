"""Unit tests for MyDGX self-update helpers (no network)."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import httpx

from backend import mydgx_release


class MyDGXReleaseTests(unittest.TestCase):
    def test_compare_versions(self) -> None:
        self.assertEqual(mydgx_release.compare_versions("0.4.8", "0.4.12"), -1)
        self.assertEqual(mydgx_release.compare_versions("0.4.12", "0.4.12"), 0)
        self.assertEqual(mydgx_release.compare_versions("0.5.0", "0.4.12"), 1)

    def test_newest_release_requires_gnome_zip_and_sha(self) -> None:
        releases = [
            {
                "tag_name": "tray-v0.4.9",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.9",
                "body": "notes",
                "assets": [
                    {
                        "name": "MyDGXTray-0.4.9-macos-universal.zip",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.9/mac.zip",
                    },
                ],
            },
            {
                "tag_name": "tray-v0.4.8",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.8",
                "body": "ok",
                "assets": [
                    {
                        "name": "MyDGXTray-0.4.8-gnome.zip",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.8/MyDGXTray-0.4.8-gnome.zip",
                    },
                    {
                        "name": "MyDGXTray-0.4.8-gnome.zip.sha256",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.8/MyDGXTray-0.4.8-gnome.zip.sha256",
                    },
                ],
            },
            {
                "tag_name": "tray-v0.4.10",
                "draft": False,
                "prerelease": True,
                "html_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.10",
                "assets": [],
            },
            {
                "tag_name": "tray-v0.4.7",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.7",
                "body": "older",
                "published_at": "2025-01-01T00:00:00Z",
                "assets": [
                    {
                        "name": "MyDGXTray-0.4.7-gnome.zip",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.7/MyDGXTray-0.4.7-gnome.zip",
                    },
                    {
                        "name": "MyDGXTray-0.4.7-gnome.zip.sha256",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.7/MyDGXTray-0.4.7-gnome.zip.sha256",
                    },
                ],
            },
        ]
        newest = mydgx_release.newest_release(releases)
        self.assertIsNotNone(newest)
        assert newest is not None
        self.assertEqual(newest["version"], "0.4.8")
        self.assertEqual(newest["tag"], "tray-v0.4.8")
        listed = mydgx_release.list_releases(releases)
        self.assertEqual([item["version"] for item in listed], ["0.4.8", "0.4.7"])
        summary = mydgx_release.release_summary(listed[0], installed_version="0.4.7")
        self.assertTrue(summary["newer_than_installed"])
        self.assertFalse(summary["is_installed"])
        self.assertEqual(summary["notes_preview"], "ok")

    def test_changelog_for_version_uses_previous_tag(self) -> None:
        catalog = [
            {
                "tag_name": "tray-v0.4.9",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.9",
                "body": "Nine notes",
                "assets": [
                    {
                        "name": "MyDGXTray-0.4.9-gnome.zip",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.9/MyDGXTray-0.4.9-gnome.zip",
                    },
                    {
                        "name": "MyDGXTray-0.4.9-gnome.zip.sha256",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.9/MyDGXTray-0.4.9-gnome.zip.sha256",
                    },
                ],
            },
            {
                "tag_name": "tray-v0.4.8",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.8",
                "body": "Eight",
                "assets": [
                    {
                        "name": "MyDGXTray-0.4.8-gnome.zip",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.8/MyDGXTray-0.4.8-gnome.zip",
                    },
                    {
                        "name": "MyDGXTray-0.4.8-gnome.zip.sha256",
                        "browser_download_url": "https://github.com/yadox666/MyDGX/releases/download/tray-v0.4.8/MyDGXTray-0.4.8-gnome.zip.sha256",
                    },
                ],
            },
        ]
        fake_commits = [
            {
                "sha": "abcdef1234567890",
                "html_url": "https://github.com/yadox666/MyDGX/commit/abcdef1234567890",
                "commit": {
                    "message": "Fix tray update flow\n\nDetails",
                    "author": {"name": "dev", "date": "2026-01-01T00:00:00Z"},
                },
                "author": {"login": "yadox666"},
            }
        ]
        summary = mydgx_release._commit_summary(fake_commits[0])
        assert summary is not None
        with mock.patch.object(mydgx_release, "fetch_commits_between", return_value=[summary]) as compare:
            log = mydgx_release.changelog_for_version("0.4.9", releases=catalog, client=mock.Mock())
        self.assertEqual(log["version"], "0.4.9")
        self.assertEqual(log["base_tag"], "tray-v0.4.8")
        self.assertEqual(log["notes"], "Nine notes")
        self.assertEqual(log["commit_count"], 1)
        self.assertEqual(log["commits"][0]["short_sha"], "abcdef1")
        self.assertEqual(log["commits"][0]["message"], "Fix tray update flow")
        compare.assert_called_once()

    def test_write_and_read_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release_path = root / "data" / "mydgx-release.json"
            with mock.patch.object(mydgx_release, "ROOT", root), mock.patch.object(
                mydgx_release, "RELEASE_PATH", release_path
            ):
                written = mydgx_release.write_installed("0.4.12", stamp="0.4.12 (abc)", source="test")
                self.assertEqual(written["version"], "0.4.12")
                self.assertTrue(release_path.is_file())
                loaded = mydgx_release.read_installed()
                self.assertEqual(loaded["version"], "0.4.12")
                self.assertEqual(loaded["stamp"], "0.4.12 (abc)")
                self.assertTrue(mydgx_release.recover_interrupted_job_target("0.4.12"))
                self.assertFalse(mydgx_release.recover_interrupted_job_target("0.4.11"))

    def test_parse_sha256_file(self) -> None:
        digest = "a" * 64
        self.assertEqual(
            mydgx_release._parse_sha256_file(f"{digest}  MyDGXTray-0.4.8-gnome.zip\n", "MyDGXTray-0.4.8-gnome.zip"),
            digest,
        )
        self.assertEqual(mydgx_release._parse_sha256_file(digest + "\n", "anything.zip"), digest)

    def test_update_status_marks_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            release_path = root / "data" / "mydgx-release.json"
            release_path.parent.mkdir(parents=True)
            release_path.write_text(json.dumps({"version": "0.4.7", "stamp": "0.4.7", "source": "test"}), encoding="utf-8")
            latest = {
                "version": "0.4.8",
                "tag": "tray-v0.4.8",
                "page_url": "https://github.com/yadox666/MyDGX/releases/tag/tray-v0.4.8",
                "archive_name": "MyDGXTray-0.4.8-gnome.zip",
                "archive_url": "https://github.com/yadox666/MyDGX/releases/download/x/z",
                "checksum_url": "https://github.com/yadox666/MyDGX/releases/download/x/z.sha256",
                "notes": "",
                "published_at": None,
            }
            with mock.patch.object(mydgx_release, "ROOT", root), mock.patch.object(
                mydgx_release, "RELEASE_PATH", release_path
            ), mock.patch.object(mydgx_release, "fetch_releases", return_value=[]), mock.patch.object(
                mydgx_release, "list_releases", return_value=[latest]
            ), mock.patch("backend.mydgx_release.shutil.which", return_value="/usr/bin/rsync"):
                status = mydgx_release.update_status()
            self.assertTrue(status["update_available"])
            self.assertTrue(status["can_update"])
            self.assertEqual(status["confirm"], "ACTUALIZAR CODIGO MYDGX")
            self.assertEqual(len(status["releases"]), 1)
            self.assertTrue(status["releases"][0]["newer_than_installed"])

    def test_parse_sha256_file_rejects_a_digest_listed_for_another_file(self) -> None:
        with self.assertRaises(ValueError):
            mydgx_release._parse_sha256_file(f"{'b' * 64}  other.zip\n", "MyDGXTray-0.4.8-gnome.zip")


@unittest.skipUnless(shutil.which("rsync") and shutil.which("tar"), "rsync and tar are required")
class ApplyReleaseRollbackTests(unittest.TestCase):
    version = "0.4.9"

    def build_release(self, workdir: Path, deploy_script: str) -> tuple[dict[str, str], bytes]:
        tree = workdir / "tree"
        (tree / "backend").mkdir(parents=True)
        (tree / "scripts").mkdir()
        (tree / "start.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (tree / "backend" / "app.py").write_text("NEW = True\n", encoding="utf-8")
        (tree / "scripts" / "deploy-from-tray.sh").write_text(deploy_script, encoding="utf-8")
        tarball = workdir / "MyDGX-Dashboard.tar.gz"
        subprocess.run(["tar", "-czf", str(tarball), "-C", str(tree), "."], check=True)
        archive_name = mydgx_release.archive_name(self.version)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.write(tarball, "ext/source/MyDGX-Dashboard.tar.gz")
            archive.writestr("ext/source/VERSION", f"{self.version} (test)\n")
        release = {
            "version": self.version,
            "tag": f"tray-v{self.version}",
            "archive_name": archive_name,
            "archive_url": "https://github.com/yadox666/MyDGX/releases/download/t/archive.zip",
            "checksum_url": "https://github.com/yadox666/MyDGX/releases/download/t/archive.zip.sha256",
        }
        return release, buffer.getvalue()

    def client(self, archive: bytes, digest: str) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith(".sha256"):
                return httpx.Response(200, text=f"{digest}  {mydgx_release.archive_name(self.version)}\n")
            return httpx.Response(200, content=archive)

        return httpx.Client(transport=httpx.MockTransport(handler))

    def installed_root(self, workdir: Path) -> Path:
        root = workdir / "root"
        (root / "backend").mkdir(parents=True)
        (root / "frontend" / "dist").mkdir(parents=True)
        (root / "data").mkdir()
        (root / "start.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (root / "backend" / "app.py").write_text("OLD = True\n", encoding="utf-8")
        (root / "frontend" / "dist" / "index.html").write_text("current build", encoding="utf-8")
        (root / "data" / "mydgx-release.json").write_text(
            json.dumps({"version": "0.4.8", "stamp": "0.4.8", "source": "test"}), encoding="utf-8"
        )
        return root

    def test_a_failed_download_never_restores_an_older_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            root = self.installed_root(workdir)
            stale = root / ".mydgx-previous-code" / "backend"
            stale.mkdir(parents=True)
            (stale / "app.py").write_text("ANCIENT = True\n", encoding="utf-8")
            release, archive = self.build_release(workdir, "#!/bin/sh\nexit 0\n")
            with mock.patch.object(mydgx_release, "ROOT", root), mock.patch.object(
                mydgx_release, "RELEASE_PATH", root / "data" / "mydgx-release.json"
            ), self.client(archive, "0" * 64) as http:
                with self.assertRaises(RuntimeError):
                    mydgx_release.apply_release(release, client=http, run_prepare=False)
            self.assertEqual((root / "backend" / "app.py").read_text(encoding="utf-8"), "OLD = True\n")

    def test_a_failed_prepare_restores_code_and_the_previous_release_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            root = self.installed_root(workdir)
            release, archive = self.build_release(workdir, "#!/bin/sh\nexit 3\n")
            digest = hashlib.sha256(archive).hexdigest()
            release_path = root / "data" / "mydgx-release.json"
            with mock.patch.object(mydgx_release, "ROOT", root), mock.patch.object(
                mydgx_release, "RELEASE_PATH", release_path
            ), self.client(archive, digest) as http:
                with self.assertRaises(RuntimeError):
                    mydgx_release.apply_release(release, client=http, run_prepare=True)
                self.assertEqual(mydgx_release.read_installed()["version"], "0.4.8")
            self.assertEqual((root / "backend" / "app.py").read_text(encoding="utf-8"), "OLD = True\n")
            self.assertEqual((root / "frontend" / "dist" / "index.html").read_text(encoding="utf-8"), "current build")

    def test_applying_a_release_keeps_the_running_frontend_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            root = self.installed_root(workdir)
            release, archive = self.build_release(workdir, "#!/bin/sh\nexit 0\n")
            digest = hashlib.sha256(archive).hexdigest()
            with mock.patch.object(mydgx_release, "ROOT", root), mock.patch.object(
                mydgx_release, "RELEASE_PATH", root / "data" / "mydgx-release.json"
            ), self.client(archive, digest) as http:
                installed = mydgx_release.apply_release(release, client=http, run_prepare=False)
            self.assertEqual(installed["version"], self.version)
            self.assertEqual((root / "backend" / "app.py").read_text(encoding="utf-8"), "NEW = True\n")
            self.assertEqual((root / "frontend" / "dist" / "index.html").read_text(encoding="utf-8"), "current build")


if __name__ == "__main__":
    unittest.main()
