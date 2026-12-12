"""MyDGX self-update from GitHub tray-v* releases (dashboard / headless path).

Release assets reuse the GNOME tray zip, which already embeds
`source/MyDGX-Dashboard.tar.gz` and `source/VERSION` with a published SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = ROOT / "data" / "mydgx-release.json"
GITHUB_REPO = "yadox666/MyDGX"
VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")
TAG_PREFIX = "tray-v"
USER_AGENT = "MyDGX-Dashboard"
# Distinct from apt `/api/updates/apply`, which already uses "ACTUALIZAR MYDGX".
CONFIRM_PHRASE = "ACTUALIZAR CODIGO MYDGX"

RSYNC_EXCLUDES = [
    ".env",
    ".venv/",
    "frontend/node_modules/",
    ".tmp-pycache/",
    "__pycache__/",
    "*.pyc",
    "data/",
    "logs/",
    "macos/MyDGXTray/.build/",
    "macos/MyDGXTray/dist/",
    "linux/dist/",
    ".mydgx-previous-code/",
    ".tmp-mydgx-update/",
]
# The release tarball is a git archive without a frontend build: applying it must keep the
# running dashboard's build until start.sh setup replaces it. Backup and rollback still carry it.
CODE_SYNC_EXCLUDES = [*RSYNC_EXCLUDES, "frontend/dist/"]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compare_versions(left: str, right: str) -> int:
    a = [int(part) if part.isdigit() else 0 for part in str(left).split(".")]
    b = [int(part) if part.isdigit() else 0 for part in str(right).split(".")]
    length = max(len(a), len(b))
    a.extend([0] * (length - len(a)))
    b.extend([0] * (length - len(b)))
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def archive_name(version: str) -> str:
    return f"MyDGXTray-{version}-gnome.zip"


def _https_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.startswith("https://"):
        return None
    host = urlparse(value).hostname or ""
    if host not in {"github.com", "api.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}:
        # Allow githubusercontent CDN hosts used by release downloads.
        if not host.endswith(".githubusercontent.com"):
            return None
    return value


def read_installed() -> dict[str, Any]:
    if RELEASE_PATH.is_file():
        try:
            data = json.loads(RELEASE_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        version = str(data.get("version") or "").strip()
        if VERSION_RE.match(version):
            return {
                "version": version,
                "stamp": str(data.get("stamp") or version),
                "updated_at": data.get("updated_at"),
                "source": str(data.get("source") or "release"),
                "tag": data.get("tag"),
            }
    # Fallback: short git describe when the tree is a checkout without a release stamp.
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0 and (sha := result.stdout.strip()):
            return {
                "version": "",
                "stamp": sha,
                "updated_at": None,
                "source": "git",
                "tag": None,
            }
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {
        "version": "",
        "stamp": "",
        "updated_at": None,
        "source": "unknown",
        "tag": None,
    }


def write_installed(
    version: str,
    *,
    stamp: str | None = None,
    source: str = "release",
    tag: str | None = None,
) -> dict[str, Any]:
    if not VERSION_RE.match(version):
        raise ValueError(f"versión no válida: {version}")
    payload = {
        "version": version,
        "stamp": (stamp or version).strip() or version,
        "updated_at": utc_now(),
        "source": source,
        "tag": tag or f"{TAG_PREFIX}{version}",
    }
    RELEASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = RELEASE_PATH.with_suffix(".json.new")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(RELEASE_PATH)
    return payload


def _github_headers() -> dict[str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
    }
    # Optional private rate-limit token from the Spark .env — never logged.
    token = (os.environ.get("MYDGX_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def parse_release(release: dict[str, Any]) -> dict[str, Any] | None:
    """Return a verifiable tray-v* release payload, or None when assets are incomplete."""
    if release.get("draft") or release.get("prerelease"):
        return None
    tag = str(release.get("tag_name") or "")
    if not tag.startswith(TAG_PREFIX):
        return None
    version = tag[len(TAG_PREFIX) :]
    if not VERSION_RE.match(version):
        return None
    name = archive_name(version)
    assets = release.get("assets") or []
    archive = next((asset for asset in assets if asset.get("name") == name), None)
    checksum = next((asset for asset in assets if asset.get("name") == f"{name}.sha256"), None)
    archive_url = _https_url(archive.get("browser_download_url") if archive else None)
    checksum_url = _https_url(checksum.get("browser_download_url") if checksum else None)
    page_url = _https_url(release.get("html_url"))
    if not archive_url or not checksum_url or not page_url:
        return None
    return {
        "version": version,
        "tag": tag,
        "page_url": page_url,
        "archive_name": name,
        "archive_url": archive_url,
        "checksum_url": checksum_url,
        "notes": str(release.get("body") or "").strip()[:4000],
        "published_at": release.get("published_at"),
    }


def list_releases(releases: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Verifiable tray-v* releases, newest first."""
    parsed = [item for item in (parse_release(raw) for raw in releases or []) if item]
    parsed.sort(key=lambda item: [int(part) if part.isdigit() else 0 for part in item["version"].split(".")], reverse=True)
    return parsed


def newest_release(releases: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    items = list_releases(releases)
    return items[0] if items else None


def release_summary(item: dict[str, Any], *, installed_version: str) -> dict[str, Any]:
    version = str(item["version"])
    newer = bool(not installed_version or compare_versions(version, installed_version) > 0)
    current = bool(installed_version and compare_versions(version, installed_version) == 0)
    notes = str(item.get("notes") or "").strip()
    return {
        "version": version,
        "tag": item["tag"],
        "page_url": item["page_url"],
        "published_at": item.get("published_at"),
        "notes_preview": notes.splitlines()[0][:160] if notes else "",
        "has_notes": bool(notes),
        "newer_than_installed": newer,
        "is_installed": current,
    }


def fetch_releases(client: httpx.Client | None = None) -> list[dict[str, Any]]:
    owns = client is None
    http = client or httpx.Client(
        timeout=30.0,
        headers=_github_headers(),
        follow_redirects=True,
    )
    try:
        response = http.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases", params={"per_page": 30})
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, list) else []
    finally:
        if owns:
            http.close()


def _commit_summary(raw: dict[str, Any]) -> dict[str, Any] | None:
    sha = str(raw.get("sha") or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):
        return None
    commit = raw.get("commit") if isinstance(raw.get("commit"), dict) else {}
    message = str(commit.get("message") or "").strip()
    headline = message.splitlines()[0].strip() if message else ""
    if not headline:
        return None
    author_block = commit.get("author") if isinstance(commit.get("author"), dict) else {}
    author_login = ""
    if isinstance(raw.get("author"), dict):
        author_login = str(raw["author"].get("login") or "").strip()
    author = author_login or str(author_block.get("name") or "").strip()
    html_url = _https_url(raw.get("html_url")) or f"https://github.com/{GITHUB_REPO}/commit/{sha}"
    return {
        "sha": sha,
        "short_sha": sha[:7],
        "message": headline[:240],
        "author": author[:80],
        "date": author_block.get("date"),
        "url": html_url,
    }


def fetch_commits_between(
    base_ref: str,
    head_ref: str,
    *,
    client: httpx.Client | None = None,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Commits reachable from head but not base (GitHub compare API)."""
    if not base_ref or not head_ref or base_ref == head_ref:
        return []
    if ".." in base_ref or ".." in head_ref:
        raise ValueError("referencia no válida")
    owns = client is None
    http = client or httpx.Client(timeout=30.0, headers=_github_headers(), follow_redirects=True)
    try:
        response = http.get(
            f"https://api.github.com/repos/{GITHUB_REPO}/compare/{base_ref}...{head_ref}",
            params={"per_page": min(100, max(1, limit))},
        )
        if response.status_code == 404:
            return []
        response.raise_for_status()
        data = response.json()
        commits = data.get("commits") if isinstance(data, dict) else None
        if not isinstance(commits, list):
            return []
        out: list[dict[str, Any]] = []
        for raw in commits[-limit:]:
            if not isinstance(raw, dict):
                continue
            item = _commit_summary(raw)
            if item:
                out.append(item)
        # GitHub returns oldest→newest; show newest first in the UI.
        out.reverse()
        return out
    finally:
        if owns:
            http.close()


def changelog_for_version(
    version: str,
    *,
    client: httpx.Client | None = None,
    releases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Release notes + GitHub commits since the previous tray-v* tag."""
    if not VERSION_RE.match(version):
        raise ValueError(f"versión no válida: {version}")
    owns = False
    http = client
    try:
        if releases is None:
            owns = http is None
            http = http or httpx.Client(timeout=30.0, headers=_github_headers(), follow_redirects=True)
            catalog = list_releases(fetch_releases(http))
        else:
            catalog = list_releases(releases)
        target = next((item for item in catalog if item["version"] == version), None)
        if target is None:
            raise LookupError(f"No hay release verificable tray-v{version}")
        older = [
            item
            for item in catalog
            if compare_versions(item["version"], version) < 0
        ]
        base = older[0] if older else None
        commits: list[dict[str, Any]] = []
        if base:
            if http is None:
                owns = True
                http = httpx.Client(timeout=30.0, headers=_github_headers(), follow_redirects=True)
            commits = fetch_commits_between(base["tag"], target["tag"], client=http)
        return {
            "version": target["version"],
            "tag": target["tag"],
            "page_url": target["page_url"],
            "published_at": target.get("published_at"),
            "notes": target.get("notes") or "",
            "base_tag": base["tag"] if base else None,
            "base_version": base["version"] if base else None,
            "commits": commits,
            "commit_count": len(commits),
            "repository": GITHUB_REPO,
        }
    finally:
        if owns and http is not None:
            http.close()


def update_status(client: httpx.Client | None = None) -> dict[str, Any]:
    installed = read_installed()
    message = ""
    latest: dict[str, Any] | None = None
    catalog: list[dict[str, Any]] = []
    try:
        catalog = list_releases(fetch_releases(client))
        latest = catalog[0] if catalog else None
    except httpx.HTTPError as exc:
        message = f"No se pudo consultar GitHub: {type(exc).__name__}"
    installed_version = str(installed.get("version") or "")
    update_available = bool(
        latest
        and (
            not installed_version
            or compare_versions(latest["version"], installed_version) > 0
        )
    )
    can_update = bool(update_available and latest and shutil.which("rsync"))
    if update_available and not shutil.which("rsync"):
        message = message or "Falta rsync en el Spark para aplicar la actualización."
    elif not update_available and latest and installed_version:
        message = message or "MyDGX está al día."
    elif not latest and not message:
        message = "No hay una release tray-v* con paquete GNOME verificable."
    return {
        "installed": installed,
        "latest": latest,
        "releases": [release_summary(item, installed_version=installed_version) for item in catalog],
        "update_available": update_available,
        "can_update": can_update,
        "confirm": CONFIRM_PHRASE,
        "repository": GITHUB_REPO,
        "message": message,
    }


def _parse_sha256_file(text: str, expected_name: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        digest, name = parts[0], parts[-1].lstrip("*")
        if name == expected_name or name.endswith(f"/{expected_name}") or Path(name).name == expected_name:
            if re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                return digest.lower()
    # A file holding only the digest is accepted; a digest listed for another file is not.
    only = text.strip().split()
    if len(only) == 1 and re.fullmatch(r"[0-9a-fA-F]{64}", only[0]):
        return only[0].lower()
    raise ValueError("checksum SHA-256 no válido")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_extract_zip_member(archive: zipfile.ZipFile, member: str, destination: Path) -> Path:
    info = archive.getinfo(member)
    name = info.filename
    if name.startswith("/") or ".." in Path(name).parts:
        raise ValueError(f"entrada zip insegura: {name}")
    target = destination / name
    target.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(info) as source, target.open("wb") as out:
        shutil.copyfileobj(source, out)
    return target


Progress = Callable[[int, str], None]


def apply_release(
    release: dict[str, Any],
    *,
    progress: Progress | None = None,
    client: httpx.Client | None = None,
    run_prepare: bool = True,
) -> dict[str, Any]:
    """Download, verify, sync and optionally run deploy-from-tray.sh."""
    report = progress or (lambda _pct, _msg: None)
    version = str(release["version"])
    work = ROOT / ".tmp-mydgx-update"
    previous = ROOT / ".mydgx-previous-code"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    owns = client is None
    http = client or httpx.Client(
        timeout=httpx.Timeout(60.0, connect=30.0),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )
    # Rollback only restores a backup taken by this run: an older .mydgx-previous-code would
    # silently downgrade the tree when the download or the checksum fails.
    backed_up = False
    previous_stamp = RELEASE_PATH.read_bytes() if RELEASE_PATH.is_file() else None
    try:
        report(5, "Descargando checksum")
        checksum_response = http.get(release["checksum_url"])
        checksum_response.raise_for_status()
        expected = _parse_sha256_file(checksum_response.text, release["archive_name"])
        report(12, "Descargando paquete MyDGX")
        archive_path = work / release["archive_name"]
        with http.stream("GET", release["archive_url"]) as response:
            response.raise_for_status()
            with archive_path.open("wb") as out:
                for chunk in response.iter_bytes():
                    out.write(chunk)
        report(35, "Verificando SHA-256")
        actual = _sha256_file(archive_path)
        if actual != expected:
            raise RuntimeError("El SHA-256 del paquete no coincide con el publicado")
        report(42, "Extrayendo código embebido")
        extracted = work / "extracted"
        extracted.mkdir()
        with zipfile.ZipFile(archive_path) as zf:
            names = zf.namelist()
            version_member = next((n for n in names if n.endswith("source/VERSION") or n == "source/VERSION"), None)
            tarball_member = next(
                (n for n in names if n.endswith("source/MyDGX-Dashboard.tar.gz") or n == "source/MyDGX-Dashboard.tar.gz"),
                None,
            )
            if not version_member or not tarball_member:
                raise RuntimeError("El paquete no incluye el código de MyDGX (source/)")
            version_file = _safe_extract_zip_member(zf, version_member, extracted)
            tarball = _safe_extract_zip_member(zf, tarball_member, extracted)
        stamp = version_file.read_text(encoding="utf-8").strip() or version
        staging = work / "staging"
        staging.mkdir()
        subprocess.run(["tar", "-xzf", str(tarball), "-C", str(staging)], check=True)
        if not (staging / "start.sh").is_file() or not (staging / "backend").is_dir():
            raise RuntimeError("El tarball embebido no parece un árbol MyDGX válido")
        report(55, "Guardando copia del código actual")
        if previous.exists():
            shutil.rmtree(previous)
        previous.mkdir(parents=True)
        backup = subprocess.run(
            [
                "rsync",
                "-a",
                "--delete",
                *[f"--exclude={item}" for item in RSYNC_EXCLUDES],
                f"{ROOT}/",
                f"{previous}/",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if backup.returncode != 0:
            raise RuntimeError(backup.stderr.strip() or "No se pudo respaldar el código actual")
        backed_up = True
        report(68, "Aplicando código nuevo")
        synced = subprocess.run(
            [
                "rsync",
                "-a",
                # git archive stamps every file with the commit time: size+mtime alone can skip a change.
                "--checksum",
                "--delete",
                *[f"--exclude={item}" for item in CODE_SYNC_EXCLUDES],
                f"{staging}/",
                f"{ROOT}/",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if synced.returncode != 0:
            raise RuntimeError(synced.stderr.strip() or "rsync no pudo aplicar la actualización")
        installed = write_installed(version, stamp=stamp, source="github-release", tag=release.get("tag"))
        report(82, "Preparando y reiniciando MyDGX")
        if run_prepare:
            prepare = ROOT / "scripts" / "deploy-from-tray.sh"
            if not prepare.is_file():
                raise RuntimeError("Falta scripts/deploy-from-tray.sh")
            env = os.environ.copy()
            env["MYDGX_BUNDLE_VERSION"] = version
            env["MYDGX_BUNDLE_STAMP"] = stamp
            env.setdefault("MYDGX_OPENWEBUI_PUBLIC_URL", "http://127.0.0.1:13000")
            env.setdefault("MYDGX_COMFYUI_PUBLIC_URL", "http://127.0.0.1:18188")
            result = subprocess.run(
                ["bash", str(prepare)],
                cwd=str(ROOT),
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=3600,
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()[-2000:]
                raise RuntimeError(detail or "deploy-from-tray.sh falló")
        report(100, f"MyDGX actualizado a {version}")
        return installed
    except Exception:
        if backed_up and previous.is_dir() and any(previous.iterdir()):
            subprocess.run(
                [
                    "rsync",
                    "-a",
                    "--checksum",
                    "--delete",
                    *[f"--exclude={item}" for item in RSYNC_EXCLUDES],
                    f"{previous}/",
                    f"{ROOT}/",
                ],
                check=False,
            )
            # data/ is excluded from rsync, so the stamp written before deploy-from-tray.sh
            # would otherwise report the rolled-back tree as the new version.
            if previous_stamp is None:
                RELEASE_PATH.unlink(missing_ok=True)
            else:
                temporary = RELEASE_PATH.with_suffix(".json.new")
                temporary.write_bytes(previous_stamp)
                temporary.chmod(0o600)
                temporary.replace(RELEASE_PATH)
        raise
    finally:
        if owns:
            http.close()
        shutil.rmtree(work, ignore_errors=True)


def recover_interrupted_job_target(target: str) -> bool:
    """True when the installed release already matches a restarted mydgx.update job."""
    installed = read_installed()
    version = str(installed.get("version") or "")
    return bool(version and target and version == target)
