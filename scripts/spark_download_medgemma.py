#!/usr/bin/env python3
"""Tag MedGemma 2 as medical and download Q4_K_M + mmproj into the Spark HF cache."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path.home() / "MyDGX-Dashboard"
BASE = "http://127.0.0.1:8088"
REPO = "ggml-org/medgemma-2-26B-A4B-it-GGUF"
FILES = [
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
        with urllib.request.urlopen(request, timeout=120) as response:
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

    key = f"huggingface:{REPO.lower()}"
    status, payload = api(api_key, "PUT", "/api/models/specialties", {"key": key, "specialties": ["medical"]})
    print("specialty", status, "medical" if status == 200 else payload, flush=True)

    hf_home = str(Path(env.get("HF_HOME") or "~/.cache/huggingface").expanduser())
    os.environ["HF_HOME"] = hf_home
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(Path(hf_home) / "hub")
    print("HF_HOME", hf_home, flush=True)

    from huggingface_hub import hf_hub_download

    for filename in FILES:
        print(f"Downloading {REPO} :: {filename}", flush=True)
        path = hf_hub_download(
            repo_id=REPO,
            filename=filename,
            revision="main",
            token=env.get("HF_TOKEN") or None,
        )
        print("OK", path, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
