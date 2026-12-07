#!/usr/bin/env python3
"""Tag specialty models and queue a text benchmark suite for them."""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path.home() / "MyDGX-Dashboard"
BASE = "http://127.0.0.1:8088"

MODELS = [
    ("bartowski/DeepSeek-R1-Distill-Qwen-32B-abliterated-GGUF", ["reasoning"]),
    ("mradermacher/QwQ-R1-abliterated-TIES-Qwen2.5-32B-GGUF", ["reasoning"]),
    ("IndexTeam/Index-Translate-9B-GGUF", ["translation"]),
    ("Doctor-Shotgun/MS3.2-24B-Magnum-Diamond-GGUF", ["writing"]),
    ("ggml-org/medgemma-2-26B-A4B-it-GGUF", ["medical"]),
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
            return exc.code, {"detail": raw[:500]}


def active_blocking(api_key: str) -> list[dict]:
    _code, payload = api(api_key, "GET", "/api/jobs")
    jobs = []
    if isinstance(payload, dict):
        jobs = payload.get("jobs") or payload.get("items") or []
    elif isinstance(payload, list):
        jobs = payload
    return [
        job for job in jobs
        if isinstance(job, dict)
        and str(job.get("status") or "").lower() in {"running", "queued", "pending", "cancelling"}
        and str(job.get("type") or job.get("kind") or "") in {
            "benchmark.run", "benchmark.suite",
        }
    ]


def main() -> int:
    env = load_env(ROOT / ".env")
    api_key = env.get("MYDGX_API_KEY") or ""
    if not api_key:
        print("missing MYDGX_API_KEY", file=sys.stderr)
        return 1

    wanted = {repo.lower(): specialties for repo, specialties in MODELS}
    for repo, specialties in MODELS:
        key = f"huggingface:{repo.lower()}"
        status, payload = api(api_key, "PUT", "/api/models/specialties", {"key": key, "specialties": specialties})
        print("specialty", repo.split("/")[-1], status, specialties if status == 200 else payload, flush=True)

    code, payload = api(api_key, "GET", "/api/benchmarks")
    print("benchmarks", code, "active", (payload or {}).get("active") if isinstance(payload, dict) else None, flush=True)
    candidates = []
    if isinstance(payload, dict):
        candidates = payload.get("suite_candidates") or []
    print("suite_candidates", len(candidates), flush=True)

    selected: list[str] = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        source_id = str(
            item.get("name") or item.get("source_id") or item.get("model_repo") or ""
        ).lower()
        candidate_key = str(item.get("candidate_key") or "")
        if source_id not in wanted or not candidate_key.startswith("gguf:"):
            continue
        protocol = str(item.get("protocol_id") or "")
        # Text protocol only: optional chips use candidate_key suffixes.
        if protocol != "mydgx-text-generation-v1" and not protocol.startswith("mydgx-vision"):
            continue
        if ":" in candidate_key.removeprefix("gguf:"):
            continue
        if item.get("runnable") is False:
            print("blocked", source_id, item.get("blocked_reason"), flush=True)
            continue
        selected.append(candidate_key)
        print("pick", source_id, candidate_key, protocol, flush=True)

    # Deduplicate while preserving order.
    selected = list(dict.fromkeys(selected))
    if not selected:
        # Dump a sample of candidate fields for debugging.
        for item in candidates[:5]:
            if isinstance(item, dict):
                print("sample", {k: item.get(k) for k in ("candidate_key", "source_id", "model_repo", "filename", "protocol_id", "runnable")}, flush=True)
        print("no matching suite candidates", file=sys.stderr)
        return 1

    for attempt in range(360):
        blocking = active_blocking(api_key)
        if not blocking:
            print("gate free", flush=True)
            break
        if attempt % 6 == 0:
            sample = blocking[0]
            print(
                "waiting",
                sample.get("type") or sample.get("kind"),
                sample.get("progress"),
                (sample.get("message") or "")[:120],
                flush=True,
            )
        time.sleep(10)
    else:
        print("still blocked", file=sys.stderr)
        return 2

    status, payload = api(
        api_key,
        "POST",
        "/api/benchmarks/suite",
        {"repetitions": 1, "candidate_keys": selected, "optional_protocols": []},
    )
    print("suite", status, payload, flush=True)
    return 0 if status in {200, 202} else 1


if __name__ == "__main__":
    raise SystemExit(main())
