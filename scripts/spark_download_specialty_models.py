#!/usr/bin/env python3
"""Download specialty GGUFs on Spark via the local MyDGX API. Never prints secrets."""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path.home() / "MyDGX-Dashboard"
ENV_PATH = ROOT / ".env"
BASE = "http://127.0.0.1:8088"

# Preferred files: reasoning Q5_K_M, translation Q8_0, writing Q5_K_M.
TARGETS: list[dict[str, object]] = [
    {
        "repo": "bartowski/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF",
        "files": ["DeepSeek-R1-Distill-Qwen-32B-abliterated-Q5_K_M.gguf"],
        "specialties": ["reasoning"],
    },
    {
        "repo": "mradermacher/QwQ-R1-abliterated-TIES-Qwen2.5-32B-GGUF",
        "files": ["QwQ-R1-abliterated-TIES-Qwen2.5-32B.Q5_K_M.gguf"],
        "specialties": ["reasoning"],
    },
    {
        "repo": "IndexTeam/Index-Translate-9B-GGUF",
        "files": ["Index-Translate-9B.Q8_0.gguf"],
        "specialties": ["translation"],
    },
    {
        "repo": "Doctor-Shotgun/MS3.2-24B-Magnum-Diamond-GGUF",
        "files": ["MS3.2-24B-Magnum-Diamond-Q5_K_M.gguf"],
        "specialties": ["writing"],
    },
    {
        "repo": "ggml-org/medgemma-2-26B-A4B-it-GGUF",
        "files": [
            "medgemma-2-26B-A4B-it-Q4_K_M.gguf",
            "mmproj-medgemma-2-26B-A4B-it-Q8_0.gguf",
        ],
        "specialties": ["medical"],
    },
]


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def api(api_key: str, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        BASE + path,
        data=payload,
        method=method,
        headers={
            "X-MyDGX-Key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            detail: object = json.loads(raw)
        except json.JSONDecodeError:
            detail = {"detail": raw[:400]}
        return exc.code, detail


def main() -> int:
    env = load_env(ENV_PATH)
    api_key = env.get("MYDGX_API_KEY") or ""
    if not api_key:
        print("MYDGX_API_KEY missing", file=sys.stderr)
        return 1

    code, health = api(api_key, "GET", "/api/health")
    print("health", code, health if isinstance(health, dict) else type(health).__name__)

    for target in TARGETS:
        repo = str(target["repo"])
        files = list(target["files"])  # type: ignore[arg-type]
        specialties = list(target["specialties"])  # type: ignore[arg-type]
        print(f"\n=== {repo} ===")
        status, payload = api(
            api_key,
            "POST",
            "/api/models/huggingface/files/download",
            {"repo_id": repo, "revision": "main", "files": files},
        )
        if status in {200, 202}:
            job = payload if isinstance(payload, dict) else {}
            print("download", status, "job", job.get("job_id"), "dedup", job.get("deduplicated"))
        elif status == 409:
            detail = payload.get("detail") if isinstance(payload, dict) else payload
            print("already present / conflict:", detail)
        else:
            print("download failed", status, payload)

        key = f"huggingface:{repo.lower()}"
        status, payload = api(
            api_key,
            "PUT",
            "/api/models/specialties",
            {"key": key, "specialties": specialties},
        )
        print("specialty", status, specialties if status == 200 else payload)

    status, payload = api(api_key, "GET", "/api/models/specialties")
    assignments = payload.get("assignments") if isinstance(payload, dict) else {}
    print("\nassignments", len(assignments or {}))
    for key, value in sorted((assignments or {}).items()):
        print(" ", key, "->", value)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
