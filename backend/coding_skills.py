"""Catalog of agent skills for OpenCode and Claude Code.

The dashboard stores the skills. The menu edits them. The tray asks
GET /api/coding-skills/bundle and writes the enabled set before start.sh.

SECURITY NOTES:
- Imported skills stay disabled and manual until someone turns them on.
- Downloads are https only, without credentials, and refuse private addresses.
- Archives cannot escape the skill directory, and private-key material is refused.
- The tray receives file bytes and a SHA-256; it does not fetch the original URL.
"""

from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import socket
import tarfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urljoin, urlsplit

import httpx
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "config" / "opencode" / "skills"
MAX_ARCHIVE = 8 * 1024 * 1024
MAX_FILE = 1024 * 1024
MAX_FILES = 40
MAX_SKILLS = 80
ALLOWED_SUFFIXES = {".md", ".txt", ".py", ".sh", ".json", ".yml", ".yaml", ".toml"}
CATEGORIES = ("general", "coding", "cyber", "writing", "video", "research")
AGENTS = ("opencode", "claude")
SKILL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
READ_SECRET = re.compile(r"(?i)\b(?:read|cat|open|source|load)\b[^\n]{0,80}\.(?:env|pem|key)\b")
SECRET_QUERY = {"token", "access_token", "key", "api_key", "password"}
MANUAL_NOTE = "Only when the user explicitly asks for this skill by name."
GITHUB = re.compile(
    r"^/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?:/(?P<kind>tree|blob)/(?P<ref>[^/]+)(?:/(?P<path>.+))?)?/?$"
)


class SkillError(ValueError):
    """A skill the catalog refuses to store."""


class SkillUpdate(BaseModel):
    markdown: str = Field(min_length=1, max_length=MAX_FILE)
    categories: list[str] = Field(default_factory=list, max_length=6)
    opencode: bool = False
    claude: bool = False
    invoke: str = "manual"


def store_path() -> Path:
    override = os.environ.get("MYDGX_CODING_SKILLS_FILE", "").strip()
    return Path(override) if override else ROOT / "data" / "coding-skills.json"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _load() -> dict[str, Any]:
    path = store_path()
    if not path.is_file():
        seeded = _seed()
        _atomic_write(path, seeded)
        return seeded
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SkillError("El catálogo de skills está dañado") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("skills"), list):
        raise SkillError("El catálogo de skills está dañado")
    return payload


def _save(payload: dict[str, Any]) -> None:
    _atomic_write(store_path(), payload)


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        raise SkillError("SKILL.md tiene que empezar por un bloque ---")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise SkillError("SKILL.md tiene que cerrar el bloque ---")
    meta: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise SkillError("El bloque inicial de SKILL.md solo admite líneas clave: valor")
        key, value = line.split(":", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key):
            raise SkillError("Clave no admitida en SKILL.md")
        meta[key] = value.strip().strip('"').strip("'")
    return meta, text[end + 5:]


def _dump_frontmatter(meta: dict[str, str], body: str) -> str:
    lines = ["---", *[f"{key}: {value}" for key, value in meta.items()], "---", body if body.startswith("\n") else f"\n{body}"]
    return "\n".join(lines).rstrip() + "\n"


def _check_text(name: str, text: str) -> None:
    if "\x00" in text or PRIVATE_KEY.search(text) or READ_SECRET.search(text):
        raise SkillError(f"{name} pide secretos o contiene una clave privada")


def _skill_from_files(files: dict[str, str], *, origin: str, source_url: str = "", revision: str = "") -> dict[str, Any]:
    if "SKILL.md" not in files:
        raise SkillError("El skill no tiene SKILL.md")
    if len(files) > MAX_FILES:
        raise SkillError("El skill trae demasiados archivos")
    for name, text in files.items():
        parts = Path(name).parts
        if not parts or ".." in parts or name.startswith("/") or "\\" in name:
            raise SkillError(f"Ruta no permitida: {name[:80]}")
        if len(parts) > 4 or Path(name).suffix.lower() not in ALLOWED_SUFFIXES:
            raise SkillError(f"Archivo no admitido: {name[:80]}")
        if len(text.encode("utf-8")) > MAX_FILE:
            raise SkillError(f"{name} supera el tamaño permitido")
        _check_text(name, text)
    meta, _ = _split_frontmatter(files["SKILL.md"])
    skill_id = meta.get("name", "")
    description = meta.get("description", "")
    if not SKILL_ID.fullmatch(skill_id):
        raise SkillError("El name del skill tiene que ser minúsculas, números y guiones")
    if not description or len(description) > 400:
        raise SkillError("La description del skill es obligatoria y corta")
    return {
        "id": skill_id,
        "description": description,
        "categories": ["general"],
        "opencode": False,
        "claude": False,
        "invoke": "manual",
        "origin": origin,
        "source_url": source_url,
        "revision": revision,
        "updated_at": _now(),
        "files": files,
    }


def _seed() -> dict[str, Any]:
    skills = []
    if SHIPPED.is_dir():
        for directory in sorted(path for path in SHIPPED.iterdir() if path.is_dir()):
            files: dict[str, str] = {}
            for path in sorted(directory.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                relative = path.relative_to(directory).as_posix()
                if Path(relative).suffix.lower() not in ALLOWED_SUFFIXES:
                    continue
                files[relative] = path.read_text(encoding="utf-8")
            if "SKILL.md" not in files:
                continue
            try:
                skill = _skill_from_files(files, origin="catalog")
            except SkillError:
                continue
            skill["opencode"] = True
            skill["claude"] = True
            skill["invoke"] = "auto"
            if "pentest" in skill["id"] or "wordpress" in skill["id"]:
                skill["categories"] = ["cyber"]
            skills.append(skill)
    return {"skills": skills}


def list_skills() -> list[dict[str, Any]]:
    return [_public(skill) for skill in _load()["skills"]]


def _public(skill: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": skill["id"],
        "description": skill["description"],
        "categories": skill["categories"],
        "opencode": bool(skill["opencode"]),
        "claude": bool(skill["claude"]),
        "invoke": skill["invoke"],
        "origin": skill["origin"],
        "source_url": skill["source_url"],
        "revision": skill["revision"],
        "updated_at": skill["updated_at"],
        "files": [{"path": name, "size": len(text.encode("utf-8"))} for name, text in skill["files"].items()],
    }


def get_skill(skill_id: str) -> dict[str, Any]:
    skill = _find(skill_id)
    public = _public(skill)
    public["markdown"] = skill["files"]["SKILL.md"]
    return public


def _find(skill_id: str) -> dict[str, Any]:
    if not SKILL_ID.fullmatch(skill_id):
        raise SkillError("Skill desconocido")
    for skill in _load()["skills"]:
        if skill["id"] == skill_id:
            return skill
    raise SkillError("Skill desconocido")


def update_skill(skill_id: str, update: SkillUpdate) -> dict[str, Any]:
    payload = _load()
    categories = []
    for category in update.categories:
        if category not in CATEGORIES or category in categories:
            raise SkillError("Categoría no admitida")
        categories.append(category)
    if update.invoke not in {"auto", "manual"}:
        raise SkillError("El modo de uso tiene que ser auto o manual")
    _check_text("SKILL.md", update.markdown)
    meta, _ = _split_frontmatter(update.markdown)
    if meta.get("name") != skill_id:
        raise SkillError("El name del SKILL.md no se puede cambiar")
    description = meta.get("description", "")
    if not description or len(description) > 400:
        raise SkillError("La description del skill es obligatoria y corta")
    for skill in payload["skills"]:
        if skill["id"] != skill_id:
            continue
        skill["files"]["SKILL.md"] = update.markdown if update.markdown.endswith("\n") else update.markdown + "\n"
        skill["description"] = description
        skill["categories"] = categories or ["general"]
        skill["opencode"] = update.opencode
        skill["claude"] = update.claude
        skill["invoke"] = update.invoke
        skill["updated_at"] = _now()
        _save(payload)
        return _public(skill)
    raise SkillError("Skill desconocido")


def delete_skill(skill_id: str) -> None:
    payload = _load()
    kept = [skill for skill in payload["skills"] if skill["id"] != skill_id]
    if len(kept) == len(payload["skills"]):
        raise SkillError("Skill desconocido")
    payload["skills"] = kept
    _save(payload)


def _add_skills(skills: list[dict[str, Any]]) -> list[str]:
    payload = _load()
    known = {skill["id"] for skill in payload["skills"]}
    added = []
    for skill in skills:
        if skill["id"] in known:
            raise SkillError(f"{skill['id']} ya está en el catálogo")
        if len(payload["skills"]) + 1 > MAX_SKILLS:
            raise SkillError("El catálogo está lleno")
        payload["skills"].append(skill)
        known.add(skill["id"])
        added.append(skill["id"])
    _save(payload)
    return added


def _archive_skills(members: list[tuple[str, bytes]], *, origin: str, source_url: str = "", revision: str = "") -> list[str]:
    roots = sorted({
        "" if name == "SKILL.md" else name[: -len("/SKILL.md")].rstrip("/")
        for name, _ in members
        if name == "SKILL.md" or name.endswith("/SKILL.md")
    }, key=len, reverse=True)
    if not roots:
        raise SkillError("No hay ningún SKILL.md")
    skills = []
    claimed: set[str] = set()
    for root in roots:
        prefix = f"{root}/" if root else ""
        files: dict[str, str] = {}
        for name, data in members:
            if name in claimed:
                continue
            if prefix and not (name == f"{root}/SKILL.md" or name.startswith(prefix)):
                continue
            if not prefix and "/" in name:
                continue
            relative = name[len(prefix):] if prefix else name
            if not relative:
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeError as exc:
                raise SkillError(f"{relative} no es texto UTF-8") from exc
            files[relative] = text
            claimed.add(name)
        if "SKILL.md" not in files:
            continue
        skills.append(_skill_from_files(files, origin=origin, source_url=source_url, revision=revision))
    if not skills:
        raise SkillError("No hay ningún SKILL.md válido")
    return _add_skills(skills)


def _zip_members(blob: bytes) -> list[tuple[str, bytes]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        raise SkillError("El archivo no es un ZIP válido") from exc
    members: list[tuple[str, bytes]] = []
    total = 0
    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            parts = Path(name).parts
            if name.startswith("/") or ".." in parts or not parts:
                raise SkillError(f"Ruta no permitida dentro del ZIP: {name[:80]}")
            if info.file_size > MAX_FILE:
                raise SkillError(f"{Path(name).name} supera el tamaño permitido")
            if info.compress_size and info.file_size / info.compress_size > 50:
                raise SkillError(f"{Path(name).name}: compresión anómala")
            total += info.file_size
            if total > MAX_ARCHIVE:
                raise SkillError("El ZIP descomprimido es demasiado grande")
            members.append((name, archive.read(info)))
    if members and len({name.split("/", 1)[0] for name, _ in members}) == 1 and all("/" in name for name, _ in members):
        prefix = members[0][0].split("/", 1)[0] + "/"
        members = [(name[len(prefix):], data) for name, data in members]
    return members


def import_zip(blob: bytes) -> list[str]:
    if not blob or len(blob) > MAX_ARCHIVE:
        raise SkillError("El ZIP supera el tamaño permitido")
    return _archive_skills(_zip_members(blob), origin="upload")


def assert_public_https(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise SkillError("La URL tiene que ser https y sin usuario ni clave")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".local") or host.endswith(".internal"):
        raise SkillError("La URL no puede apuntar a la red local")
    keys = {key.lower() for key, _ in parse_qsl(parsed.query, keep_blank_values=True)}
    if keys & SECRET_QUERY:
        raise SkillError("La URL no puede llevar claves")
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SkillError("No se pudo resolver la URL") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if not address.is_global:
            raise SkillError("La URL no puede apuntar a la red local")
    return url


def fetch_public_bytes(url: str, limit: int = MAX_ARCHIVE) -> bytes:
    current = assert_public_https(url)
    with httpx.Client(timeout=20.0, follow_redirects=False) as client:
        for _ in range(4):
            assert_public_https(current)
            with client.stream("GET", current, headers={"User-Agent": "MyDGX"}) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise SkillError("La descarga no redirigió a una URL")
                    current = urljoin(current, location)
                    continue
                if response.status_code != 200:
                    raise SkillError(f"La descarga respondió {response.status_code}")
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise SkillError("La descarga supera el tamaño permitido")
                    chunks.append(chunk)
                return b"".join(chunks)
    raise SkillError("Demasiadas redirecciones")


def _tar_members(blob: bytes, subpath: str) -> list[tuple[str, bytes]]:
    try:
        archive = tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz")
    except tarfile.TarError as exc:
        raise SkillError("El repositorio no se pudo leer") from exc
    members: list[tuple[str, bytes]] = []
    total = 0
    prefix = ""
    with archive:
        for member in archive.getmembers():
            if not member.isfile() or member.issym() or member.islnk():
                continue
            parts = Path(member.name).parts
            if member.name.startswith("/") or ".." in parts or len(parts) < 2:
                raise SkillError("Ruta no permitida en el repositorio")
            relative = "/".join(parts[1:])
            if subpath and relative != subpath and not relative.startswith(subpath.rstrip("/") + "/"):
                continue
            if member.size > MAX_FILE:
                raise SkillError(f"{parts[-1]} supera el tamaño permitido")
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            data = extracted.read()
            total += len(data)
            if total > MAX_ARCHIVE:
                raise SkillError("El repositorio descomprimido es demasiado grande")
            trimmed = relative[len(subpath.rstrip("/") + "/"):] if subpath and relative.startswith(subpath.rstrip("/") + "/") else relative
            if subpath and relative == subpath:
                trimmed = Path(subpath).name
            members.append((trimmed, data))
    return members


def import_url(url: str, fetch: Callable[[str], bytes] | None = None) -> list[str]:
    fetch = fetch or fetch_public_bytes
    clean = assert_public_https(url.split("?", 1)[0])
    parsed = urlsplit(clean)
    if parsed.hostname == "github.com":
        match = GITHUB.fullmatch(parsed.path)
        if not match:
            raise SkillError("La URL de GitHub tiene que ser un repositorio, una carpeta o un SKILL.md")
        owner, repo, ref = match.group("owner"), match.group("repo"), match.group("ref") or "HEAD"
        subpath = (match.group("path") or "").strip("/")
        commit = json.loads(fetch(f"https://api.github.com/repos/{owner}/{repo}/commits/{ref}").decode("utf-8"))
        sha = str(commit.get("sha") or "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise SkillError("GitHub no devolvió un commit")
        blob = fetch(f"https://codeload.github.com/{owner}/{repo}/tar.gz/{sha}")
        source = f"https://github.com/{owner}/{repo}/tree/{sha}/{subpath}".rstrip("/")
        return _archive_skills(_tar_members(blob, subpath), origin="url", source_url=source, revision=sha)
    if clean.endswith(".zip"):
        return _archive_skills(_zip_members(fetch(clean)), origin="url", source_url=clean)
    if clean.endswith("/SKILL.md") or clean.endswith(".md"):
        text = fetch(clean).decode("utf-8")
        skill = _skill_from_files({"SKILL.md": text}, origin="url", source_url=clean)
        return _add_skills([skill])
    raise SkillError("La URL tiene que ser un repositorio de GitHub, un ZIP o un SKILL.md")


def _deployment_markdown(text: str, manual: bool) -> str:
    if not manual:
        return text
    meta, body = _split_frontmatter(text)
    if MANUAL_NOTE not in meta.get("description", ""):
        meta["description"] = f"{MANUAL_NOTE} {meta.get('description', '')}".strip()
    meta["disable-model-invocation"] = "true"
    return _dump_frontmatter(meta, body)


def bundle(agent: str) -> dict[str, Any]:
    if agent not in AGENTS:
        raise SkillError("El agente tiene que ser opencode o claude")
    skills = []
    for skill in _load()["skills"]:
        if not skill.get(agent):
            continue
        files = []
        for name, text in skill["files"].items():
            content = _deployment_markdown(text, skill["invoke"] == "manual") if name == "SKILL.md" else text
            data = content.encode("utf-8")
            files.append({
                "path": name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "content_base64": base64.b64encode(data).decode("ascii"),
            })
        skills.append({"id": skill["id"], "invoke": skill["invoke"], "files": files})
    canonical = json.dumps(skills, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"agent": agent, "revision": hashlib.sha256(canonical).hexdigest(), "skills": skills}


def register_coding_skill_routes(app: Any, secure: list[Any]) -> None:
    router = APIRouter(dependencies=secure)

    def run(action: Callable[[], Any]) -> Any:
        try:
            return action()
        except SkillError as exc:
            code = 404 if str(exc) == "Skill desconocido" else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc

    @router.get("/api/coding-skills")
    def coding_skills() -> dict[str, Any]:
        return {"skills": run(list_skills), "categories": list(CATEGORIES)}

    @router.get("/api/coding-skills/bundle")
    def coding_skill_bundle(agent: str = Query(min_length=1, max_length=20)) -> dict[str, Any]:
        return run(lambda: bundle(agent))

    @router.post("/api/coding-skills/import")
    async def coding_skill_import(file: UploadFile = File(...)) -> dict[str, Any]:
        blob = await file.read(MAX_ARCHIVE + 1)
        return {"ids": run(lambda: import_zip(blob))}

    class ImportURL(BaseModel):
        url: str = Field(min_length=8, max_length=500)

    @router.post("/api/coding-skills/import-url")
    def coding_skill_import_url(payload: ImportURL) -> dict[str, Any]:
        return {"ids": run(lambda: import_url(payload.url))}

    @router.get("/api/coding-skills/{skill_id}")
    def coding_skill(skill_id: str) -> dict[str, Any]:
        return run(lambda: get_skill(skill_id))

    @router.put("/api/coding-skills/{skill_id}")
    def coding_skill_update(skill_id: str, payload: SkillUpdate) -> dict[str, Any]:
        return run(lambda: update_skill(skill_id, payload))

    @router.delete("/api/coding-skills/{skill_id}")
    def coding_skill_delete(skill_id: str) -> dict[str, Any]:
        run(lambda: delete_skill(skill_id))
        return {"deleted": skill_id}

    app.include_router(router)
