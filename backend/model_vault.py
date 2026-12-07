"""Removable-volume model vault: portable Hugging Face caches + MyDGX configs."""

from __future__ import annotations

import json
import os
import re
import shutil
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
        items.append({
            "repo_id": repo,
            "size": int(model.get("size") or 0),
            "formats": list(model.get("formats") or []),
            "partial_downloads": int(model.get("partial_downloads") or 0),
            "incomplete_shards": int(model.get("incomplete_shards") or 0),
            "revision": str(model.get("revision") or ""),
            "path": str(model.get("path") or ""),
        })
    return sorted(items, key=lambda item: item["repo_id"].casefold())


def copy_tree(source: Path, destination: Path, *, progress: Progress | None = None, label: str = "") -> int:
    """Copy a directory tree as regular files (no external symlinks; hardlinks expanded)."""
    if not source.is_dir():
        raise FileNotFoundError(str(source))
    destination.mkdir(parents=True, exist_ok=True)
    copied = 0
    files = [item for item in source.rglob("*") if item.is_file()]
    total = max(1, len(files))
    for index, item in enumerate(files, start=1):
        relative = item.relative_to(source)
        if ".." in relative.parts:
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if item.is_symlink():
            # Materialize symlink targets that stay inside the source tree.
            try:
                resolved = item.resolve(strict=True)
            except OSError:
                continue
            if not str(resolved).startswith(str(source.resolve()) + os.sep) and resolved != source.resolve():
                continue
            if resolved.is_file():
                shutil.copy2(resolved, target)
                copied += resolved.stat().st_size
        else:
            shutil.copy2(item, target)
            copied += item.stat().st_size
        if progress and index % 25 == 0:
            progress(min(99.0, 5 + (index / total) * 85), f"{label}: {index}/{total} archivos")
    return copied


def profiles_for_repos(profiles: list[dict[str, Any]], repo_ids: set[str]) -> list[dict[str, Any]]:
    selected = []
    wanted = {repo.casefold() for repo in repo_ids}
    for profile in profiles:
        models = [profile]
        try:
            extra = json.loads(profile.get("additional_models_json") or "[]")
            if isinstance(extra, list):
                models = [profile, *[item for item in extra if isinstance(item, dict)]]
        except (TypeError, json.JSONDecodeError):
            pass
        hit = False
        for model in models:
            blob = " ".join(
                str(model.get(key) or "")
                for key in ("model_repo", "source_id", "model_ref", "model_alias", "vllm_recipe")
            ).casefold()
            if any(repo in blob for repo in wanted):
                hit = True
                break
        if not hit:
            continue
        selected.append({
            key: profile.get(key)
            for key in (
                "id", "name", "engine", "task", "model_ref", "model_alias", "model_repo",
                "model_filename", "model_files", "mmproj_repo", "mmproj_filename",
                "runtime_backend", "endpoint_url", "api_protocol", "vllm_recipe",
                "context_size", "estimated_memory_mb", "port", "port_auto",
                "input_modalities", "output_modalities", "input_modalities_json",
                "output_modalities_json", "additional_models_json",
                "timeout_seconds", "temperature", "top_p", "top_k", "min_p",
                "repeat_penalty", "presence_penalty", "reasoning_off", "reasoning_effort",
                "spec_type", "draft_filename", "spec_draft_n_max", "flash_attention",
                "cache_type_k", "cache_type_v", "jinja", "gpu_layers", "threads",
                "parallel", "batch_size", "ubatch_size",
            )
            if key in profile and profile.get(key) is not None
        })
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
    progress: Progress | None = None,
) -> dict[str, Any]:
    root = vault_root_for_mount(mountpoint)
    selected = [repo for repo in dict.fromkeys(repo_ids) if REPO_RE.fullmatch(repo)]
    if not selected:
        raise ValueError("Selecciona al menos un modelo Hugging Face")
    by_repo = {str(item.get("repo_id") or ""): item for item in local_models}
    missing = [repo for repo in selected if repo not in by_repo]
    if missing:
        raise ValueError(f"Modelo no instalado en caché: {missing[0]}")
    needed = sum(int(by_repo[repo].get("size") or 0) for repo in selected)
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
        if destination.exists():
            shutil.rmtree(destination)
        if progress:
            progress(2 + (index - 1) * (90 / max(1, len(selected))), f"Copiando {repo}")
        copied = copy_tree(
            source,
            destination,
            progress=progress,
            label=repo,
        )
        bytes_copied += copied
        exported.append({
            "repo_id": repo,
            "hub_folder": hub_folder_name(repo),
            "size": int(by_repo[repo].get("size") or copied),
            "formats": by_repo[repo].get("formats") or [],
            "revision": by_repo[repo].get("revision") or "",
        })
    repo_set = set(selected)
    profile_slice = profiles_for_repos(profiles, repo_set)
    specialty_slice = {
        key: value for key, value in specialties.items()
        if any(repo.casefold() in key.casefold() for repo in selected)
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
        if destination.exists():
            shutil.rmtree(destination)
        bytes_copied += copy_tree(source, destination, progress=progress, label=repo)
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
