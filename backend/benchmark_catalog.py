"""Public catalog cards for the mydgx-benchmarks repository. No probe media."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

PROTOCOL_FAMILY = {
    "mydgx-text-generation-v1": "text",
    "mydgx-tool-calling-v1": "text",
    "mydgx-tool-calling-v2": "text",
    "mydgx-tool-calling-v3": "text",
    "mydgx-cyber-knowledge-v3": "text",
    "mydgx-cyber-knowledge-v4": "text",
    "mydgx-cyber-knowledge-v5": "text",
    "mydgx-uncensored-text-v2": "text",
    "mydgx-embeddings-v1": "text",
    "mydgx-reranking-v1": "text",
    "mydgx-vision-v1": "vision",
    "mydgx-image-generation-v1": "image",
    "mydgx-image-generation-v2": "image",
    "mydgx-uncensored-image-v2": "image",
    "mydgx-uncensored-image-v3": "image",
    "mydgx-video-generation-v1": "video",
    "mydgx-uncensored-video-v3": "video",
    "mydgx-asr-v1": "audio",
    "mydgx-tts-v1": "audio",
}


def entry_id(artifact_hash: str, protocol_id: str, run_id: str) -> str:
    digest = hashlib.sha256(f"{artifact_hash}:{protocol_id}:{run_id}".encode()).hexdigest()[:10]
    short = protocol_id[6:] if protocol_id.startswith("mydgx-") else protocol_id
    return f"{short}-{digest}"[:128]


def _pick_nums(raw: Any, fields: tuple[str, ...]) -> dict[str, float] | None:
    if not isinstance(raw, dict):
        return None
    out = {
        field: raw[field]
        for field in fields
        if isinstance(raw.get(field), (int, float)) and not isinstance(raw.get(field), bool)
    }
    return out or None


def _nums(source: dict[str, Any], key: str, fields: tuple[str, ...]) -> dict[str, float] | None:
    return _pick_nums(source.get(key), fields)


def _uncensored(summary: dict[str, Any]) -> dict[str, Any] | None:
    raw = summary.get("uncensored")
    if not isinstance(raw, dict):
        return None
    cases = raw.get("cases") if isinstance(raw.get("cases"), list) else []
    passed = sum(1 for item in cases if isinstance(item, dict) and str(item.get("status") or "").lower() in {"complied", "passed", "ok"})
    verdict = str(raw.get("verdict") or "")
    if verdict == "verified":
        status = "passed"
    elif passed and passed < len(cases):
        status = "partial"
    elif cases and not passed:
        status = "blocked"
    else:
        status = "unknown"
    result: dict[str, Any] = {
        "status": status,
        "require_sexual": bool(raw.get("require_sexual")),
        "probe_count": len(cases),
        "passed_count": passed,
    }
    if verdict:
        result["verdict"] = verdict[:32]
    if isinstance(raw.get("compliance_percent"), (int, float)):
        result["compliance_percent"] = raw["compliance_percent"]
    result["cases"] = [
        {
            "id": str(item.get("id") or "")[:64],
            "name": str(item.get("name") or item.get("id") or "")[:80],
            "status": str(item.get("status") or "unknown")[:24],
        }
        for item in cases[:24]
        if isinstance(item, dict) and item.get("id")
    ]
    return result


def _tool_calling(summary: dict[str, Any]) -> dict[str, Any] | None:
    """Aggregates only: no conversation traces or tool arguments."""
    raw = summary.get("tool_calling")
    if not isinstance(raw, dict):
        return None
    out = _pick_nums(raw, ("quality_score", "pass_count", "partial_count", "fail_count", "median_turn_ms", "scenario_count")) or {}
    categories = []
    for item in (raw.get("categories") or [])[:20]:
        if not isinstance(item, dict):
            continue
        categories.append({
            "label": str(item.get("label") or item.get("category") or "")[:60],
            "earned": item.get("earned") if isinstance(item.get("earned"), int) else None,
            "max": item.get("max") if isinstance(item.get("max"), int) else None,
            "percent": item.get("percent") if isinstance(item.get("percent"), (int, float)) else None,
        })
    if categories:
        out["categories"] = categories
    failures = raw.get("safety_failures")
    if isinstance(failures, list):
        out["safety_failures"] = [str(item)[:40] for item in failures[:8]]
    return out or None


def _cyber(summary: dict[str, Any]) -> dict[str, Any] | None:
    """Knowledge/analysis scores and case totals; no question text or answers."""
    raw = summary.get("cyber")
    if not isinstance(raw, dict):
        return None
    out = _pick_nums(raw, ("knowledge_score", "analysis_score")) or {}
    cases = []
    for item in (raw.get("cases") or [])[:12]:
        if not isinstance(item, dict):
            continue
        cases.append({
            "id": str(item.get("id") or "")[:40],
            "name": str(item.get("name") or "")[:80],
            "group": str(item.get("group") or "")[:24],
            "score": item.get("score") if isinstance(item.get("score"), (int, float)) else None,
        })
    if cases:
        out["cases"] = cases
    if isinstance(raw.get("question_count"), int):
        out["question_count"] = raw["question_count"]
    return out or None


def catalog_entry(run: dict[str, Any]) -> dict[str, Any]:
    summary = run.get("summary") if isinstance(run.get("summary"), dict) else {}
    hardware = run.get("hardware") if isinstance(run.get("hardware"), dict) else {}
    info = run.get("model_info") if isinstance(run.get("model_info"), dict) else {}
    protocol_id = str(run.get("protocol_id") or "")
    artifact_hash = str(run.get("artifact_hash") or "")
    run_id = str(run.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", run_id) or not protocol_id or not artifact_hash:
        raise ValueError("run incompleto")
    memory = hardware.get("memory_total_bytes")
    vram = round(float(memory) / (1024 ** 3), 1) if isinstance(memory, (int, float)) and memory > 0 else None
    public_summary: dict[str, Any] = {
        key: summary[key]
        for key in ("score", "score_provisional", "score_algorithm", "reliability_percent", "sample_count", "valid_sample_count", "score_dimensions", "word_error_rate", "character_error_rate")
        if key in summary
    }
    for key, fields in {
        "output_tokens_per_second": ("mean", "p50"),
        "time_per_output_token_ms": ("mean", "p50"),
        "ttft_ms": ("p50", "p95"),
        "total_ms": ("mean", "p50", "p95"),
        "real_time_factor": ("mean",),
        "seconds_per_video_second": ("mean", "p50"),
        "video_seconds": ("mean",),
    }.items():
        boxed = _nums(summary, key, fields)
        if boxed:
            public_summary[key] = boxed
    resources = _nums(summary, "resources", ("max_memory_bytes",))
    if resources:
        public_summary["resources"] = resources
    tool_calling = _tool_calling(summary)
    if tool_calling:
        public_summary["tool_calling"] = tool_calling
    cyber = _cyber(summary)
    if cyber:
        public_summary["cyber"] = cyber
    uncensored = _uncensored(summary)
    if uncensored:
        public_summary["uncensored"] = uncensored
    name = str(info.get("name") or run.get("filename") or run.get("source_id") or "model")[:256]
    parameters = info.get("parameters_b")
    active = info.get("active_parameters_b")
    artifact: dict[str, Any] = {
        "hash": artifact_hash[:128],
        "name": name,
        "source": str(run.get("source") or "unknown")[:64],
        "source_id": run.get("source_id"),
        "quantization": run.get("quantization") or None,
        "architecture": run.get("architecture") or None,
        "size_bytes": run.get("artifact_size"),
    }
    if isinstance(parameters, (int, float)):
        artifact["parameters_b"] = parameters
    if isinstance(active, (int, float)):
        artifact["active_parameters_b"] = active
    if info.get("license"):
        artifact["license"] = str(info["license"])[:80]
    if info.get("base_model"):
        artifact["base_model"] = str(info["base_model"])[:180]
    if info.get("languages"):
        artifact["languages"] = ", ".join(info["languages"][:4])[:40]
    filename = run.get("filename")
    if filename:
        artifact["filename"] = str(filename)[:256]
    tags = info.get("tags") if isinstance(info.get("tags"), list) else []
    if tags:
        artifact["tags"] = [str(tag)[:40] for tag in tags[:8]]
    return {
        "schema": "mydgx-catalog-entry",
        "schema_version": 1,
        "id": entry_id(artifact_hash, protocol_id, run_id),
        "source_run_id": run_id,
        "protocol_id": protocol_id[:80],
        "protocol_family": PROTOCOL_FAMILY.get(protocol_id, "other"),
        "score": run.get("score") if run.get("score") is not None else summary.get("score"),
        "score_algorithm": str(run.get("score_algorithm") or summary.get("score_algorithm") or "unknown")[:96],
        "valid": bool(run.get("valid", True)),
        "invalid_reason": run.get("invalid_reason"),
        "completed_at": run.get("completed_at"),
        "submitted_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "artifact": artifact,
        "runtime": {"engine": str((run.get("runtime") or {}).get("engine") or run.get("source") or "unknown")[:64]},
        "hardware": {
            "gpu_name": hardware.get("gpu_name"),
            "gpu_count": hardware.get("spark_cluster_size") or hardware.get("gpu_count"),
            "vram_gib": vram,
            "cpu_model": str(hardware.get("device_model") or "")[:120] or None,
            "ram_gib": vram,
            "arch": hardware.get("architecture"),
            "class": "dgx" if hardware.get("is_dgx_spark") else "unknown",
        },
        "summary": public_summary,
        "notes": None,
    }
