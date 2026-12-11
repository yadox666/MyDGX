"""Unit tests for MyDGX self-update helpers (no network)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        ]
        newest = mydgx_release.newest_release(releases)
        self.assertIsNotNone(newest)
        assert newest is not None
        self.assertEqual(newest["version"], "0.4.8")
        self.assertEqual(newest["tag"], "tray-v0.4.8")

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
                mydgx_release, "newest_release", return_value=latest
            ), mock.patch("backend.mydgx_release.shutil.which", return_value="/usr/bin/rsync"):
                status = mydgx_release.update_status()
            self.assertTrue(status["update_available"])
            self.assertTrue(status["can_update"])
            self.assertEqual(status["confirm"], "ACTUALIZAR CODIGO MYDGX")


if __name__ == "__main__":
    unittest.main()
