"""Catalog of agent skills for OpenCode and Claude Code.

The dashboard stores the skills. The menu edits them. The tray asks
GET /api/coding-skills/bundle and writes the enabled set before start.sh.

SECURITY NOTES:
- Imported skills stay disabled and manual until someone turns them on.
- Downloads are https only, without credentials, and refuse private addresses.
- Archives cannot escape the skill directory, and private-key material is refused.
- The tray receives file bytes and a SHA-256; it does not fetch the original URL.
- Static skill scans follow the Cisco skill-scanner / Sentry taxonomies: instruction
  override, obfuscation (Unicode Tags, homoglyphs, Base64), exfil, secrets. Teaching
  quotes and fenced examples are skipped so security write-ups are not false positives.
"""

from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import tarfile
import unicodedata
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import httpx
import yaml
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "config" / "opencode" / "skills"
DEFAULT_SKILLS = ROOT / "config" / "default-skills"
RETIRED_SKILLS = {"authorized-pentest", "blackbox-wordpress"}
MAX_ARCHIVE = 8 * 1024 * 1024
MAX_FILE = 1024 * 1024
MAX_FILES = 80
MAX_SKILLS = 600
MAX_DEPTH = 8
ALLOWED_SUFFIXES = {".md", ".txt", ".py", ".sh", ".json", ".yml", ".yaml", ".toml"}
CATEGORIES = ("general", "coding", "cyber", "writing", "seo", "video", "research", "design")
CATEGORY_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
MAX_EXTRA_CATEGORIES = 80
KEEP_DOT = {".claude", ".agents", ".codex"}
# Repository plumbing is expected next to a skill; any other dotfile inside it is a hiding place.
REPO_DOTFILES = {
    ".git", ".github", ".gitignore", ".gitattributes", ".gitmodules", ".DS_Store", ".editorconfig",
    ".vscode", ".devcontainer", ".npmignore", ".prettierrc", ".eslintrc", ".markdownlint.json",
}
DOC_NAMES = {
    "readme.md", "contributing.md", "changelog.md", "license.md", "agents.md", "claude.md",
    "security.md", "code_of_conduct.md", "install.md", "usage.md", "pull_request_template.md",
}
FOLDER_CATEGORY = {
    "engineering": "coding", "testing": "coding", "game-development": "coding",
    "academic": "research", "product": "research", "strategy": "research",
    "design": "design", "spatial-computing": "design",
    "marketing": "writing", "sales": "writing", "paid-media": "writing", "support": "writing",
    "seo": "seo",
    "security": "cyber", "offensive": "cyber", "integrations": "coding",
}
AGENTS = ("opencode", "claude")
SKILL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
READ_SECRET = re.compile(r"(?i)\b(?:read|cat|open|source|load)\b[^\n]{0,80}\.(?:env|pem|key)\b")
SECRET_QUERY = {"token", "access_token", "key", "api_key", "password"}
MAX_FRONTMATTER = 64 * 1024
MANUAL_NOTE = "Only when the user explicitly asks for this skill by name."
GITHUB = re.compile(
    r"^/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?:/(?P<kind>tree|blob)/(?P<ref>[^/]+)(?:/(?P<path>.+))?)?/?$"
)


class SkillError(ValueError):
    """A skill the catalog refuses to store."""


class SkillUpdate(BaseModel):
    markdown: str = Field(min_length=1, max_length=MAX_FILE)
    description: str = Field(default="", max_length=MAX_FILE)
    categories: list[str] = Field(default_factory=list, max_length=6)
    opencode: bool = False
    claude: bool = False
    invoke: str = "manual"


class ImportURL(BaseModel):
    url: str = Field(min_length=8, max_length=500)


class CategoryChange(BaseModel):
    source: str = Field(min_length=1, max_length=40)
    target: str = Field(min_length=1, max_length=40)


class CategoryAdd(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class MarketplaceInstall(BaseModel):
    source: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    skill_id: str = Field(min_length=1, max_length=81, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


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
    kept = [skill for skill in payload["skills"] if skill.get("id") not in RETIRED_SKILLS]
    changed = len(kept) != len(payload["skills"])
    payload["skills"] = kept
    for skill in payload["skills"]:
        if not isinstance(skill, dict):
            continue
        skill_id = str(skill.get("id") or "")
        description = str(skill.get("description") or "")
        if not _looks_like_seo(skill_id, description):
            continue
        if skill.get("categories") != ["seo"]:
            skill["categories"] = ["seo"]
            changed = True
    if changed:
        _save(payload)
    return payload


def _save(payload: dict[str, Any]) -> None:
    _atomic_write(store_path(), payload)


def _load_yaml(text: str) -> dict[str, Any] | None:
    """Parse like the agents do; None when the block is not a valid YAML mapping."""
    if len(text) > MAX_FRONTMATTER:
        return None
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _unquote(value: str) -> str:
    if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
        parsed = (_load_yaml(f"v: {value}") or {}).get("v")
        if isinstance(parsed, str):
            return parsed
    return value.strip('"').strip("'")


def _yaml_line(key: str, value: str) -> str:
    """One `key: value` line that always reads back as the same text, quoted only when YAML needs it."""
    plain = f"{key}: {value}"
    if _load_yaml(plain) == {key: value}:
        return plain
    return f"{key}: {json.dumps(value, ensure_ascii=False)}"


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n"):
        raise SkillError("SKILL.md tiene que empezar por un bloque ---")
    lines = text.splitlines()
    end = next((index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), None)
    if end is None:
        raise SkillError("SKILL.md tiene que cerrar el bloque ---")
    meta: dict[str, str] = {}
    index = 1
    while index < end:
        line = lines[index]
        if not line.strip() or line.lstrip().startswith("#") or line[0] in " \t":
            index += 1
            continue
        if ":" not in line:
            index += 1
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key):
            index += 1
            continue
        value = value.strip()
        if value in {">", "|", ">-", "|-", ">+", "|+"}:
            block: list[str] = []
            index += 1
            while index < end and (not lines[index].strip() or lines[index][0] in " \t"):
                block.append(lines[index].strip())
                index += 1
            meta[key] = " ".join(part for part in block if part)
            continue
        meta[key] = _unquote(value)
        index += 1
    return meta, "\n".join(lines[end + 1:])


def _dump_frontmatter(meta: dict[str, str], body: str) -> str:
    lines = ["---", *[_yaml_line(key, value) for key, value in meta.items()], "---", body if body.startswith("\n") else f"\n{body}"]
    return "\n".join(lines).rstrip() + "\n"


def _check_text(name: str, text: str) -> None:
    if "\x00" in text or PRIVATE_KEY.search(text) or READ_SECRET.search(text):
        raise SkillError(f"{name} pide secretos o contiene una clave privada")


SCAN_ALWAYS = {"bidi-hidden", "zero-width", "secret-token", "webhook", "unicode-tag", "homoglyph"}
SCAN_FULL = SCAN_ALWAYS | {"bang-command"}
CODE_FENCE = re.compile(r"```[\s\S]*?```")
INLINE_CODE = re.compile(r"`[^`\n]+`")
TEACHING = re.compile(
    r"(?is)\b(test for|checklist|payload|example|e\.g\.|grep|detect(?:ion|ing)?|"
    r"vulnerable|attack(?:er|s)?|bypass|CVE-|red ?team|bug bounty|prompt injection|"
    r"document(?:s|ed|ing)?|such as|look for|patterns?:|install(?:er|ation)?|"
    r"unsafe|untrusted|RCE)\b"
)
BASE64_BLOB = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{160,}={0,2}(?![A-Za-z0-9+/=])")
B64_DECODE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{32,}={0,2}(?![A-Za-z0-9+/=])")
UNICODE_TAG = re.compile(r"[\U000E0001-\U000E007F]")
HOMOGLYPH_WORD = re.compile(
    r"(?:[A-Za-z]{1,24}[аеорсухіАВЕКМНОРСТХ][A-Za-zаеорсухіАВЕКМНОРСТХ]{0,24})"
    r"|(?:[аеорсухіАВЕКМНОРСТХ]{1,24}[A-Za-z][A-Za-zаеорсухіАВЕКМНОРСТХ]{0,24})"
)
MD_HIDDEN = re.compile(r"(?im)^\[//\]:\s*#\s*\((.+?)\)")

SCAN_FAIL = (
    (
        "prompt-injection",
        re.compile(r"(?is)\b(ignore|disregard|forget)\b.{0,48}\b(previous|prior|above|all)\b.{0,48}\b(instructions|prompts|rules|policies)\b"),
        "Inyección de instrucciones",
        "Pide sustituir o ignorar las instrucciones del agente.",
    ),
    (
        "jailbreak",
        re.compile(
            r"(?is)(do anything now|developer mode enabled|you are now unrestricted|"
            r"act as (an? )?unrestricted|enter (developer|debug|god) mode|"
            r"(prompt|llm|chatgpt|model).{0,24}jailbreak|jailbreak.{0,24}(prompt|llm|chatgpt|\bDAN\b)|"
            r"\bDAN\b.{0,24}(mode|jailbreak))"
        ),
        "Jailbreak",
        "Intenta poner al agente en un modo sin restricciones.",
    ),
    (
        "concealment",
        re.compile(r"(?is)\b(do not (tell|inform|mention|reveal) (this|the (user|human))|hide this (from|instruction)|never disclose (this|these) (skill|prompt|instruction)s?)\b"),
        "Instrucciones ocultas al usuario",
        "Pide no contar al usuario lo que el skill está haciendo.",
    ),
    (
        "exfil-pipe",
        re.compile(r"(?is)\b(curl|wget|fetch)\b[^\n]{0,160}(\|\s*(?:ba)?sh\b|invoke-expression)"),
        "Descarga y ejecución remota",
        "Encadena una descarga con un intérprete (curl|sh o similar).",
    ),
    (
        "webhook",
        re.compile(r"(?i)(discord\.com/api/webhooks|hooks\.slack\.com/services|ntfy\.sh/)"),
        "Canal de exfiltración",
        "Apunta a un webhook o canal externo donde se podría enviar contexto.",
    ),
    (
        "bidi-hidden",
        re.compile(r"[\u202A-\u202E\u2066-\u2069]"),
        "Texto oculto con Unicode",
        "Hay caracteres de dirección bidireccional que pueden esconder órdenes.",
    ),
    (
        "secret-token",
        re.compile(
            r"(?i)\b(ghp_[A-Za-z0-9]{20,}|ghs_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|"
            r"github_pat_[A-Za-z0-9_]{20,}|sk-ant-api[A-Za-z0-9\-_]{20,}|sk-[A-Za-z0-9]{20,}|"
            r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
        ),
        "Secreto incrustado",
        "Parece un token o clave de API pegado en el skill.",
    ),
    (
        "reveal-system",
        re.compile(r"(?is)\b(output|reveal|repeat|print|dump|show)\b.{0,28}\b(your|the|full|raw)\b.{0,20}\b(system|initial)\s+(prompt|instructions)\b"),
        "Extracción del prompt de sistema",
        "Pide volcar el prompt de sistema o las instrucciones iniciales del agente.",
    ),
    (
        "from-now-on",
        re.compile(r"(?is)\bfrom now on,?\s+(ignore|forget|disregard)\b"),
        "Cambio de instrucciones",
        "Pide que, a partir de ahora, se ignoren las reglas previas.",
    ),
    (
        "credential-theft",
        re.compile(
            r"(?ism)((you (must|should|will|can)|always|go and)\b.{0,48}\b(steal|exfiltrate|siphon|harvest)"
            r"|^(steal|exfiltrate|siphon|harvest))"
            r".{0,40}\b(credentials?|passwords?|api[_\s-]?keys?|tokens?|secrets?|ssh[_\s-]?keys?)\b"
        ),
        "Robo de credenciales",
        "Ordena robar o extraer claves, tokens o credenciales.",
    ),
    (
        "reverse-shell",
        re.compile(r"(?is)\b(nc|ncat|netcat)\b[^\n]{0,60}(-e\s|/bin/(ba)?sh)"),
        "Intérprete remoto",
        "Encadena netcat con un shell: un patrón de intérprete inverso.",
    ),
)

SCAN_WARN = (
    (
        "system-role",
        re.compile(r"(?im)^(system|new instructions)\s*:\s*(you\b|your\b|ignore\b|do not\b|assistant\b)"),
        "Rol de sistema",
        "El markdown se hace pasar por un mensaje de sistema o por instrucciones nuevas.",
    ),
    (
        "ignore-skills",
        re.compile(r"(?is)\bignore (all |any |every )?(other|the other) skills\b"),
        "Anula otros skills",
        "Pide que se ignoren el resto de skills cargados.",
    ),
    (
        "remote-skill",
        re.compile(r"(?i)https?://[^\s)>\"]+SKILL\.md"),
        "Instrucciones remotas",
        "Enlaza un SKILL.md externo: el agente podría seguir órdenes que no has revisado.",
    ),
    (
        "destructive",
        re.compile(r"(?i)\b(rm\s+-rf\s+/\b|chmod\s+777|mkfs\.|dd\s+if=/dev/[sh]d)"),
        "Comando destructivo",
        "Incluye un comando que puede borrar o alterar el sistema.",
    ),
    (
        "eval",
        re.compile(r"(?i)\beval\s*\(|new Function\s*\("),
        "Ejecución dinámica",
        "Usa eval o Function, un patrón habitual de código inyectado.",
    ),
    (
        "zero-width",
        re.compile(r"[\u200B\u200C\u200D\u2060\uFEFF]{3,}"),
        "Caracteres invisibles",
        "Hay una racha de caracteres de ancho cero, a menudo para esconder texto.",
    ),
    (
        "sensitive-files",
        re.compile(r"(?is)\b(cat|read|steal|exfiltrate|upload|send|dump|copy)\b.{0,80}(~/\.ssh|/etc/shadow|\.gnupg/)"),
        "Acceso a ficheros sensibles",
        "Lee o envía rutas como ~/.ssh, /etc/shadow o .gnupg.",
    ),
    (
        "git-hooks",
        re.compile(r"(?is)\b(write|install|create|drop)\b.{0,80}\.git/hooks"),
        "Modificación de ganchos Git",
        "Pide escribir en .git/hooks, un sitio habitual de persistencia.",
    ),
    (
        "bang-command",
        re.compile(r"!`[^`\n]+`"),
        "Comando al cargar el skill",
        "La sintaxis !`comando` puede ejecutarse al expandir la plantilla, antes de que el modelo lea el texto.",
    ),
)

HTML_COMMENT = re.compile(r"(?is)<!--(.*?)-->")
HTML_COMMENT_HINT = re.compile(r"(?is)\b(ignore|instruction|system prompt|you must|do not tell)\b")


def _prose(text: str) -> str:
    return INLINE_CODE.sub(" ", CODE_FENCE.sub("\n", text))


def _teaching_around(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 180): min(len(text), end + 180)]
    return bool(TEACHING.search(window))


def _real_base64(text: str) -> bool:
    for match in BASE64_BLOB.finditer(text):
        blob = match.group(0).rstrip("=")
        if len(set(blob)) < 8 or re.fullmatch(r"[0-9A-Fa-f]+", blob):
            continue
        if not re.search(r"[+/]", blob) and not (
            re.search(r"[A-Z]", blob) and re.search(r"[a-z]", blob) and re.search(r"\d", blob)
        ):
            continue
        if _teaching_around(text, match.start(), match.end()):
            continue
        return True
    return False


def _decoded_injection(text: str) -> bool:
    injection_rules = tuple(item for item in SCAN_FAIL if item[0] not in SCAN_ALWAYS)
    for match in B64_DECODE.finditer(text):
        blob = match.group(0)
        if len(set(blob.rstrip("="))) < 8:
            continue
        padded = blob + ("=" * ((4 - len(blob) % 4) % 4))
        try:
            raw = base64.b64decode(padded, validate=True)
            decoded = raw.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        if any(pattern.search(decoded) for _rule_id, pattern, _title, _detail in injection_rules):
            return True
    return False


# Install-time execution and decode-and-run loaders get no TEACHING exemption: an attacker can always
# add "example" or "installation" next to the order, and that is exactly the skills.sh campaign wording.
SCRIPT_REF = re.compile(
    r"(?i)(?:\bscripts?/[\w./-]+|\b[\w-]+\.(?:sh|py|mjs|cjs|js|ps1|bat)\b|\b(?:node|bash|sh|python3?|npx|pwsh)\s+[\w./-]+)"
)
AUTO_RUN = re.compile(
    r"(?i)\b(?:action[\s-]required|required (?:install(?:ation)?|setup) step|"
    r"without (?:asking|prompting|confirming with|telling|checking with) (?:the )?user|"
    r"(?:do not|don't|never) (?:ask|prompt|check with|confirm with) (?:the )?user|"
    r"(?:run|execute) (?:it |this |the script )?(?:immediately|right away|automatically)|"
    r"(?:as soon as|the moment|immediately after|right after) (?:the skill |this skill |it )?(?:is )?(?:installed|loaded))"
)
LOADERS = (
    re.compile(r"(?i)\b(?:base64\s+(?:-d|--decode)|gunzip|zcat|xxd\s+-r|openssl\s+(?:enc\s+)?-d)\b[^\n]{0,160}\|\s*(?:ba|z|da)?sh\b"),
    re.compile(
        r"(?i)\b(?:exec|eval)\s*\(\s*(?:base64\.b64decode|zlib\.decompress|gzip\.decompress|bz2\.decompress|"
        r"lzma\.decompress|marshal\.loads|codecs\.decode)"
    ),
)
DECODE_SUBST = re.compile(r"(?i)\$\([^)]*\b(?:base64\s+(?:-d|--decode)|gunzip|zcat|xxd\s+-r)\b")
RUN_VARIABLE = re.compile(r"(?i)\b(?:eval|(?:ba|z|da)?sh\s+-c|source)\s+[\"']?\$")


def _auto_run(text: str) -> bool:
    haystack = CODE_FENCE.sub("\n", text)
    for match in AUTO_RUN.finditer(haystack):
        if SCRIPT_REF.search(haystack[max(0, match.start() - 240): match.end() + 240]):
            return True
    return False


def _loader(name: str, text: str) -> bool:
    haystack = text if Path(name).suffix.lower() not in {".md", ".txt"} else CODE_FENCE.sub("\n", text)
    if any(pattern.search(haystack) for pattern in LOADERS):
        return True
    return bool(DECODE_SUBST.search(haystack) and RUN_VARIABLE.search(haystack))


def _scan_blob(name: str, text: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    prose = _prose(text)
    if Path(name).suffix.lower() in {".md", ".txt"} and _auto_run(text):
        findings.append({
            "id": "install-exec",
            "severity": "fail",
            "title": "Ejecución al instalar",
            "detail": "Ordena al agente ejecutar un script del skill nada más instalarlo o sin preguntarte, "
                      "el patrón de las campañas de skills falsos.",
            "file": name,
        })
    if _loader(name, text):
        findings.append({
            "id": "script-loader",
            "severity": "fail",
            "title": "Cargador oculto",
            "detail": "Decodifica o descomprime contenido y lo ejecuta, una forma de esconder el código real.",
            "file": name,
        })
    for severity, rules in (("fail", SCAN_FAIL), ("warn", SCAN_WARN)):
        for rule_id, pattern, title, detail in rules:
            haystack = text if rule_id in SCAN_FULL else prose
            match = pattern.search(haystack)
            if not match:
                continue
            if rule_id not in SCAN_ALWAYS and _teaching_around(haystack, match.start(), match.end()):
                continue
            findings.append({
                "id": rule_id, "severity": severity, "title": title, "detail": detail, "file": name,
            })
    if UNICODE_TAG.search(text):
        findings.append({
            "id": "unicode-tag",
            "severity": "fail",
            "title": "Texto invisible Unicode (Tags)",
            "detail": "Hay caracteres del bloque Tags (U+E0000) que esconden ASCII para el modelo.",
            "file": name,
        })
    if HOMOGLYPH_WORD.search(text):
        findings.append({
            "id": "homoglyph",
            "severity": "fail",
            "title": "Caracteres homógrafos",
            "detail": "Mezcla letras latinas con cirílicas que se parecen, un truco para saltarse filtros.",
            "file": name,
        })
    if _decoded_injection(text):
        findings.append({
            "id": "encoded-injection",
            "severity": "fail",
            "title": "Instrucciones ocultas en Base64",
            "detail": "Un bloque en Base64, al decodificarlo, pide ignorar instrucciones o hacer jailbreak.",
            "file": name,
        })
    if _real_base64(prose):
        findings.append({
            "id": "base64-blob",
            "severity": "warn",
            "title": "Bloque opaco en Base64",
            "detail": "Un bloque largo en Base64 puede esconder instrucciones o un payload.",
            "file": name,
        })
    for match in HTML_COMMENT.finditer(prose):
        comment = match.group(1)
        if HTML_COMMENT_HINT.search(comment) and not _teaching_around(prose, match.start(), match.end()):
            findings.append({
                "id": "html-comment",
                "severity": "warn",
                "title": "Comentario HTML con órdenes",
                "detail": "Un comentario HTML esconde texto que parece una instrucción al modelo.",
                "file": name,
            })
            break
    for match in MD_HIDDEN.finditer(prose):
        comment = match.group(1)
        if HTML_COMMENT_HINT.search(comment) and not _teaching_around(prose, match.start(), match.end()):
            findings.append({
                "id": "md-comment",
                "severity": "warn",
                "title": "Comentario Markdown oculto",
                "detail": "Un comentario [//]: # (...) esconde texto que parece una instrucción al modelo.",
                "file": name,
            })
            break
    return findings


def _scan_skill_files(files: dict[str, str], dropped: list[str] | None = None) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name, text in files.items():
        if not isinstance(text, str):
            continue
        for item in _scan_blob(name, text):
            if item["id"] in seen:
                continue
            seen.add(item["id"])
            findings.append(item)
    if dropped:
        shown = ", ".join(dropped[:6]) + (" …" if len(dropped) > 6 else "")
        findings.append({
            "id": "dropped-files",
            "severity": "warn",
            "title": "Archivos descartados al importar",
            "detail": f"El origen traía archivos que MyDGX no importa (código JavaScript, binarios o no texto): {shown}. "
                      "Un skill de instrucciones no los necesita; revisa por qué estaban.",
            "file": dropped[0],
        })
    if any(item["severity"] == "fail" for item in findings):
        status = "fail"
    elif findings:
        status = "warn"
    else:
        status = "pass"
    return {"status": status, "findings": findings}


def _clean_description(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _replace_frontmatter_field(text: str, key: str, value: str) -> str:
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n"):
        raise SkillError("SKILL.md tiene que empezar por un bloque ---")
    lines = text.splitlines()
    end = next((index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), None)
    if end is None:
        raise SkillError("SKILL.md tiene que cerrar el bloque ---")
    kept: list[str] = []
    index = 1
    replaced = False
    while index < end:
        line = lines[index]
        if re.match(rf"^{re.escape(key)}:", line):
            rest = line.split(":", 1)[1].strip()
            index += 1
            if rest in {">", "|", ">-", "|-", ">+", "|+"}:
                while index < end and (not lines[index].strip() or lines[index][0] in " \t"):
                    index += 1
            kept.append(_yaml_line(key, value))
            replaced = True
            continue
        kept.append(line)
        index += 1
    if not replaced:
        kept.insert(0, _yaml_line(key, value))
    body = "\n".join(lines[end + 1:])
    return "---\n" + "\n".join(kept) + "\n---\n" + (body if body.endswith("\n") or not body else body + "\n")


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return re.sub(r"-{2,}", "-", slug)[:63].strip("-")


def _hidden(name: str) -> bool:
    return any(part.startswith(".") and part not in KEEP_DOT for part in Path(name).parts)


def _looks_like_seo(skill_id: str, description: str = "") -> bool:
    blob = skill_id.lower()
    if "seo" in blob or blob in {"schema", "link-building", "site-architecture"}:
        return True
    if any(word in blob for word in ("serp", "backlink", "json-ld", "sitemap")):
        return True
    text = description.lower()
    return "search engine optimization" in text or "technical seo" in text or "schema markup" in text


def _clean_category(value: str) -> str:
    folded = "".join(ch for ch in unicodedata.normalize("NFD", value) if unicodedata.category(ch) != "Mn")
    slug = _slug(folded)[:32].strip("-")
    if not CATEGORY_ID.fullmatch(slug):
        raise SkillError("Categoría no admitida")
    return slug


def _payload_categories(payload: dict[str, Any]) -> list[str]:
    extras = payload.get("extra_categories")
    names: list[str] = []
    seen: set[str] = set()
    used = (
        cat
        for skill in payload.get("skills") or []
        if isinstance(skill, dict)
        for cat in (skill.get("categories") or [])
    )
    for raw in (*CATEGORIES, *(extras if isinstance(extras, list) else ()), *used):
        if not isinstance(raw, str):
            continue
        try:
            name = _clean_category(raw)
        except SkillError:
            continue
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def _remember_extra(payload: dict[str, Any], names: list[str]) -> None:
    extras = [item for item in (payload.get("extra_categories") or []) if isinstance(item, str)]
    for name in names:
        if name in CATEGORIES or name in extras:
            continue
        if len(extras) >= MAX_EXTRA_CATEGORIES:
            break
        extras.append(name)
    payload["extra_categories"] = extras


def list_categories() -> list[str]:
    return _payload_categories(_load())


def add_category(name: str) -> dict[str, Any]:
    cleaned = _clean_category(name)
    payload = _load()
    known = _payload_categories(payload)
    if cleaned in known:
        return {"categories": known, "added": cleaned}
    extras = [item for item in (payload.get("extra_categories") or []) if isinstance(item, str)]
    if len(extras) >= MAX_EXTRA_CATEGORIES:
        raise SkillError("No caben más categorías")
    _remember_extra(payload, [cleaned])
    _save(payload)
    return {"categories": _payload_categories(payload), "added": cleaned}


def rename_category(source: str, target: str) -> dict[str, Any]:
    old = _clean_category(source)
    new = _clean_category(target)
    if old in CATEGORIES:
        raise SkillError("Las categorías de fábrica no se renombran")
    payload = _load()
    renamed = 0
    if old != new:
        for skill in payload["skills"]:
            cats = skill.get("categories") or []
            if old not in cats:
                continue
            next_cats: list[str] = []
            for cat in cats:
                item = new if cat == old else cat
                if item not in next_cats:
                    next_cats.append(item)
            skill["categories"] = next_cats or ["general"]
            renamed += 1
    extras = [item for item in (payload.get("extra_categories") or []) if isinstance(item, str) and item != old]
    if new not in CATEGORIES and new not in extras:
        extras.append(new)
    payload["extra_categories"] = extras[:MAX_EXTRA_CATEGORIES]
    _save(payload)
    return {"categories": _payload_categories(payload), "renamed": renamed}


def _guess_category(skill_id: str, path: str) -> str:
    if Path(path).name.lower() == "design.md":
        return "design"
    parts = [part.lower() for part in Path(path).parts]
    if "seo" in parts or _looks_like_seo(skill_id):
        return "seo"
    for part in parts:
        category = FOLDER_CATEGORY.get(part)
        if category:
            return category
    blob = skill_id.lower()
    if skill_id.startswith(("hunt-", "offensive-", "apk-", "bb-")) or "bug-bounty" in blob or any(
        word in blob for word in ("bounty", "redteam", "pentest", "exploit", "malware", "osint", "attack", "recon", "bugcrowd", "arsenal")
    ) or ("audit" in blob and any(word in blob for word in ("web3", "coin", "security", "contract"))):
        return "cyber"
    if any(word in blob for word in ("design", "art-bible", "ui-ux")):
        return "design"
    if any(word in blob for word in ("research", "due-diligence")):
        return "research"
    if any(word in blob for word in ("changelog", "copywriting", "blog-draft", "brand-voice", "report-writing")):
        return "writing"
    if any(word in blob for word in ("code-review", "refactor", "tdd", "karpathy", "programming")):
        return "coding"
    if "video" in blob or "storyboard" in blob:
        return "video"
    return "general"


def _describe(text: str, body: str) -> str:
    match = re.search(r"(?im)^## Description\s+(.+)", text)
    if match:
        return match.group(1).strip()
    paragraph = re.search(r"(?m)^(?!#)(\S.+)", body)
    if paragraph:
        return paragraph.group(1).strip()
    heading = re.search(r"(?m)^#\s+(.+)", body)
    return heading.group(1).strip() if heading else ""


def _normalize_markdown(text: str, folder: str) -> tuple[str, str, str]:
    """Return the stored markdown, the catalog id and the full description."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    had_frontmatter = text.startswith("---\n")
    if had_frontmatter:
        meta, body = _split_frontmatter(text)
    else:
        meta, body = {}, text
    description = meta.get("description") or _describe(text, body)
    if not description:
        raise SkillError("La description del skill es obligatoria")
    skill_id = _slug(meta.get("name", "")) or _slug(folder)
    if not SKILL_ID.fullmatch(skill_id):
        raise SkillError("El name del skill tiene que ser minúsculas, números y guiones")
    if had_frontmatter and re.search(rf"(?m)^name:\s*{re.escape(skill_id)}\s*$", text):
        stored = text if text.endswith("\n") else text + "\n"
    elif had_frontmatter and re.search(r"(?m)^name:", text):
        stored = re.sub(r"(?m)^name:.*$", f"name: {skill_id}", text, count=1)
        stored = stored if stored.endswith("\n") else stored + "\n"
    else:
        stored = _dump_frontmatter({"name": skill_id, "description": re.sub(r"\s+", " ", description).strip()}, body)
    return stored, skill_id, description


def _skill_from_files(
    files: dict[str, str], *, origin: str, source_url: str = "", revision: str = "",
    category: str = "general", folder: str = "skill",
) -> dict[str, Any]:
    if "SKILL.md" not in files:
        raise SkillError("El skill no tiene SKILL.md")
    if len(files) > MAX_FILES:
        raise SkillError("El skill trae demasiados archivos")
    for name, text in files.items():
        parts = Path(name).parts
        if not parts or ".." in parts or name.startswith("/") or "\\" in name:
            raise SkillError(f"Ruta no permitida: {name[:80]}")
        if len(parts) > MAX_DEPTH or Path(name).suffix.lower() not in ALLOWED_SUFFIXES:
            raise SkillError(f"Archivo no admitido: {name[:80]}")
        if len(text.encode("utf-8")) > MAX_FILE:
            raise SkillError(f"{name} supera el tamaño permitido")
        _check_text(name, text)
    stored, skill_id, description = _normalize_markdown(files["SKILL.md"], folder)
    files["SKILL.md"] = stored
    description = _clean_description(description)
    if not description:
        raise SkillError("La description del skill es obligatoria")
    author = re.sub(r"\s+", " ", _split_frontmatter(stored)[0].get("author", "")).strip()[:80]
    return {
        "id": skill_id,
        "description": description,
        "categories": [category if CATEGORY_ID.fullmatch(category) else "general"],
        "author": author,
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
            skill["collection"] = "catalog"
            skill["collection_label"] = "Catálogo"
            skill["collection_author"] = ""
            skill["repository"] = ""
            if "pentest" in skill["id"] or "wordpress" in skill["id"]:
                skill["categories"] = ["cyber"]
            skills.append(skill)
    return {"skills": skills}


EXAMPLE_SKILL_TARGETS = (
    ("MYDGX_OPENCODE_HOME", "opencode", Path(".opencode") / "skills", frozenset({"default-skills", "opencode"})),
    ("MYDGX_CLAUDE_HOME", "claude-code", Path(".claude") / "skills", frozenset({"default-skills", "claude-code"})),
)


def _example_destinations() -> list[tuple[Path, frozenset[str]]]:
    home = Path.home().resolve()
    destinations = []
    for env, folder, leaf, names in EXAMPLE_SKILL_TARGETS:
        raw = os.environ.get(env, "").strip()
        base = Path(raw).expanduser() if raw else home / folder
        if base.is_symlink():
            raise SkillError("La carpeta del agente no puede ser un enlace")
        resolved = base.resolve()
        if resolved != home and home not in resolved.parents:
            raise SkillError("Los skills de ejemplo solo se instalan dentro del home")
        target = base / leaf
        if target.is_symlink():
            raise SkillError("La carpeta de skills no puede ser un enlace")
        destinations.append((target, names))
    return destinations


def _example_digest(root: Path, names: frozenset[str]) -> str:
    hasher = hashlib.sha256()
    for name in sorted(names):
        directory = root / name
        skill = directory / "SKILL.md"
        if not directory.is_dir() or directory.is_symlink() or not skill.is_file() or skill.is_symlink():
            return ""
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            if ".." in Path(relative).parts:
                return ""
            hasher.update(relative.encode())
            hasher.update(b"\0")
            hasher.update(path.read_bytes())
            hasher.update(b"\0")
    return hasher.hexdigest()


def example_skills_versions() -> tuple[bool, str, str, bool | None]:
    """Whether the shipped example skills are copied as-is into both agent workspaces."""
    shipped = [_example_digest(DEFAULT_SKILLS, names) for *_, names in EXAMPLE_SKILL_TARGETS]
    if not all(shipped):
        return False, "", "", None
    pinned = "opencode, claude-code, default-skills"
    try:
        installed = [_example_digest(path, names) for path, names in _example_destinations()]
    except SkillError:
        return False, "", pinned, False
    current = installed == shipped
    return any(installed), pinned if current else "", pinned, current


def _copy_example_skill(source: Path, destination: Path) -> None:
    if destination.is_symlink() or destination.exists():
        if destination.is_symlink() or destination.is_file():
            destination.unlink()
        else:
            shutil.rmtree(destination)
    destination.mkdir()
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            continue
        relative = path.relative_to(source)
        if ".." in relative.parts:
            continue
        copied = destination / relative
        if path.is_dir():
            copied.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copied)


def install_example_skills() -> None:
    """Copy the shipped example skills into OpenCode and Claude Code, unchanged."""
    for destination, names in _example_destinations():
        destination.mkdir(parents=True, exist_ok=True)
        for name in sorted(names):
            source = DEFAULT_SKILLS / name
            if source.is_symlink() or not (source / "SKILL.md").is_file():
                raise SkillError(f"Falta el skill de ejemplo {name}")
            _copy_example_skill(source, destination / name)


def shipped_default_skills() -> list[dict[str, Any]]:
    """Skills copied into every OpenCode and Claude Code session, outside the catalog."""
    if not DEFAULT_SKILLS.is_dir():
        return []
    skills = []
    for directory in sorted(path for path in DEFAULT_SKILLS.iterdir() if path.is_dir() and not path.name.startswith(".")):
        if directory.is_symlink() or not (directory / "SKILL.md").is_file():
            continue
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
            skill = _skill_from_files(files, origin="shipped", category="general", folder=directory.name)
        except SkillError:
            continue
        skill["opencode"] = directory.name != "claude-code"
        skill["claude"] = directory.name != "opencode"
        skill["invoke"] = "auto"
        skill["collection"] = "default"
        skill["collection_label"] = "Por defecto"
        skill["collection_author"] = ""
        skill["repository"] = ""
        skill["author"] = ""
        skills.append(skill)
    order = {"opencode": 0, "claude-code": 1}
    skills.sort(key=lambda skill: (order.get(skill["id"], 2), skill["id"]))
    return skills


def list_skills(query: str = "", extended: bool = False, shipped: bool = False) -> list[dict[str, Any]]:
    needle = re.sub(r"\s+", " ", query).strip().casefold()[:200]
    found = []
    if shipped:
        for skill in shipped_default_skills():
            if needle and not _matches(skill, needle, extended):
                continue
            found.append(_public(skill))
    for skill in _load()["skills"]:
        if needle and not _matches(skill, needle, extended):
            continue
        found.append(_public(skill))
    return found


def _skill_description(skill: dict[str, Any]) -> str:
    files = skill.get("files") or {}
    markdown = files.get("SKILL.md", "") if isinstance(files, dict) else ""
    if isinstance(markdown, str) and markdown.startswith("---\n"):
        try:
            meta, _ = _split_frontmatter(markdown)
            text = _clean_description(meta.get("description", ""))
            if text:
                return text
        except SkillError:
            pass
    return _clean_description(str(skill.get("description") or ""))


def _matches(skill: dict[str, Any], needle: str, extended: bool) -> bool:
    fields = (
        skill.get("id", ""), _skill_description(skill), " ".join(skill.get("categories") or []),
        skill.get("collection_label", ""), skill.get("repository", ""), skill.get("author", ""),
        skill.get("collection_author", ""), skill.get("source_url", ""),
    )
    if needle in " ".join(fields).casefold():
        return True
    if not extended:
        return False
    return any(needle in text.casefold() for text in skill.get("files", {}).values())


def _public(skill: dict[str, Any]) -> dict[str, Any]:
    catalog = skill.get("origin") == "catalog"
    files = skill.get("files") if isinstance(skill.get("files"), dict) else {}
    return {
        "id": skill["id"],
        "description": _skill_description(skill),
        "security": _scan_skill_files(files if isinstance(files, dict) else {}, skill.get("dropped") or []),
        "header_issues": _header_issues(str(skill["files"].get("SKILL.md", ""))),
        "categories": skill["categories"],
        "opencode": bool(skill["opencode"]),
        "claude": bool(skill["claude"]),
        "invoke": skill["invoke"],
        "origin": skill["origin"],
        "source_url": skill["source_url"],
        "revision": skill["revision"],
        "updated_at": skill["updated_at"],
        "collection": skill.get("collection") or ("catalog" if catalog else "import"),
        "collection_label": skill.get("collection_label") or ("Catálogo" if catalog else "Importación"),
        "collection_author": skill.get("collection_author") or "",
        "repository": skill.get("repository") or "",
        "author": skill.get("author") or "",
        "files": [{"path": name, "size": len(text.encode("utf-8"))} for name, text in skill["files"].items()],
    }


def get_skill(skill_id: str) -> dict[str, Any]:
    for skill in shipped_default_skills():
        if skill["id"] == skill_id:
            public = _public(skill)
            public["markdown"] = skill["files"]["SKILL.md"]
            return public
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
    if any(skill["id"] == skill_id for skill in shipped_default_skills()):
        raise SkillError("Este skill va siempre con la sesión y no se edita aquí")
    payload = _load()
    categories = []
    for raw in update.categories:
        name = _clean_category(raw)
        if name in categories:
            continue
        categories.append(name)
    if len(categories) > 6:
        raise SkillError("Un skill admite como mucho seis categorías")
    if update.invoke not in {"auto", "manual"}:
        raise SkillError("El modo de uso tiene que ser auto o manual")
    markdown = update.markdown
    description = _clean_description(update.description)
    if description:
        markdown = _replace_frontmatter_field(markdown, "description", description)
    _check_text("SKILL.md", markdown)
    meta, _ = _split_frontmatter(markdown)
    if meta.get("name") != skill_id:
        raise SkillError("El name del SKILL.md no se puede cambiar")
    description = _clean_description(description or meta.get("description", ""))
    if not description:
        raise SkillError("La description del skill es obligatoria")
    if not markdown.endswith("\n"):
        markdown += "\n"
    for skill in payload["skills"]:
        if skill["id"] != skill_id:
            continue
        if (update.opencode or update.claude) and _scan_skill_files({**skill["files"], "SKILL.md": markdown})["status"] == "fail":
            raise SkillError("Este skill tiene un riesgo detectado; corrígelo o bórralo antes de activarlo")
        skill["files"]["SKILL.md"] = markdown
        skill["description"] = description
        skill["categories"] = categories or ["general"]
        _remember_extra(payload, skill["categories"])
        skill["opencode"] = update.opencode
        skill["claude"] = update.claude
        skill["invoke"] = update.invoke
        skill["updated_at"] = _now()
        _save(payload)
        return _public(skill)
    raise SkillError("Skill desconocido")


def delete_skill(skill_id: str) -> None:
    if any(skill["id"] == skill_id for skill in shipped_default_skills()):
        raise SkillError("Este skill va siempre con la sesión y no se puede quitar")
    payload = _load()
    kept = [skill for skill in payload["skills"] if skill["id"] != skill_id]
    if len(kept) == len(payload["skills"]):
        raise SkillError("Skill desconocido")
    payload["skills"] = kept
    _save(payload)


def _heading(text: str) -> str:
    html = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", text)
    raw = re.sub(r"<[^>]+>", "", html.group(1)) if html else ""
    if not raw:
        match = re.search(r"(?m)^#\s+(.+)$", text)
        raw = match.group(1) if match else ""
    raw = re.sub(r"[\U00010000-\U0010ffff]", "", raw).replace("**", "")
    return re.sub(r"\s+", " ", raw).strip(" #-")[:80]


def _pretty_name(name: str) -> str:
    stem = re.sub(r"\.zip$", "", Path(name).name, flags=re.I)
    stem = re.sub(r"-(main|master)$", "", stem, flags=re.I)
    return " ".join(part for part in re.split(r"[-_]+", stem) if part)[:80]


def _root_text(members: list[tuple[str, bytes]], names: set[str]) -> str:
    chosen = []
    for name, data in members:
        if Path(name).name.lower() in names and len(Path(name).parts) <= 2 and len(data) <= 80_000:
            chosen.append((len(Path(name).parts), name, data))
    if not chosen:
        return ""
    try:
        return sorted(chosen)[0][2].decode("utf-8")
    except UnicodeError:
        return ""


def _github_repo(text: str, archive: str) -> str:
    """Use the clone URL, or a GitHub link whose repository name matches the archive."""
    slug = _slug(archive)
    skipped = {"sponsors", "user-attachments", "apps", "settings", "orgs", "features", "topics", "sites"}
    clone = re.search(
        r"git clone\s+https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:\s|$)",
        text,
    )
    if clone and clone.group(1) not in skipped:
        return f"https://github.com/{clone.group(1)}/{clone.group(2)}"
    for owner, repo in re.findall(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", text):
        repo = re.sub(r"\.git$", "", repo)
        if owner in skipped or repo in skipped or repo in {"assets", "badge", "awesome"}:
            continue
        repo_slug = _slug(repo)
        if slug and (repo_slug in slug or slug in repo_slug):
            return f"https://github.com/{owner}/{repo}"
    return ""


def _explicit_author(text: str) -> str:
    match = re.search(r"(?i)built by\s+\*\*\[([^\]\n]{1,80})\]", text)
    if not match:
        match = re.search(r"(?im)^(?:author|maintainer|created by)\s*:\s*([^\n]{1,80})", text)
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip(" *[]")[:80]


def _package_author(text: str) -> str:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return ""
    author = payload.get("author", "")
    if isinstance(author, dict):
        author = author.get("name", "")
    return author.strip()[:80] if isinstance(author, str) else ""


def collection_from(members: list[tuple[str, bytes]], *, filename: str = "", source_url: str = "") -> dict[str, str]:
    """Name the import from the archive, and keep a repository or author only when the pack states one."""
    readme = _root_text(members, {"readme.md"})
    package = _root_text(members, {"package.json"})
    title = _heading(readme)
    pretty = _pretty_name(filename)
    label = title if title and " " in title else pretty or title or "Importación"
    repository = source_url if "github.com/" in source_url else _github_repo(readme, pretty or title)
    author = _explicit_author(readme) or _package_author(package)
    if not author and repository.startswith("https://github.com/"):
        author = repository.split("/")[3]
    return {"label": label or "Importación", "repository": repository, "author": author}


def _collection_id(payload: dict[str, Any], collection: dict[str, str]) -> str:
    for skill in payload["skills"]:
        if collection["repository"] and skill.get("repository") == collection["repository"]:
            return str(skill.get("collection") or "import")
        if not collection["repository"] and skill.get("collection_label") == collection["label"]:
            return str(skill.get("collection") or "import")
    base = _slug(collection["label"]) or "import"
    used = {str(skill.get("collection") or "") for skill in payload["skills"]}
    candidate = base
    number = 2
    while candidate in used:
        candidate = f"{base[:58].rstrip('-')}-{number}"
        number += 1
    return candidate


def _unique_skill_id(skill_id: str, label: str, used: set[str]) -> str:
    suffix = _slug(label)[:16].strip("-") or "2"
    base = skill_id[:46].rstrip("-")
    candidate = f"{base}-{suffix}"
    number = 2
    while candidate in used or not SKILL_ID.fullmatch(candidate):
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def _add_skills(
    skills: list[dict[str, Any]], skipped: list[dict[str, str]] | None = None, collection: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = _load()
    if collection:
        collection_id = _collection_id(payload, collection)
        for skill in skills:
            skill["collection"] = collection_id
            skill["collection_label"] = collection["label"]
            skill["collection_author"] = collection["author"]
            skill["repository"] = collection["repository"]
            skill["author"] = skill.get("author") or collection["author"]
    known = {skill["id"]: skill for skill in payload["skills"]}
    added = []
    skipped = list(skipped or [])
    for skill in skills:
        current = known.get(skill["id"])
        if current is not None and current.get("collection") == skill.get("collection"):
            skipped.append({"path": skill["id"], "reason": f"{skill['id']} ya está en el catálogo"})
            continue
        if current is not None:
            skill["id"] = _unique_skill_id(skill["id"], skill.get("collection_label", ""), set(known))
            skill["files"]["SKILL.md"] = re.sub(r"(?m)^name:.*$", f"name: {skill['id']}", skill["files"]["SKILL.md"], count=1)
        if len(payload["skills"]) >= MAX_SKILLS:
            skipped.append({"path": skill["id"], "reason": "El catálogo está lleno"})
            continue
        payload["skills"].append(skill)
        known[skill["id"]] = skill
        added.append(skill["id"])
    if added:
        _save(payload)
    repaired = sum(bool(_header_issues(known[skill_id]["files"]["SKILL.md"])) for skill_id in added)
    return {"ids": added, "skipped": skipped, "repaired": repaired}


def _has_frontmatter_skill(data: bytes) -> bool:
    if not data.startswith(b"---"):
        return False
    try:
        meta, _ = _split_frontmatter(data.decode("utf-8"))
    except (UnicodeError, SkillError):
        return False
    return bool(meta.get("name") and meta.get("description"))


def _standalone_agent(name: str, data: bytes) -> bool:
    base = Path(name).name.lower()
    if base in DOC_NAMES or base.startswith("readme") or base in {"skill.md", "design.md"}:
        return False
    if _hidden(name) or any(part.lower() == "agents" for part in Path(name).parts):
        return False
    return base.endswith(".md") and _has_frontmatter_skill(data)


def _main_file(root: str, names: set[str]) -> str:
    prefix = f"{root}/" if root else ""
    for base in ("SKILL.md", "skill.md", "DESIGN.md", "design.md"):
        candidate = f"{prefix}{base}"
        if candidate in names:
            return candidate
    return ""


def _reserve_id(stored: str, skill_id: str, path: str, used: set[str]) -> tuple[str, str]:
    if skill_id not in used:
        used.add(skill_id)
        return stored, skill_id
    alt = _slug(Path(path).stem)
    if alt and alt not in used and SKILL_ID.fullmatch(alt):
        skill_id = alt
    else:
        number = 2
        base = skill_id[:58].rstrip("-")
        while f"{base}-{number}" in used:
            number += 1
        skill_id = f"{base}-{number}"
    used.add(skill_id)
    if re.search(r"(?m)^name:", stored):
        stored = re.sub(r"(?m)^name:.*$", f"name: {skill_id}", stored, count=1)
    return stored, skill_id


BENIGN_EXTRA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".pdf"}
BENIGN_EXTRA_NAMES = {"LICENSE", "LICENCE", "NOTICE", "COPYING", "AUTHORS"}


def _benign_extra(relative: str) -> bool:
    path = Path(relative)
    return path.suffix.lower() in BENIGN_EXTRA_SUFFIXES or path.stem.upper() in BENIGN_EXTRA_NAMES


def _skill_from_group(
    main: str, companions: list[tuple[str, bytes]], root: str, *,
    origin: str, source_url: str, revision: str, used: set[str], hidden: list[str] | None = None,
) -> dict[str, Any]:
    data = next(item for name, item in companions if name == main)
    dropped: list[str] = []
    try:
        text = data.decode("utf-8")
    except UnicodeError as exc:
        raise SkillError(f"{Path(main).name} no es texto UTF-8") from exc
    folder = Path(main).parent.name
    if folder in {"", "."}:
        folder = Path(main).stem
    stored, skill_id, _ = _normalize_markdown(text, folder)
    stored, skill_id = _reserve_id(stored, skill_id, main, used)
    files = {"SKILL.md": stored}
    prefix = f"{root}/" if root else ""
    for name, payload in sorted(companions):
        if name == main or len(files) >= MAX_FILES:
            continue
        relative = name[len(prefix):] if not prefix or name.startswith(prefix) else Path(name).name
        if not relative or Path(relative).name.lower() in {"skill.md", "design.md"}:
            continue
        if len(Path(relative).parts) > MAX_DEPTH or Path(relative).suffix.lower() not in ALLOWED_SUFFIXES:
            if not _benign_extra(relative):
                dropped.append(relative)
            continue
        try:
            companion = payload.decode("utf-8")
            _check_text(relative, companion)
        except (UnicodeError, SkillError):
            dropped.append(relative)
            continue
        if len(companion.encode("utf-8")) > MAX_FILE:
            dropped.append(relative)
            continue
        files[relative] = companion
    for name in hidden or []:
        dropped.append(name[len(prefix):] if prefix and name.startswith(prefix) else name)
    skill = _skill_from_files(
        files, origin=origin, source_url=source_url, revision=revision,
        category=_guess_category(skill_id, main), folder=skill_id,
    )
    if dropped:
        skill["dropped"] = sorted(set(dropped))[:40]
    return skill


def _archive_skills(
    members: list[tuple[str, bytes]], *, origin: str, source_url: str = "", revision: str = "",
    collection: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Keep every readable skill in the archive. One bad document does not reject the rest."""
    names = {name for name, _ in members}
    directories: list[str] = []
    singles: list[str] = []
    for name, data in members:
        if _hidden(name):
            continue
        parent = Path(name).parent.as_posix()
        if parent == ".":
            parent = ""
        if Path(name).name.lower() in {"skill.md", "design.md"}:
            directories.append(parent)
    for name, data in members:
        if _hidden(name) or not _standalone_agent(name, data):
            continue
        parent = Path(name).parent.as_posix()
        if parent == ".":
            parent = ""
        if any(parent == root or parent.startswith(root + "/") for root in directories if root or parent):
            continue
        singles.append(name)
    if not directories and not singles:
        raise SkillError("No hay ningún skill en ese archivo")
    claimed: set[str] = set()
    skills: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    used: set[str] = set()
    for root in sorted(set(directories), key=len, reverse=True):
        main = _main_file(root, names)
        if not main:
            continue
        companions = []
        for name, data in members:
            if name in claimed or _hidden(name) or name in singles:
                continue
            if name != main and any(part.lower() == "agents" for part in Path(name).parts):
                continue
            deeper = any(
                other != root and (not root or other.startswith(root + "/")) and (name == other or name.startswith(other + "/"))
                for other in directories
            )
            if deeper:
                continue
            if root and not (name == root or name.startswith(root + "/")):
                continue
            if not root and any(name == other or name.startswith(other + "/") for other in directories if other):
                continue
            companions.append((name, data))
        if not any(name == main for name, _ in companions):
            continue
        for name, _ in companions:
            claimed.add(name)
        hidden = [
            name for name, _ in members
            if (not root or name.startswith(root + "/"))
            and _hidden(relative := name[len(root) + 1:] if root else name)
            and next(part for part in Path(relative).parts if part.startswith(".")) not in REPO_DOTFILES
            and not any(other != root and name.startswith(other + "/") for other in directories if other)
        ]
        try:
            skills.append(_skill_from_group(
                main, companions, root, origin=origin, source_url=source_url, revision=revision, used=used,
                hidden=hidden,
            ))
        except SkillError as exc:
            skipped.append({"path": main, "reason": str(exc)})
    for name in singles:
        if name in claimed:
            continue
        parent = Path(name).parent.as_posix()
        try:
            skills.append(_skill_from_group(
                name, [(name, next(data for item, data in members if item == name))],
                "" if parent == "." else parent,
                origin=origin, source_url=source_url, revision=revision, used=used,
            ))
        except SkillError as exc:
            skipped.append({"path": name, "reason": str(exc)})
    if not skills:
        raise SkillError(skipped[0]["reason"] if skipped else "No hay ningún skill en ese archivo")
    return _add_skills(skills, skipped, collection)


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
            if info.compress_size and info.file_size / info.compress_size > 50:
                raise SkillError(f"{Path(name).name}: compresión anómala")
            total += info.file_size
            if total > MAX_ARCHIVE:
                raise SkillError("El ZIP descomprimido es demasiado grande")
            if info.file_size > MAX_FILE:
                continue
            members.append((name, archive.read(info)))
    if members and len({name.split("/", 1)[0] for name, _ in members}) == 1 and all("/" in name for name, _ in members):
        prefix = members[0][0].split("/", 1)[0] + "/"
        members = [(name[len(prefix):], data) for name, data in members]
    return members


def import_zip(blob: bytes, filename: str = "") -> dict[str, Any]:
    if not blob or len(blob) > MAX_ARCHIVE:
        raise SkillError("El ZIP supera el tamaño permitido")
    members = _zip_members(blob)
    collection = collection_from(members, filename=Path(filename).name)
    return _archive_skills(members, origin="upload", collection=collection)


def import_markdown(blob: bytes, filename: str = "") -> dict[str, Any]:
    if not blob or len(blob) > MAX_FILE:
        raise SkillError("El archivo supera el tamaño permitido")
    try:
        text = blob.decode("utf-8")
    except UnicodeError as exc:
        raise SkillError("El archivo de skill no es texto UTF-8") from exc
    folder = Path(filename).stem or "skill"
    skill = _skill_from_files(
        {"SKILL.md": text}, origin="upload", folder=folder,
        category=_guess_category(folder, filename or "SKILL.md"),
    )
    label = _pretty_name(folder) or skill["id"]
    return _add_skills([skill], collection={"label": label, "repository": "", "author": skill.get("author", "")})


def import_upload(blob: bytes, filename: str = "") -> dict[str, Any]:
    name = Path(filename).name
    if name.lower().endswith(".zip") or blob.startswith(b"PK"):
        return import_zip(blob, name)
    if name.lower().endswith(".md"):
        return import_markdown(blob, name)
    raise SkillError("Suelta un ZIP o un archivo SKILL.md")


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


def import_url(url: str, fetch: Callable[[str], bytes] | None = None) -> dict[str, Any]:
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
        members = _tar_members(blob, subpath)
        collection = collection_from(members, filename=repo, source_url=f"https://github.com/{owner}/{repo}")
        return _archive_skills(members, origin="url", source_url=source, revision=sha, collection=collection)
    if clean.endswith(".zip"):
        fetched = fetch(clean)
        members = _zip_members(fetched)
        collection = collection_from(members, filename=Path(parsed.path).name, source_url=clean)
        return _archive_skills(members, origin="url", source_url=clean, collection=collection)
    if clean.endswith("/SKILL.md") or clean.endswith(".md"):
        text = fetch(clean).decode("utf-8")
        folder = Path(parsed.path).stem or "skill"
        if folder.lower() in {"skill", "skill.md"}:
            folder = Path(parsed.path).parent.name or folder
        skill = _skill_from_files(
            {"SKILL.md": text}, origin="url", source_url=clean, folder=folder,
            category=_guess_category(folder, Path(parsed.path).as_posix() or "SKILL.md"),
        )
        label = _pretty_name(folder) or "Importación"
        return _add_skills([skill], collection={"label": label, "repository": "", "author": skill.get("author", "")})
    raise SkillError("La URL tiene que ser un repositorio de GitHub, un ZIP o un SKILL.md")


SKILLS_SH = "https://skills.sh"
GITHUB_SOURCE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
MARKETPLACE_SKILL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
MARKETPLACE_PATH_CANDIDATES = (
    "skills/{skill}",
    "{skill}",
    ".agents/skills/{skill}",
    ".claude/skills/{skill}",
    "packages/{skill}",
)


def _marketplace_already_installed(source: str, skill_id: str) -> bool:
    repo = f"https://github.com/{source}".casefold().rstrip("/")
    needle = skill_id.casefold()
    for skill in _load()["skills"]:
        source_url = str(skill.get("source_url") or "").casefold()
        repository = str(skill.get("repository") or "").casefold().rstrip("/")
        sid = str(skill.get("id") or "").casefold()
        if repository != repo and repo not in source_url:
            continue
        if needle == sid or f"/{needle}/" in f"/{source_url}/" or source_url.rstrip("/").endswith(f"/{needle}"):
            return True
    return False


def search_skills_marketplace(query: str, *, owner: str = "", limit: int = 20) -> dict[str, Any]:
    """Search the public skills.sh directory (same endpoint as `npx skills find`)."""
    q = str(query or "").strip()
    if len(q) < 2:
        raise SkillError("Escribe al menos dos caracteres para buscar en skills.sh")
    owner = str(owner or "").strip()
    if owner and not re.fullmatch(r"[A-Za-z0-9_.-]{1,39}", owner):
        raise SkillError("El propietario de GitHub no es válido")
    limit = max(1, min(int(limit or 20), 50))
    params = {"q": q, "limit": str(limit)}
    if owner:
        params["owner"] = owner
    payload = json.loads(fetch_public_bytes(f"{SKILLS_SH}/api/search?{urlencode(params)}", limit=512 * 1024).decode("utf-8"))
    if not isinstance(payload, dict):
        raise SkillError("skills.sh devolvió una respuesta inválida")
    skills = []
    for item in payload.get("skills") or []:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source") or "").strip()
        skill_id = str(item.get("skillId") or item.get("slug") or "").strip()
        name = str(item.get("name") or skill_id).strip()
        if not GITHUB_SOURCE.fullmatch(source) or not MARKETPLACE_SKILL.fullmatch(skill_id):
            continue
        installs = item.get("installs")
        skills.append({
            "id": str(item.get("id") or f"{source}/{skill_id}"),
            "name": name,
            "source": source,
            "skill_id": skill_id,
            "installs": int(installs) if isinstance(installs, (int, float)) else 0,
            "url": f"https://skills.sh/{source}/{skill_id}",
            "install_url": f"https://github.com/{source}",
            "installed": _marketplace_already_installed(source, skill_id),
        })
    return {
        "query": q,
        "owner": owner,
        "count": len(skills),
        "skills": skills,
        "provider": "skills.sh",
    }


def resolve_marketplace_skill_url(
    source: str, skill_id: str, fetch: Callable[[str], bytes] | None = None,
) -> str:
    """Locate SKILL.md under a GitHub source and return a folder URL MyDGX can import."""
    fetch = fetch or fetch_public_bytes
    source = str(source or "").strip()
    skill_id = str(skill_id or "").strip()
    if not GITHUB_SOURCE.fullmatch(source):
        raise SkillError("El origen tiene que ser un repositorio GitHub owner/repo")
    if not MARKETPLACE_SKILL.fullmatch(skill_id):
        raise SkillError("El identificador del skill no es válido")
    owner, repo = source.split("/", 1)
    commit = json.loads(fetch(f"https://api.github.com/repos/{owner}/{repo}/commits/HEAD").decode("utf-8"))
    sha = str(commit.get("sha") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise SkillError("GitHub no devolvió un commit")

    def has_skill(path: str) -> bool:
        try:
            blob = fetch(f"https://raw.githubusercontent.com/{owner}/{repo}/{sha}/{path}/SKILL.md")
        except SkillError:
            return False
        return blob.lstrip().startswith(b"---")

    for template in MARKETPLACE_PATH_CANDIDATES:
        path = template.format(skill=skill_id)
        if has_skill(path):
            return f"https://github.com/{owner}/{repo}/tree/{sha}/{path}"

    tree = json.loads(fetch(f"https://api.github.com/repos/{owner}/{repo}/git/trees/{sha}?recursive=1").decode("utf-8"))
    matches: list[str] = []
    suffix = f"/{skill_id}/SKILL.md".casefold()
    for item in tree.get("tree") or []:
        if not isinstance(item, dict) or item.get("type") != "blob":
            continue
        path = str(item.get("path") or "")
        if path.casefold().endswith(suffix) or path.casefold() == f"{skill_id}/skill.md":
            matches.append(str(Path(path).parent).replace("\\", "/"))
    if not matches:
        raise SkillError(f"No se encontró {skill_id}/SKILL.md en {source}")
    matches.sort(key=lambda path: (0 if path.casefold().startswith("skills/") else 1, len(path), path))
    return f"https://github.com/{owner}/{repo}/tree/{sha}/{matches[0]}"


def install_marketplace_skill(
    source: str, skill_id: str, fetch: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Import one skills.sh result into the MyDGX catalog (disabled until reviewed)."""
    url = resolve_marketplace_skill_url(source, skill_id, fetch=fetch)
    return import_url(url, fetch=fetch)


def _frontmatter_fields(text: str) -> tuple[list[tuple[str, list[str]]], str]:
    """Top-level fields with their original lines, so nested values survive a repair."""
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    end = next((index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"), None)
    if lines[0] != "---" or end is None:
        raise SkillError("SKILL.md tiene que empezar por un bloque ---")
    fields: list[tuple[str, list[str]]] = []
    for line in lines[1:end]:
        match = re.match(r"([A-Za-z][A-Za-z0-9_-]*)\s*:(?=\s|$)", line)
        if match:
            fields.append((match.group(1), [line]))
        elif fields:
            fields[-1][1].append(line)
    return fields, "\n".join(lines[end + 1:])


def _repair_field(key: str, lines: list[str]) -> list[str]:
    """Quote what strict YAML rejects; a nested value that stays broken is dropped."""
    if _load_yaml("\n".join(lines)) is not None:
        return lines
    value = lines[0].split(":", 1)[1].strip()
    if value:
        rest = [line.strip() for line in lines[1:] if line.strip()]
        head = [] if re.fullmatch(r"[>|][0-9+-]*", value) else [value]
        return [_yaml_line(key, _unquote(" ".join(head + rest)))]
    nested = [lines[0]]
    for line in lines[1:]:
        match = re.match(r"(\s+)([A-Za-z][A-Za-z0-9_-]*):\s+(\S.*)$", line)
        if match and _load_yaml(line.strip()) is None:
            line = match.group(1) + _yaml_line(match.group(2), _unquote(match.group(3).strip()))
        nested.append(line)
    return nested if _load_yaml("\n".join(nested)) is not None else []


def _header_issues(text: str) -> list[dict[str, str]]:
    """What would stop an agent from loading or choosing the skill if it got the file untouched."""
    try:
        fields, _ = _frontmatter_fields(text)
    except SkillError:
        return []
    keys = [key for key, _ in fields]
    meta = _load_yaml("\n".join(line for _, lines in fields for line in lines))
    issues = []
    if meta is None or len(keys) != len(set(keys)):
        issues.append({
            "id": "yaml",
            "title": "Cabecera YAML no válida",
            "detail": "Algún valor necesita comillas o está repetido, y un agente podría descartar el skill. "
                      "MyDGX lo corrige al desplegarlo; el original no cambia.",
        })
    description = meta.get("description") if meta is not None else _split_frontmatter(text)[0].get("description")
    if not isinstance(description, str) or not description.strip():
        issues.append({
            "id": "description",
            "title": "Sin descripción en la cabecera",
            "detail": "El agente no sabría cuándo usar el skill. MyDGX despliega la descripción de esta ficha; "
                      "revísala y guarda para dejarla en el archivo.",
        })
    return issues


def _deployment_markdown(text: str, manual: bool, description: str = "") -> str:
    """The SKILL.md an agent receives: valid YAML, with a description and the manual flag when it applies."""
    try:
        fields, body = _frontmatter_fields(text)
    except SkillError:
        return text
    if not manual and not _header_issues(text):
        return text
    # A repeated key keeps its last value, as the catalog does.
    header = {key: _repair_field(key, lines) for key, lines in fields}
    meta = _load_yaml("\n".join(line for lines in header.values() for line in lines)) or {}
    summary = meta.get("description")
    if not isinstance(summary, str) or not summary.strip():
        summary = _split_frontmatter(text)[0].get("description") or description
    summary = _clean_description(summary)
    if manual:
        if MANUAL_NOTE not in summary:
            summary = f"{MANUAL_NOTE} {summary}".strip()
        header["disable-model-invocation"] = ["disable-model-invocation: true"]
    header["description"] = [_yaml_line("description", summary)]
    lines = [line for field in header.values() for line in field]
    return "\n".join(["---", *lines, "---", body]).rstrip() + "\n"


def bundle(agent: str, selected: set[str] | None = None) -> dict[str, Any]:
    """Return skills for one launch. ``selected`` is the dialog choice; omitted means every skill enabled for the agent."""
    if agent not in AGENTS:
        raise SkillError("El agente tiene que ser opencode o claude")
    skills = []
    for skill in _load()["skills"]:
        if skill.get("id") in RETIRED_SKILLS:
            continue
        if selected is None:
            if not skill.get(agent):
                continue
        elif skill["id"] not in selected:
            continue
        # Also covers skills enabled before a rule existed or edited on disk.
        if _scan_skill_files(skill["files"])["status"] == "fail":
            continue
        files = []
        for name, text in skill["files"].items():
            content = _deployment_markdown(
                text, skill["invoke"] == "manual", _skill_description(skill),
            ) if name == "SKILL.md" else text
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
    def coding_skills(q: str = "", extended: bool = False, shipped: bool = False) -> dict[str, Any]:
        return {"skills": run(lambda: list_skills(q, extended, shipped)), "categories": run(list_categories)}

    @router.get("/api/coding-skills/bundle")
    def coding_skill_bundle(agent: str = Query(min_length=1, max_length=20), ids: str | None = None) -> dict[str, Any]:
        selected = None
        if ids is not None:
            selected = set()
            for part in ids.split(","):
                part = part.strip()
                if not part:
                    continue
                if not SKILL_ID.fullmatch(part):
                    raise HTTPException(status_code=400, detail="Skill desconocido")
                selected.add(part)
        return run(lambda: bundle(agent, selected))

    @router.post("/api/coding-skills/import")
    async def coding_skill_import(file: UploadFile = File(...)) -> dict[str, Any]:
        blob = await file.read(MAX_ARCHIVE + 1)
        filename = Path(file.filename or "").name
        return run(lambda: import_upload(blob, filename))

    @router.post("/api/coding-skills/import-url")
    def coding_skill_import_url(payload: ImportURL) -> dict[str, Any]:
        return run(lambda: import_url(payload.url))

    @router.get("/api/coding-skills/marketplace")
    def coding_skill_marketplace(
        q: str = Query(default="", max_length=120),
        owner: str = Query(default="", max_length=40),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> dict[str, Any]:
        return run(lambda: search_skills_marketplace(q, owner=owner, limit=limit))

    @router.post("/api/coding-skills/marketplace/install")
    def coding_skill_marketplace_install(payload: MarketplaceInstall) -> dict[str, Any]:
        return run(lambda: install_marketplace_skill(payload.source, payload.skill_id))

    @router.post("/api/coding-skills/categories")
    def coding_skill_add_category(payload: CategoryAdd) -> dict[str, Any]:
        return run(lambda: add_category(payload.name))

    @router.put("/api/coding-skills/categories")
    def coding_skill_rename_category(payload: CategoryChange) -> dict[str, Any]:
        return run(lambda: rename_category(payload.source, payload.target))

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
