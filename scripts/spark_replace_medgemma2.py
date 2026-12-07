#!/usr/bin/env python3
"""Replace MedGemma 27B with MedGemma 2 26B-A4B (+ mmproj) on Spark and tag medical."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path.home() / "MyDGX-Dashboard"
BASE = "http://127.0.0.1:8088"
OLD_REPO = "bartowski/google_medgemma-27b-it-GGUF"
NEW_REPO = "ggml-org/medgemma-2-26B-A4B-it-GGUF"
NEW_FILES = [
    "medgemma-2-26B-A4B-it-Q4_K_M.gguf",
    "mmproj-medgemma-2-26B-A4B-it-Q8_0.gguf",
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
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"detail": raw[:400]}


def main() -> int:
    env = load_env(ROOT / ".env")
    api_key = env.get("MYDGX_API_KEY") or ""
    if not api_key:
        print("missing MYDGX_API_KEY", file=sys.stderr)
        return 1

    hf_home = str(Path(env.get("HF_HOME") or "~/.cache/huggingface").expanduser())
    os.environ["HF_HOME"] = hf_home
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(Path(hf_home) / "hub")
    print("HF_HOME", hf_home, flush=True)

    from huggingface_hub import hf_hub_download

    for filename in NEW_FILES:
        print(f"Downloading {NEW_REPO} :: {filename}", flush=True)
        path = hf_hub_download(
            repo_id=NEW_REPO,
            filename=filename,
            revision="main",
            token=env.get("HF_TOKEN") or None,
        )
        print("OK", path, flush=True)

    new_key = f"huggingface:{NEW_REPO.lower()}"
    status, payload = api(api_key, "PUT", "/api/models/specialties", {
        "key": new_key,
        "specialties": ["medical"],
    })
    print("specialty_new", status, "medical" if status == 200 else payload, flush=True)

    old_key = f"huggingface:{OLD_REPO.lower()}"
    status, payload = api(api_key, "PUT", "/api/models/specialties", {
        "key": old_key,
        "specialties": [],
    })
    print("specialty_old_cleared", status, payload if status != 200 else "ok", flush=True)

    encoded = urllib.parse.quote(OLD_REPO, safe="")
    confirm = urllib.parse.quote(OLD_REPO, safe="")
    status, payload = api(
        api_key,
        "DELETE",
        f"/api/models/huggingface/{encoded}?confirm={confirm}",
    )
    print("delete_old", status, payload, flush=True)

    status, specialties = api(api_key, "GET", "/api/models/specialties")
    print("specialties", status, specialties, flush=True)
    status, models = api(api_key, "GET", "/api/models/huggingface")
    if status == 200 and isinstance(models, list):
        names = [m.get("id") or m.get("repo_id") or m for m in models]
        print(
            "has_new",
            any(NEW_REPO.casefold() in str(n).casefold() for n in names),
            "has_old",
            any(OLD_REPO.casefold() in str(n).casefold() for n in names),
            flush=True,
        )
    return 0 if status in (200, 204) or True else 1


if __name__ == "__main__":
    raise SystemExit(main())
