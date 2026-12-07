"""Managed vLLM lifecycle for MyDGX: Docker recipes, start/stop, and identity for metrics."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
RECIPES_PATH = ROOT / "config" / "vllm-recipes.json"
CONTAINER_PREFIX = "mydgx-vllm-"
LABEL_COMPONENT = "org.mydgx.component"
LABEL_RECIPE = "org.mydgx.vllm.recipe"
LABEL_MODEL = "org.mydgx.vllm.model"
LABEL_PROFILE = "org.mydgx.vllm.profile"
LABEL_RUNTIME_KEY = "org.mydgx.vllm.runtime_key"
LABEL_SIGNATURE = "org.mydgx.vllm.signature"

IMAGE_RE = re.compile(r"^[A-Za-z0-9._/:@+-]+$")
REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
ARG_RE = re.compile(r"^[A-Za-z0-9._/:@+=,{}\[\]\"'\\ -]{1,512}$")
SAFE_ID_RE = re.compile(r"[^a-z0-9]+")

RunCommand = Callable[[list[str], float], Any]


def _load_catalog() -> dict[str, Any]:
    try:
        payload = json.loads(RECIPES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return {"version": 1, "default_image": "vllm/vllm-openai:latest", "recipes": []}
    return payload if isinstance(payload, dict) else {"version": 1, "default_image": "", "recipes": []}


def vllm_recipe_catalog() -> dict[str, Any]:
    catalog = _load_catalog()
    recipes = [item for item in catalog.get("recipes") or [] if isinstance(item, dict) and item.get("id")]
    return {
        "version": int(catalog.get("version") or 1),
        "default_image": str(catalog.get("default_image") or ""),
        "recipes": recipes,
        "path": str(RECIPES_PATH),
    }


def vllm_recipe_by_id(recipe_id: str) -> dict[str, Any] | None:
    needle = recipe_id.strip()
    if not needle:
        return None
    for recipe in vllm_recipe_catalog()["recipes"]:
        if str(recipe.get("id") or "") == needle:
            return dict(recipe)
    return None


def vllm_recipe_for_repo(model_repo: str) -> dict[str, Any] | None:
    repo = model_repo.strip()
    if not repo:
        return None
    # Prefer the speculative Spark recipe when several share the same target repo.
    matches = [
        dict(recipe)
        for recipe in vllm_recipe_catalog()["recipes"]
        if str(recipe.get("model_repo") or "").casefold() == repo.casefold()
    ]
    if not matches:
        return None
    with_spec = [item for item in matches if isinstance(item.get("speculative"), dict) and item["speculative"].get("draft_model")]
    return with_spec[0] if with_spec else matches[0]


def companion_repos_for_hf(model_repo: str) -> list[str]:
    """HF repos a user should also install for managed recipes tied to this target."""
    repo = model_repo.strip()
    if not repo:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for recipe in vllm_recipe_catalog()["recipes"]:
        primary = str(recipe.get("model_repo") or "")
        install = recipe.get("hf_install") if isinstance(recipe.get("hf_install"), dict) else {}
        if primary.casefold() != repo.casefold() and str(install.get("primary") or "").casefold() != repo.casefold():
            continue
        for companion in list(recipe.get("companion_repos") or []) + list(install.get("companions") or []):
            name = str(companion or "").strip()
            key = name.casefold()
            if not name or key in seen or key == repo.casefold():
                continue
            if REPO_RE.fullmatch(name):
                seen.add(key)
                found.append(name)
    return found


def resolve_vllm_recipe(model: dict[str, Any], *, default_image: str = "") -> dict[str, Any]:
    """Pick a catalog recipe or synthesize one from the profile model fields."""
    explicit = str(model.get("vllm_recipe") or "").strip()
    recipe = vllm_recipe_by_id(explicit) if explicit else None
    if recipe is None:
        recipe = vllm_recipe_for_repo(str(model.get("model_repo") or ""))
    if recipe is None:
        recipe = {
            "id": "custom",
            "name": str(model.get("name") or model.get("model_ref") or "vLLM"),
            "model_repo": str(model.get("model_repo") or model.get("model_ref") or ""),
            "served_model_name": str(model.get("model_alias") or model.get("model_ref") or ""),
            "image": default_image or vllm_recipe_catalog()["default_image"],
            "task": str(model.get("task") or "chat"),
            "estimated_memory_mb": int(model.get("estimated_memory_mb") or 0),
            "gpu_memory_utilization": 0.85,
            "max_model_len": int(model.get("context_size") or 8192),
            "max_num_seqs": max(1, min(32, int(model.get("parallel") or 4))),
            "kv_cache_dtype": "fp8",
            "trust_remote_code": True,
            "enable_prefix_caching": True,
            "enable_auto_tool_choice": False,
            "tool_call_parser": "",
            "reasoning_parser": "",
            "tokenizer_mode": "",
            "shm_size": "16g",
            "extra_args": [],
        }
    else:
        recipe = dict(recipe)
    if model.get("model_repo"):
        recipe["model_repo"] = str(model["model_repo"])
    served = str(model.get("model_alias") or model.get("model_ref") or recipe.get("served_model_name") or "")
    if served:
        recipe["served_model_name"] = served
    if int(model.get("context_size") or 0) > 0:
        recipe["max_model_len"] = int(model["context_size"])
    if int(model.get("estimated_memory_mb") or 0) > 0:
        recipe["estimated_memory_mb"] = int(model["estimated_memory_mb"])
    if not recipe.get("image"):
        recipe["image"] = default_image or vllm_recipe_catalog()["default_image"]
    return recipe


def managed_vllm_container_name(profile_id: str, model_id: str) -> str:
    raw = f"{profile_id}-{model_id}".casefold()
    safe = SAFE_ID_RE.sub("-", raw).strip("-")[:40] or "model"
    return f"{CONTAINER_PREFIX}{safe}"


def docker_cli(run_command: RunCommand) -> list[str]:
    if not shutil.which("docker"):
        raise RuntimeError("Docker no está instalado; vLLM gestionado lo requiere")
    if run_command(["docker", "info"], 8).returncode == 0:
        return ["docker"]
    if shutil.which("sudo") and run_command(["sudo", "-n", "docker", "info"], 8).returncode == 0:
        return ["sudo", "-n", "docker"]
    raise RuntimeError(
        "Docker no está disponible para el usuario de MyDGX; añade el usuario al grupo docker "
        "o vuelve a desplegar con --repair"
    )


def managed_vllm_ready(run_command: RunCommand) -> dict[str, Any]:
    docker = bool(shutil.which("docker"))
    usable = False
    via_sudo = False
    if docker:
        if run_command(["docker", "info"], 8).returncode == 0:
            usable = True
        elif shutil.which("sudo") and run_command(["sudo", "-n", "docker", "info"], 8).returncode == 0:
            usable, via_sudo = True, True
    return {
        "docker_installed": docker,
        "docker_usable": usable,
        "via_sudo": via_sudo,
        "recipes": len(vllm_recipe_catalog()["recipes"]),
        "managed": usable,
    }


def recipe_signature(recipe: dict[str, Any], *, port: int, hf_cache: str) -> str:
    payload = {
        "image": recipe.get("image"),
        "model_repo": recipe.get("model_repo"),
        "served_model_name": recipe.get("served_model_name"),
        "port": port,
        "max_model_len": recipe.get("max_model_len"),
        "gpu_memory_utilization": recipe.get("gpu_memory_utilization"),
        "kv_cache_dtype": recipe.get("kv_cache_dtype"),
        "trust_remote_code": bool(recipe.get("trust_remote_code")),
        "tokenizer_mode": recipe.get("tokenizer_mode") or "",
        "tool_call_parser": recipe.get("tool_call_parser") or "",
        "reasoning_parser": recipe.get("reasoning_parser") or "",
        "enable_prefix_caching": bool(recipe.get("enable_prefix_caching")),
        "enable_auto_tool_choice": bool(recipe.get("enable_auto_tool_choice")),
        "max_num_seqs": recipe.get("max_num_seqs"),
        "extra_args": recipe.get("extra_args") or [],
        "speculative": recipe.get("speculative") or {},
        "hf_cache": hf_cache,
        "shm_size": recipe.get("shm_size") or "16g",
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _speculative_config(recipe: dict[str, Any]) -> dict[str, Any] | None:
    spec = recipe.get("speculative")
    if not isinstance(spec, dict):
        return None
    method = str(spec.get("method") or "").strip().casefold()
    draft = str(spec.get("draft_model") or "").strip()
    if not method or not draft:
        return None
    if method not in {"dflash", "dflash2", "mtp", "eagle", "eagle3", "draft_model", "ngram"}:
        raise RuntimeError("Método especulativo de vLLM no soportado")
    if not REPO_RE.fullmatch(draft):
        raise RuntimeError("Repositorio Hugging Face del drafter vLLM inválido")
    tokens = int(spec.get("num_speculative_tokens") or 8)
    if not (1 <= tokens <= 32):
        raise RuntimeError("num_speculative_tokens de vLLM fuera de rango")
    # DFlash2 block-8: K must match trained width or outputs can corrupt.
    if method in {"dflash", "dflash2"} and tokens != 8 and int(spec.get("block_size") or 8) == 8:
        tokens = 8
    config: dict[str, Any] = {
        "method": "dflash" if method == "dflash2" else method,
        "model": draft,
        "num_speculative_tokens": tokens,
    }
    kv = str(spec.get("kv_cache_dtype") or "").strip()
    if kv:
        if not re.fullmatch(r"^[A-Za-z0-9._-]+$", kv):
            raise RuntimeError("kv_cache_dtype del drafter vLLM inválido")
        config["kv_cache_dtype"] = kv
    return config


def _validate_recipe(recipe: dict[str, Any], port: int) -> None:
    image = str(recipe.get("image") or "")
    repo = str(recipe.get("model_repo") or "")
    served = str(recipe.get("served_model_name") or "")
    if not IMAGE_RE.fullmatch(image):
        raise RuntimeError("Imagen de vLLM inválida")
    if not REPO_RE.fullmatch(repo):
        raise RuntimeError("Repositorio Hugging Face de vLLM inválido")
    if not NAME_RE.fullmatch(served):
        raise RuntimeError("Nombre servido de vLLM inválido")
    if not (1024 <= int(port) <= 65535):
        raise RuntimeError("Puerto de vLLM fuera de rango")
    _speculative_config(recipe)
    for arg in recipe.get("extra_args") or []:
        if not isinstance(arg, str) or not ARG_RE.fullmatch(arg):
            raise RuntimeError("Argumento extra de vLLM inválido")


def build_vllm_serve_args(recipe: dict[str, Any], *, port: int) -> list[str]:
    _validate_recipe(recipe, port)
    args = [
        str(recipe["model_repo"]),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--served-model-name", str(recipe["served_model_name"]),
        "--gpu-memory-utilization", str(float(recipe.get("gpu_memory_utilization") or 0.85)),
        "--max-model-len", str(int(recipe.get("max_model_len") or 8192)),
        "--max-num-seqs", str(int(recipe.get("max_num_seqs") or 4)),
    ]
    if recipe.get("kv_cache_dtype"):
        args.extend(["--kv-cache-dtype", str(recipe["kv_cache_dtype"])])
    if recipe.get("trust_remote_code"):
        args.append("--trust-remote-code")
    if recipe.get("tokenizer_mode"):
        args.extend(["--tokenizer-mode", str(recipe["tokenizer_mode"])])
    if recipe.get("enable_prefix_caching"):
        args.append("--enable-prefix-caching")
    if recipe.get("enable_auto_tool_choice"):
        args.append("--enable-auto-tool-choice")
    if recipe.get("tool_call_parser"):
        args.extend(["--tool-call-parser", str(recipe["tool_call_parser"])])
    if recipe.get("reasoning_parser"):
        args.extend(["--reasoning-parser", str(recipe["reasoning_parser"])])
    speculative = _speculative_config(recipe)
    if speculative:
        encoded = json.dumps(speculative, separators=(",", ":"), sort_keys=True)
        if not ARG_RE.fullmatch(encoded):
            raise RuntimeError("Configuración especulativa de vLLM inválida")
        args.extend(["--speculative-config", encoded])
    for extra in recipe.get("extra_args") or []:
        args.append(str(extra))
    return args


def build_vllm_docker_command(
    recipe: dict[str, Any],
    *,
    container: str,
    port: int,
    profile_id: str,
    runtime_key: str,
    hf_cache: Path,
    signature: str,
    cli: list[str],
) -> list[str]:
    _validate_recipe(recipe, port)
    if not NAME_RE.fullmatch(container):
        raise RuntimeError("Nombre de contenedor vLLM inválido")
    shm = str(recipe.get("shm_size") or "16g")
    if not re.fullmatch(r"^[0-9]+[gGmMkK]?$", shm):
        raise RuntimeError("shm_size de vLLM inválido")
    command = [
        *cli, "run", "-d",
        "--name", container,
        "--gpus", "all",
        "--ipc", "host",
        "--network", "host",
        "--shm-size", shm,
        "--ulimit", "memlock=-1",
        "--ulimit", "stack=67108864",
        "--restart", "no",
        "--label", f"{LABEL_COMPONENT}=vllm",
        "--label", f"{LABEL_RECIPE}={recipe.get('id') or 'custom'}",
        "--label", f"{LABEL_MODEL}={recipe['served_model_name']}",
        "--label", f"{LABEL_PROFILE}={profile_id}",
        "--label", f"{LABEL_RUNTIME_KEY}={runtime_key}",
        "--label", f"{LABEL_SIGNATURE}={signature}",
        "-e", "HF_HUB_DISABLE_TELEMETRY=1",
        "-e", "VLLM_LOGGING_LEVEL=INFO",
    ]
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or ""
    if token and re.fullmatch(r"^[A-Za-z0-9._-]+$", token):
        command.extend(["-e", f"HF_TOKEN={token}"])
    if hf_cache.is_dir():
        command.extend(["-v", f"{hf_cache}:/root/.cache/huggingface"])
    command.append(str(recipe["image"]))
    command.extend(build_vllm_serve_args(recipe, port=port))
    return command


def container_inspect(cli: list[str], container: str, run_command: RunCommand) -> dict[str, Any] | None:
    result = run_command(
        [*cli, "inspect", "--format", "{{json .}}", container],
        15,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def container_running(info: dict[str, Any] | None) -> bool:
    if not info:
        return False
    state = info.get("State") or {}
    return bool(state.get("Running"))


def container_labels(info: dict[str, Any] | None) -> dict[str, str]:
    if not info:
        return {}
    config = info.get("Config") or {}
    labels = config.get("Labels") or {}
    return {str(key): str(value) for key, value in labels.items()} if isinstance(labels, dict) else {}


def container_pid(info: dict[str, Any] | None) -> int | None:
    if not info:
        return None
    try:
        pid = int((info.get("State") or {}).get("Pid") or 0)
    except (TypeError, ValueError):
        return None
    return pid or None


def list_managed_vllm_containers(cli: list[str], run_command: RunCommand) -> list[dict[str, Any]]:
    result = run_command(
        [
            *cli, "ps", "-a",
            "--filter", f"label={LABEL_COMPONENT}=vllm",
            "--format", "{{.ID}}\t{{.Names}}\t{{.Status}}\t{{.Labels}}",
        ],
        20,
    )
    if result.returncode != 0:
        return []
    items: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        labels_raw = parts[3] if len(parts) > 3 else ""
        labels = {}
        for chunk in labels_raw.split(","):
            if "=" in chunk:
                key, _, value = chunk.partition("=")
                labels[key.strip()] = value.strip()
        items.append({
            "id": parts[0],
            "name": parts[1],
            "status": parts[2],
            "running": parts[2].lower().startswith("up"),
            "labels": labels,
            "recipe_id": labels.get(LABEL_RECIPE, ""),
            "model": labels.get(LABEL_MODEL, ""),
            "profile_id": labels.get(LABEL_PROFILE, ""),
            "runtime_key": labels.get(LABEL_RUNTIME_KEY, ""),
            "signature": labels.get(LABEL_SIGNATURE, ""),
        })
    return items


def ensure_vllm_image(cli: list[str], image: str, run_command: RunCommand) -> None:
    if not IMAGE_RE.fullmatch(image):
        raise RuntimeError("Imagen de vLLM inválida")
    found = run_command([*cli, "image", "inspect", image], 20)
    if found.returncode == 0:
        return
    pull = run_command([*cli, "pull", image], 3600)
    if pull.returncode != 0:
        detail = (pull.stderr or pull.stdout or "").strip()[:400]
        raise RuntimeError(detail or f"No se pudo descargar la imagen {image}")


def stop_vllm_container(cli: list[str], container: str, run_command: RunCommand, *, timeout: int = 30) -> None:
    if not NAME_RE.fullmatch(container):
        return
    run_command([*cli, "stop", "-t", str(max(1, timeout)), container], timeout + 30)
    run_command([*cli, "rm", "-f", container], 30)


def endpoint_for_port(port: int) -> str:
    return f"http://127.0.0.1:{int(port)}"


def port_from_endpoint(endpoint_url: str, fallback: int = 8000) -> int:
    try:
        port = urlparse(endpoint_url).port
        if port:
            return int(port)
    except (TypeError, ValueError):
        pass
    return int(fallback)


def wait_poll_deadline(timeout_seconds: float) -> float:
    return time.monotonic() + max(30.0, timeout_seconds)
