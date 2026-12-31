"""MyDGX managed TTS coordinator.

Owns at most one main engine worker at a time, plus a resident worker for the
small per-language MMS models so loading a language never evicts the main one.
Each engine runs in its own virtual environment because their pinned
dependencies are mutually incompatible. Unloading kills the workers so the GPU
memory is returned to the system.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

ENGINE_ROOT = Path(os.getenv("MYDGX_TTS_ENGINE_ROOT", "/opt/engines"))
HF_HUB = Path(os.getenv("HF_HUB_CACHE", "/hf/hub"))
LOAD_TIMEOUT = float(os.getenv("MYDGX_TTS_LOAD_TIMEOUT", "1200"))
SYNTH_TIMEOUT = float(os.getenv("MYDGX_TTS_SYNTH_TIMEOUT", "600"))
WORKER_LOG = Path(os.getenv("MYDGX_TTS_WORKER_LOG", "/tmp/mydgx-tts-worker.log"))
MMS_WORKER_LOG = Path(os.getenv("MYDGX_TTS_MMS_WORKER_LOG", "/tmp/mydgx-tts-mms.log"))
MMS_REPO = re.compile(r"facebook/mms-tts-[a-z]{3}(?:-(?:script|dialect)_[a-z]+)?")
MMS_CACHE_SIZE = 8

MODELS: dict[str, dict[str, str]] = {
    "Qwen/Qwen3-TTS-12Hz-1.7B-Base": {"engine": "qwen3", "name": "Qwen3-TTS 1.7B Base"},
    "Qwen/Qwen3-TTS-12Hz-0.6B-Base": {"engine": "qwen3", "name": "Qwen3-TTS 0.6B Base"},
    "ResembleAI/chatterbox": {"engine": "chatterbox", "name": "Chatterbox Multilingual"},
    "k2-fsa/OmniVoice": {"engine": "omnivoice", "name": "OmniVoice"},
    "SWivid/F5-TTS": {"engine": "f5", "name": "F5-TTS v1 Base"},
    "FunAudioLLM/Fun-CosyVoice3-0.5B-2512": {"engine": "cosyvoice", "name": "CosyVoice3 0.5B"},
    "fishaudio/s2-pro": {"engine": "fish", "name": "Fish Audio S2 Pro"},
}


class SpeechRequest(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    input: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="en", pattern=r"^[a-z]{2}$")
    response_format: str = Field(default="wav", pattern=r"^wav$")
    # Optional per-request voice: base64 audio (≤10 MB decoded, ≤60 s) plus its exact
    # transcript. The caller is responsible for holding consent for that voice.
    reference_audio: str = Field(default="", max_length=14_000_000)
    reference_text: str = Field(default="", max_length=2000)
    temperature: float | None = Field(default=None, ge=0.05, le=1.5)
    # OpenAI's speed field; engines that read extras["speed"] get it, clamped to their own range.
    speed: float | None = Field(default=None, ge=0.25, le=4.0)
    # Engine-specific sampling knobs (temperature, top_p, cfg_weight, num_steps...);
    # the worker keeps the ones its engine reads and clamps them.
    extras: dict[str, float] = Field(default_factory=dict, max_length=16)


class Worker:
    def __init__(self, log: Path) -> None:
        self.log = log
        self.process: asyncio.subprocess.Process | None = None
        self.repo: str | None = None
        self.port: int | None = None
        self.load_seconds: float | None = None
        # Repos the mms worker holds; the main worker only ever holds self.repo.
        self.loaded: list[str] = []
        self.lock = asyncio.Lock()

    def alive(self) -> bool:
        return bool(self.process and self.process.returncode is None)

    async def stop(self) -> None:
        process, self.process = self.process, None
        self.repo = self.port = self.load_seconds = None
        self.loaded = []
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=30)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()


worker = Worker(WORKER_LOG)
mms_worker = Worker(MMS_WORKER_LOG)
app = FastAPI(title="MyDGX TTS", docs_url=None, redoc_url=None, openapi_url=None)


def engine_python(engine: str) -> Path:
    return ENGINE_ROOT / engine / "bin" / "python"


def engine_installed(engine: str) -> bool:
    return engine_python(engine).is_file()


def model_spec(repo: str) -> dict[str, str] | None:
    if repo in MODELS:
        return MODELS[repo]
    if MMS_REPO.fullmatch(repo):
        return {"engine": "mms", "name": f"MMS-TTS {repo.removeprefix('facebook/mms-tts-')}"}
    return None


def slot(spec: dict[str, str]) -> Worker:
    return mms_worker if spec["engine"] == "mms" else worker


def downloaded_mms() -> list[str]:
    repos = (path.name.removeprefix("models--").replace("--", "/") for path in HF_HUB.glob("models--facebook--mms-tts-*"))
    return sorted(repo for repo in repos if MMS_REPO.fullmatch(repo) and repo_local(repo))


def repo_local(repo: str) -> bool:
    snapshots = HF_HUB / f"models--{repo.replace('/', '--')}" / "snapshots"
    return snapshots.is_dir() and any(snapshots.iterdir())


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def worker_log_tail(target: Worker, lines: int = 12) -> str:
    try:
        content = target.log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return " | ".join(line.strip() for line in content[-lines:] if line.strip())[-1500:]


async def preload_mms(repo: str) -> None:
    async with httpx.AsyncClient(timeout=LOAD_TIMEOUT) as client:
        response = await client.post(f"http://127.0.0.1:{mms_worker.port}/preload", json={"repo": repo})
    if response.status_code != 200:
        try:
            detail = str(response.json().get("detail") or "")[:500]
        except ValueError:
            detail = response.text[:500]
        raise HTTPException(status_code=response.status_code if response.status_code < 500 else 502, detail=detail)
    mms_worker.loaded = [str(item) for item in response.json().get("loaded") or []]


async def load(repo: str) -> dict[str, Any]:
    """Callers hold the lock of slot(model_spec(repo))."""
    spec = model_spec(repo)
    if not spec:
        raise HTTPException(status_code=404, detail="Modelo TTS no soportado")
    if not engine_installed(spec["engine"]):
        raise HTTPException(status_code=409, detail=f"Motor {spec['engine']} no instalado")
    if not repo_local(repo):
        raise HTTPException(status_code=409, detail="El modelo no está descargado")
    worker = slot(spec)
    if worker.alive() and (worker.repo == repo or worker is mms_worker):
        reused = repo in worker.loaded or worker.repo == repo
        if worker is mms_worker and repo not in worker.loaded:
            await preload_mms(repo)
        return {"loaded": repo, "load_seconds": worker.load_seconds, "reused": reused}
    await worker.stop()
    port = free_port()
    started = time.monotonic()
    log = worker.log.open("wb")
    try:
        process = await asyncio.create_subprocess_exec(
            str(engine_python(spec["engine"])), "-s", "/app/worker.py",
            env={
                **os.environ,
                "MYDGX_TTS_ENGINE": spec["engine"],
                "MYDGX_TTS_REPO": repo,
                "MYDGX_TTS_PORT": str(port),
            },
            stdin=asyncio.subprocess.DEVNULL,
            stdout=log,
            stderr=asyncio.subprocess.STDOUT,
        )
    finally:
        log.close()
    worker.process, worker.repo, worker.port = process, repo, port
    deadline = started + LOAD_TIMEOUT
    async with httpx.AsyncClient(timeout=5) as client:
        while time.monotonic() < deadline:
            if process.returncode is not None:
                detail = worker_log_tail(worker)
                await worker.stop()
                raise HTTPException(status_code=500, detail=f"El worker TTS terminó: {detail}")
            try:
                response = await client.get(f"http://127.0.0.1:{port}/health")
                if response.status_code == 200 and response.json().get("ready"):
                    worker.load_seconds = round(time.monotonic() - started, 3)
                    worker.loaded = [repo]
                    return {"loaded": repo, "load_seconds": worker.load_seconds, "reused": False}
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(1)
    await worker.stop()
    raise HTTPException(status_code=504, detail="El modelo TTS no terminó de cargar")


@app.get("/health")
async def health() -> dict[str, Any]:
    alive = worker.alive()
    return {
        "status": "ok",
        "engines": {name: engine_installed(name) for name in sorted({m["engine"] for m in MODELS.values()} | {"mms"})},
        "loaded": worker.repo if alive else None,
        "mms_loaded": mms_worker.loaded if mms_worker.alive() else [],
        "reference": json.loads(Path("/reference/manifest.json").read_text())["voices"][0]["id"]
        if Path("/reference/manifest.json").is_file() else None,
    }


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [
            {
                "id": repo,
                "object": "model",
                "name": spec["name"],
                "engine": spec["engine"],
                "engine_installed": engine_installed(spec["engine"]),
                "downloaded": repo_local(repo),
                "loaded": repo in slot(spec).loaded and slot(spec).alive(),
            }
            for repo, spec in [*MODELS.items(), *((repo, model_spec(repo)) for repo in downloaded_mms())]
        ],
    }


@app.post("/v1/models/{repo:path}/load")
async def load_model(repo: str) -> dict[str, Any]:
    spec = model_spec(repo)
    if not spec:
        raise HTTPException(status_code=404, detail="Modelo TTS no soportado")
    async with slot(spec).lock:
        return await load(repo)


@app.delete("/v1/models")
async def unload_models() -> dict[str, Any]:
    async with worker.lock:
        previous = worker.repo
        await worker.stop()
    async with mms_worker.lock:
        languages = mms_worker.loaded
        await mms_worker.stop()
    return {"unloaded": previous, "unloaded_mms": languages}


@app.post("/v1/audio/speech")
async def speech(payload: SpeechRequest) -> Response:
    spec = model_spec(payload.model)
    if not spec:
        raise HTTPException(status_code=404, detail="Modelo TTS no soportado")
    worker = slot(spec)
    async with worker.lock:
        if not worker.alive() or (worker is not mms_worker and worker.repo != payload.model):
            await load(payload.model)
        port = worker.port
        try:
            async with httpx.AsyncClient(timeout=SYNTH_TIMEOUT) as client:
                body: dict[str, Any] = {"text": payload.input, "language": payload.language}
                if payload.reference_audio:
                    body["reference_audio"] = payload.reference_audio
                    body["reference_text"] = payload.reference_text
                if payload.temperature is not None:
                    body["temperature"] = payload.temperature
                extras = dict(payload.extras)
                if payload.speed is not None:
                    extras.setdefault("speed", payload.speed)
                if extras:
                    body["extras"] = extras
                if worker is mms_worker:
                    body["repo"] = payload.model
                response = await client.post(f"http://127.0.0.1:{port}/synthesize", json=body)
        except httpx.HTTPError as exc:
            detail = "El worker TTS no respondió"
            if worker.process:
                try:
                    await asyncio.wait_for(worker.process.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
            if not worker.alive():
                detail = f"El worker TTS terminó y se recargará en la próxima petición: {worker_log_tail(worker)}"
                await worker.stop()
            raise HTTPException(status_code=502, detail=detail) from exc
        if worker is mms_worker and response.status_code == 200:
            # Same least-recently-used order and size as the worker's model cache.
            worker.loaded = [*(repo for repo in worker.loaded if repo != payload.model), payload.model][-MMS_CACHE_SIZE:]
    if response.status_code in (400, 409, 413):
        try:
            detail = str(response.json().get("detail") or "")[:500]
        except ValueError:
            detail = response.text[:500]
        raise HTTPException(status_code=response.status_code, detail=detail)
    if response.status_code != 200:
        raise HTTPException(status_code=502, detail=response.text[:500])
    return Response(
        content=response.content,
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Engine": spec["engine"],
            "X-TTS-Synthesis-Ms": response.headers.get("X-TTS-Synthesis-Ms", ""),
        },
    )


@app.on_event("shutdown")
async def shutdown() -> None:
    await worker.stop()
    await mms_worker.stop()
