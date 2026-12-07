#!/usr/bin/env python3
"""Check Spark jobs and download specialty GGUFs with huggingface_hub into HF_HOME."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path.home() / "MyDGX-Dashboard"
BASE = "http://127.0.0.1:8088"

TARGETS = [
    ("bartowski/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF", "DeepSeek-R1-Distill-Qwen-32B-abliterated-Q5_K_M.gguf"),
    ("mradermacher/QwQ-R1-abliterated-TIES-Qwen2.5-32B-GGUF", "QwQ-R1-abliterated-TIES-Qwen2.5-32B.Q5_K_M.gguf"),
    ("IndexTeam/Index-Translate-9B-GGUF", "Index-Translate-9B.Q8_0.gguf"),
    ("Doctor-Shotgun/MS3.2-24B-Magnum-Diamond-GGUF", "MS3.2-24B-Magnum-Diamond-Q5_K_M.gguf"),
    ("ggml-org/medgemma-2-26B-A4B-it-GGUF", "medgemma-2-26B-A4B-it-Q4_K_M.gguf"),
]


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def api(api_key: str, method: str, path: str) -> tuple[int, object]:
    request = urllib.request.Request(
        BASE + path,
        method=method,
        headers={"X-MyDGX-Key": api_key, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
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

    code, jobs_payload = api(api_key, "GET", "/api/jobs")
    print("jobs", code)
    jobs = []
    if isinstance(jobs_payload, dict):
        jobs = jobs_payload.get("jobs") or jobs_payload.get("items") or []
    elif isinstance(jobs_payload, list):
        jobs = jobs_payload
    active = [
        job for job in jobs
        if isinstance(job, dict) and str(job.get("status") or "").lower() in {"running", "queued", "pending"}
    ]
    for job in active[:12]:
        print(
            "ACTIVE",
            job.get("type") or job.get("kind"),
            job.get("status"),
            job.get("progress"),
            (job.get("message") or "")[:120],
            job.get("target"),
        )

    code, bench = api(api_key, "GET", "/api/benchmarks/status")
    print("benchmarks/status", code, json.dumps(bench, default=str)[:500] if isinstance(bench, dict) else bench)

    hf_home = str(Path(env.get("HF_HOME") or "~/.cache/huggingface").expanduser())
    token = env.get("HF_TOKEN") or None
    os.environ["HF_HOME"] = hf_home
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(Path(hf_home) / "hub")
    print("HF_HOME", hf_home)

    from huggingface_hub import hf_hub_download

    for repo, filename in TARGETS:
        print(f"\nDownloading {repo} :: {filename}", flush=True)
        try:
            path = hf_hub_download(
                repo_id=repo,
                filename=filename,
                revision="main",
                token=token,
            )
            print("OK", path, flush=True)
        except Exception as exc:  # noqa: BLE001 — report and continue other models
            print("FAIL", type(exc).__name__, str(exc)[:300], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
