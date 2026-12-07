"""Removable-volume model vault: portable Hugging Face caches + MyDGX configs."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

VAULT_DIRNAME = "mydgx-model-vault"
MANIFEST_NAME = "manifest.json"
SCHEMA = "mydgx-model-vault"
SCHEMA_VERSION = 1
EXPORT_CONFIRM = "COPIAR MODELOS"
IMPORT_CONFIRM = "RESTAURAR MODELOS"
MOUNT_RE = re.compile(r"^(/media|/mnt|/run/media|/Volumes)/[A-Za-z0-9._+@%-][A-Za-z0-9._+@%/-]*$")
REPO_RE = re.compile(r"^(?!.*\.\.)[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_NEEDED_FILE = re.compile(r"\.(?:safetensors|gguf|bin|pt|pth|onnx|json|jinja|txt|md|model)$", re.IGNORECASE)
_PROFILE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
PROFILE_ENGINES = frozenset({
    "llama.cpp", "ollama", "vllm", "sglang", "tensorrt-llm", "openai-compatible",
    "comfyui", "diffusers", "whisper", "riva", "nvidia-nim", "privacy-filter",
})
SYSTEM_MOUNTS = frozenset({
    "/", "/boot", "/boot/efi", "/efi", "/home", "/var", "/usr", "/opt",
    "/tmp", "/dev", "/proc", "/sys", "/run", "/snap",
})
Progress = Callable[[float, str], None]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hub_folder_name(repo_id: str) -> str:
    return f"models--{repo_id.replace('/', '--')}"


def repo_from_hub_folder(name: str) -> str:
    return name.removeprefix("models--").replace("--", "/")


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def directory_bytes(path: Path) -> int:
    total = 0
    if not path.is_dir():
        return 0
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def is_allowed_mount(mountpoint: str) -> bool:
    path = Path(mountpoint)
    if not path.is_absolute() or not path.is_dir() or path.is_symlink():
        return False
    resolved = str(path.resolve())
    if resolved in SYSTEM_MOUNTS or resolved.startswith("/snap/"):
        return False
    if MOUNT_RE.fullmatch(resolved):
        return True
    # Also accept explicitly mounted physical volumes elsewhere (e.g. /data/usb).
    return resolved.startswith(("/media/", "/mnt/", "/run/media/", "/Volumes/"))


def vault_root_for_mount(mountpoint: str) -> Path:
    if not is_allowed_mount(mountpoint):
        raise ValueError("Punto de montaje no permitido para el vault de modelos")
    root = Path(mountpoint).resolve() / VAULT_DIRNAME
    if not str(root).startswith(str(Path(mountpoint).resolve()) + os.sep):
        raise ValueError("Ruta de vault inválida")
    return root


def writable_mount(mountpoint: str) -> bool:
    root = Path(mountpoint)
    probe = root / f".mydgx-vault-write-{os.getpid()}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        with suppress_os():
            probe.unlink(missing_ok=True)
        return False


def suppress_os():
    from contextlib import suppress
    return suppress(OSError)


def list_vault_targets(partitions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Writable external mounts suitable for multi-terabyte model copies."""
    targets: list[dict[str, Any]] = []
    for part in partitions:
        mount = str(part.get("mountpoint") or "")
        kind = str(part.get("kind") or "")
        if kind == "virtual" or not is_allowed_mount(mount):
            continue
        if not writable_mount(mount):
            continue
        vault = Path(mount) / VAULT_DIRNAME
        manifest = None
        if (vault / MANIFEST_NAME).is_file():
            try:
                manifest = json.loads((vault / MANIFEST_NAME).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                manifest = {"schema": SCHEMA, "corrupt": True}
        targets.append({
            "mountpoint": mount,
            "device": part.get("device"),
            "filesystem": part.get("filesystem"),
            "total": int(part.get("total") or 0),
            "used": int(part.get("used") or 0),
            "free": int(part.get("free") or 0),
            "percent": part.get("percent"),
            "vault_path": str(vault),
            "has_vault": bool(manifest),
            "vault_models": len((manifest or {}).get("models") or []) if isinstance(manifest, dict) else 0,
            "vault_created_at": (manifest or {}).get("created_at") if isinstance(manifest, dict) else None,
        })
    return sorted(targets, key=lambda item: (-int(item["free"]), item["mountpoint"]))


def inventory_models(local_hf_models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items = []
    for model in local_hf_models:
        repo = str(model.get("repo_id") or "")
        if not REPO_RE.fullmatch(repo):
            continue
        configuration = model.get("configuration") if isinstance(model.get("configuration"), dict) else {}
        items.append({
            "repo_id": repo,
            "size": int(model.get("size") or 0),
            "formats": [str(item) for item in (model.get("formats") or []) if isinstance(item, str)][:6],
            "quantizations": [str(item) for item in (model.get("quantizations") or []) if isinstance(item, str)][:8],
            "tasks": [str(item) for item in (model.get("tasks") or []) if isinstance(item, str)][:6],
            "pipeline_tag": str(model.get("pipeline_tag") or "")[:40],
            "model_type": str(configuration.get("model_type") or "")[:40],
            "file_count": int(model.get("file_count") or 0),
            "downloaded_at": str(model.get("downloaded_at") or "")[:40],
            "partial_downloads": int(model.get("partial_downloads") or 0),
            "incomplete_shards": int(model.get("incomplete_shards") or 0),
            "revision": str(model.get("revision") or ""),
        })
    return sorted(items, key=lambda item: item["repo_id"].casefold())


def directory_payload_bytes(source: Path, hub: Path) -> int:
    """Bytes needed to copy one repo, counting each shared hub blob once."""
    if not source.is_dir():
        return 0
    total = 0
    shared: set[str] = set()
    for item in source.rglob("*"):
        try:
            if item.is_symlink():
                resolved = item.resolve(strict=True)
                if not resolved.is_file() or _within(resolved, source) or not _within(resolved, hub):
                    continue
                key = str(resolved)
                if key in shared:
                    continue
                shared.add(key)
                total += resolved.stat().st_size
            elif item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def _place(
    source: Path,
    destination: Path,
    repo_root: Path,
    hub: Path,
    shared_copies: dict[str, Path],
) -> int:
    """Copy one file. Relative links inside the repo are kept; blobs in the shared hub store are written out."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink() or destination.exists():
        destination.unlink()
    if not source.is_symlink():
        shutil.copy2(source, destination)
        return source.stat().st_size
    raw = os.readlink(source)
    try:
        resolved = source.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(f"Enlace roto en {source.name}") from exc
    if not os.path.isabs(raw):
        candidate = (source.parent / raw).resolve()
        if candidate.is_file() and _within(candidate, repo_root):
            destination.symlink_to(raw)
            return 0
    if resolved.is_file() and _within(resolved, hub):
        previous = shared_copies.get(str(resolved))
        if previous is not None and previous.is_file():
            os.link(previous, destination)
            return 0
        shutil.copy2(resolved, destination)
        shared_copies[str(resolved)] = destination
        return resolved.stat().st_size
    raise ValueError(f"El archivo {source.name} apunta fuera de la caché de Hugging Face")


def copy_tree(
    source: Path,
    destination: Path,
    *,
    hub_dir: Path | None = None,
    progress: Progress | None = None,
    label: str = "",
) -> int:
    """Copy a Hugging Face repo, including snapshot files that link into the shared hub blob store."""
    if not source.is_dir():
        raise FileNotFoundError(str(source))
    hub = (hub_dir or source.parent).resolve()
    repo_root = source.resolve()
    if not _within(repo_root, hub) and repo_root != hub:
        raise ValueError("La carpeta del modelo no está dentro de la caché")
    destination.mkdir(parents=True, exist_ok=True)
    files = [item for item in source.rglob("*") if item.is_file()]
    total = max(1, len(files))
    copied = 0
    shared_copies: dict[str, Path] = {}
    for index, item in enumerate(files, start=1):
        relative = item.relative_to(source)
        if relative.is_absolute() or ".." in relative.parts:
            continue
        try:
            copied += _place(item, destination / relative, repo_root, hub, shared_copies)
        except (OSError, ValueError):
            if _NEEDED_FILE.search(item.name):
                raise
            continue
        if progress and index % 25 == 0:
            progress(min(99.0, 5 + (index / total) * 85), f"{label}: {index}/{total} archivos")
    return copied


def _copy_repo(
    source: Path,
    destination: Path,
    hub: Path,
    *,
    progress: Progress | None = None,
    label: str = "",
) -> int:
    staging = destination.parent / f".mydgx-incoming-{destination.name}"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        copied = copy_tree(source, staging, hub_dir=hub, progress=progress, label=label)
        commit_tree(staging, destination)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return copied


def commit_tree(staging: Path, destination: Path) -> None:
    """Put a finished copy in place. A failure leaves the previous tree where it was."""
    if not staging.is_dir():
        raise FileNotFoundError(str(staging))
    if not destination.exists():
        staging.rename(destination)
        return
    previous = destination.parent / f".mydgx-previous-{destination.name}"
    if previous.exists():
        shutil.rmtree(previous)
    destination.rename(previous)
    try:
        staging.rename(destination)
    except OSError:
        previous.rename(destination)
        raise
    shutil.rmtree(previous, ignore_errors=True)


def expand_repo_selection(
    selected: list[str],
    installed: set[str],
    dependencies: dict[str, list[str]],
) -> tuple[list[str], dict[str, str], list[dict[str, str]]]:
    """Add installed companion repos (DFlash, mmproj, extra models). Missing ones are reported, not invented."""
    installed_cf = {repo.casefold(): repo for repo in installed if REPO_RE.fullmatch(repo)}
    ordered: list[str] = []
    reason: dict[str, str] = {}
    missing: list[dict[str, str]] = []
    seen: set[str] = set()
    queue = [(repo, "") for repo in selected if REPO_RE.fullmatch(repo)]
    while queue and len(ordered) < 800:
        repo, parent = queue.pop(0)
        key = repo.casefold()
        if key in seen:
            continue
        canonical = installed_cf.get(key)
        if canonical is None:
            if parent:
                missing.append({"repo_id": repo, "dependency_of": parent})
            continue
        seen.add(key)
        ordered.append(canonical)
        if parent:
            reason[canonical] = parent
        for dep in dependencies.get(key, []):
            name = str(dep or "").strip()
            if REPO_RE.fullmatch(name) and name.casefold() not in seen:
                queue.append((name, canonical))
    return ordered, reason, missing


def profile_repo_ids(profile: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    models = [profile]
    try:
        extra = json.loads(profile.get("additional_models_json") or "[]")
        if isinstance(extra, list):
            models.extend(item for item in extra if isinstance(item, dict))
    except (TypeError, json.JSONDecodeError):
        pass
    for model in models:
        for key in ("model_repo", "mmproj_repo"):
            value = str(model.get(key) or "").strip()
            if REPO_RE.fullmatch(value):
                found.add(value.casefold())
    return found


def profiles_for_repos(profiles: list[dict[str, Any]], repo_ids: set[str]) -> list[dict[str, Any]]:
    """Keep the stored profile row so a restore can put that model back as it was."""
    wanted = {repo.casefold() for repo in repo_ids}
    selected = []
    for profile in profiles:
        if not profile_repo_ids(profile) & wanted:
            continue
        saved: dict[str, Any] = {}
        for key, value in profile.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z_]{1,64}", key):
                continue
            if isinstance(value, (str, int, float)) or value is None:
                saved[key] = value
        if saved.get("id") and saved.get("name") and saved.get("engine"):
            selected.append(saved)
    return selected


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def export_vault(
    *,
    mountpoint: str,
    repo_ids: list[str],
    hub_dir: Path,
    local_models: list[dict[str, Any]],
    profiles: list[dict[str, Any]],
    specialties: dict[str, list[str]],
    model_settings: dict[str, Any],
    hf_pins: list[dict[str, Any]],
    vllm_recipes: dict[str, Any] | None,
    dependencies: dict[str, list[str]] | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    root = vault_root_for_mount(mountpoint)
    requested = [repo for repo in dict.fromkeys(repo_ids) if REPO_RE.fullmatch(repo)]
    if not requested:
        raise ValueError("Selecciona al menos un modelo Hugging Face")
    by_repo = {str(item.get("repo_id") or ""): item for item in local_models if REPO_RE.fullmatch(str(item.get("repo_id") or ""))}
    known = {repo.casefold() for repo in by_repo}
    missing = [repo for repo in requested if repo.casefold() not in known]
    if missing:
        raise ValueError(f"Modelo no instalado en caché: {missing[0]}")
    selected, dependency_of, missing_dependencies = expand_repo_selection(requested, set(by_repo), dependencies or {})
    needed = 0
    for repo in selected:
        folder = hub_dir / hub_folder_name(repo)
        measured = directory_payload_bytes(folder, hub_dir)
        needed += measured or int(by_repo.get(repo, {}).get("size") or 0)
    free = shutil.disk_usage(Path(mountpoint)).free
    if free < needed + 1_000_000_000:
        raise ValueError(
            f"Espacio insuficiente en {mountpoint}: hacen falta ~{needed / (1024**3):.1f} GiB libres"
        )
    if progress:
        progress(1, "Preparando vault")
    hub_out = root / "huggingface" / "hub"
    configs = root / "configs"
    hub_out.mkdir(parents=True, exist_ok=True)
    configs.mkdir(parents=True, exist_ok=True)
    exported: list[dict[str, Any]] = []
    bytes_copied = 0
    for index, repo in enumerate(selected, start=1):
        source = hub_dir / hub_folder_name(repo)
        if not source.is_dir():
            raise FileNotFoundError(f"Falta la carpeta de caché de {repo}")
        destination = hub_out / hub_folder_name(repo)
        if progress:
            label = f"Copiando {repo}" + (f" (dependencia de {dependency_of[repo]})" if repo in dependency_of else "")
            progress(2 + (index - 1) * (90 / max(1, len(selected))), label)
        bytes_copied += _copy_repo(source, destination, hub_dir, progress=progress, label=repo)
        meta = by_repo.get(repo, {})
        exported.append({
            "repo_id": repo,
            "hub_folder": hub_folder_name(repo),
            "size": directory_payload_bytes(source, hub_dir) or int(meta.get("size") or 0),
            "formats": meta.get("formats") or [],
            "revision": meta.get("revision") or "",
            "dependency_of": dependency_of.get(repo, ""),
        })
    repo_set = set(selected)
    profile_slice = profiles_for_repos(profiles, repo_set)
    specialty_slice = {
        key: value for key, value in specialties.items()
        if isinstance(key, str) and key.casefold().startswith("huggingface:")
        and key.split(":", 1)[1].casefold() in {repo.casefold() for repo in selected}
    }
    settings_slice = {
        key: value for key, value in model_settings.items()
        if key in repo_set or any(key.casefold() == repo.casefold() for repo in selected)
    }
    pins_slice = [row for row in hf_pins if str(row.get("repo_id") or "") in repo_set]
    write_json(configs / "profiles.json", {"schema": "mydgx-model-vault-profiles", "profiles": profile_slice})
    write_json(configs / "specialties.json", {"schema": "mydgx-model-vault-specialties", "assignments": specialty_slice})
    write_json(configs / "model_settings.json", {"schema": "mydgx-model-vault-settings", "models": settings_slice})
    write_json(configs / "hf_file_pins.json", {"schema": "mydgx-model-vault-pins", "pins": pins_slice})
    if vllm_recipes:
        write_json(configs / "vllm-recipes.json", vllm_recipes)
    readme = root / "README.txt"
    readme.write_text(
        "\n".join([
            "MyDGX model vault",
            "=================",
            "",
            "Contiene caches Hugging Face portables (layout hub) y configuraciones MyDGX.",
            "",
            "Restaurar en otro Spark / DGX:",
            "  1. Monta este volumen.",
            "  2. En MyDGX → Sistema → Copia de seguridad → Vault de modelos → Restaurar.",
            "  3. O copia a mano huggingface/hub/models--* hacia $HF_HOME/hub/.",
            "",
            "No incluye secretos (.env), tokens ni claves.",
            "",
        ]),
        encoding="utf-8",
    )
    manifest = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "created_at": utc_now(),
        "source_host": os.uname().nodename if hasattr(os, "uname") else "",
        "mountpoint": str(Path(mountpoint).resolve()),
        "vault_path": str(root),
        "models": exported,
        "bytes_copied": bytes_copied,
        "profiles": len(profile_slice),
        "specialties": len(specialty_slice),
        "settings": len(settings_slice),
        "pins": len(pins_slice),
        "missing_dependencies": missing_dependencies,
    }
    write_json(root / MANIFEST_NAME, manifest)
    if progress:
        progress(100, "Vault listo")
    return manifest


def read_vault_manifest(mountpoint: str) -> dict[str, Any]:
    root = vault_root_for_mount(mountpoint)
    path = root / MANIFEST_NAME
    if not path.is_file():
        raise FileNotFoundError("No hay un vault MyDGX en ese volumen")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema") != SCHEMA:
        raise ValueError("Manifiesto de vault no compatible")
    return payload


def import_vault(
    *,
    mountpoint: str,
    repo_ids: list[str] | None,
    hub_dir: Path,
    progress: Progress | None = None,
) -> dict[str, Any]:
    manifest = read_vault_manifest(mountpoint)
    root = vault_root_for_mount(mountpoint)
    available = {
        str(item.get("repo_id") or ""): item
        for item in (manifest.get("models") or [])
        if isinstance(item, dict) and REPO_RE.fullmatch(str(item.get("repo_id") or ""))
    }
    selected = list(dict.fromkeys(repo_ids or list(available)))
    selected = [repo for repo in selected if repo in available]
    if not selected:
        raise ValueError("No hay modelos seleccionados en el vault")
    needed = sum(int(available[repo].get("size") or 0) for repo in selected)
    free = shutil.disk_usage(hub_dir if hub_dir.exists() else Path.home()).free
    if free < needed + 2_000_000_000:
        raise ValueError(
            f"Espacio insuficiente en la caché local: hacen falta ~{needed / (1024**3):.1f} GiB"
        )
    hub_dir.mkdir(parents=True, exist_ok=True)
    restored: list[str] = []
    bytes_copied = 0
    for index, repo in enumerate(selected, start=1):
        source = root / "huggingface" / "hub" / hub_folder_name(repo)
        if not source.is_dir():
            raise FileNotFoundError(f"Falta {repo} dentro del vault")
        destination = hub_dir / hub_folder_name(repo)
        if progress:
            progress(2 + (index - 1) * (90 / max(1, len(selected))), f"Restaurando {repo}")
        bytes_copied += _copy_repo(source, destination, root / "huggingface" / "hub", progress=progress, label=repo)
        restored.append(repo)
    configs_dir = root / "configs"
    config_payload: dict[str, Any] = {}
    for name in ("profiles.json", "specialties.json", "model_settings.json", "hf_file_pins.json", "vllm-recipes.json"):
        path = configs_dir / name
        if path.is_file():
            try:
                config_payload[name] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
    if progress:
        progress(100, "Restauración completa")
    return {
        "restored": restored,
        "bytes_copied": bytes_copied,
        "configs": config_payload,
        "manifest": {
            "created_at": manifest.get("created_at"),
            "models": len(available),
        },
    }


def apply_saved_profiles(
    connection: sqlite3.Connection,
    profiles: list[dict[str, Any]],
    restored: set[str],
) -> dict[str, int]:
    """Put saved profiles back for the restored repos. A bad row is skipped; the others still apply."""
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(profiles)")}
    restored_cf = {repo.casefold() for repo in restored}
    applied = skipped = 0
    for profile in profiles:
        if not isinstance(profile, dict) or not (profile_repo_ids(profile) & restored_cf):
            continue
        ident = str(profile.get("id") or "")
        engine = str(profile.get("engine") or "")
        if not _PROFILE_ID.fullmatch(ident) or not str(profile.get("name") or "").strip() or engine not in PROFILE_ENGINES:
            skipped += 1
            continue
        fields: dict[str, Any] = {}
        for key, value in profile.items():
            if key == "id" or key not in columns or not re.fullmatch(r"[a-z_]{1,64}", key):
                continue
            if isinstance(value, bool):
                value = int(value)
            if isinstance(value, str) and len(value) > 200_000:
                continue
            if not isinstance(value, (str, int, float)):
                continue
            fields[key] = value
        try:
            connection.execute("SAVEPOINT vault_profile")
            if int(fields.get("active") or 0) == 1 and "active" in columns:
                connection.execute("UPDATE profiles SET active=0 WHERE active=1 AND id<>?", (ident,))
            existing = connection.execute("SELECT id FROM profiles WHERE id=?", (ident,)).fetchone()
            if existing:
                assignment = ", ".join(f"{key}=?" for key in fields)
                connection.execute(
                    f"UPDATE profiles SET {assignment} WHERE id=?",
                    (*fields.values(), ident),
                )
            else:
                names = ["id", *fields]
                marks = ", ".join("?" for _ in names)
                connection.execute(
                    f"INSERT INTO profiles ({', '.join(names)}) VALUES ({marks})",
                    (ident, *fields.values()),
                )
            connection.execute("RELEASE vault_profile")
            applied += 1
        except (sqlite3.Error, TypeError, ValueError):
            connection.execute("ROLLBACK TO vault_profile")
            connection.execute("RELEASE vault_profile")
            skipped += 1
    return {"profiles": applied, "profiles_skipped": skipped}
