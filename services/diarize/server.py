import asyncio
import base64
import binascii
import importlib.metadata
import os
import string
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse


app = FastAPI(title="MyDGX Diarize", version="1.0.0")
MODEL_REPO = os.getenv("DIARIZE_MODEL", "pyannote/speaker-diarization-community-1")
HF_HUB = Path(os.getenv("DIARIZE_HF_HUB", "/hf/hub"))
MATCH_THRESHOLD = float(os.getenv("DIARIZE_MATCH", "0.6"))
MAX_UPLOAD_BYTES = int(os.getenv("DIARIZE_MAX_UPLOAD_MB", "256")) * 1024 * 1024
MAX_REQUEST_BYTES = MAX_UPLOAD_BYTES + 16 * 1024 * 1024
MAX_KNOWN_SPEAKERS = 4
MAX_REFERENCE_SECONDS = 30
MAX_SPEAKERS = 20
SAMPLE_RATE = 16_000
FFMPEG_TIMEOUT_SECONDS = 600


class RequestSizeLimit:
    """Reject oversized bodies before multipart parsing spools them to disk."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH"}:
            await self.inner(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_large = int(declared) > MAX_REQUEST_BYTES
            except ValueError:
                await JSONResponse({"detail": "Content-Length no válido"}, status_code=400)(scope, receive, send)
                return
            if too_large:
                await JSONResponse({"detail": "El audio supera el límite configurado"}, status_code=413)(scope, receive, send)
                return
        received = 0

        async def limited_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > MAX_REQUEST_BYTES:
                    raise HTTPException(status_code=413, detail="El audio supera el límite configurado")
            return message

        await self.inner(scope, limited_receive, send)


app.add_middleware(RequestSizeLimit)
_pipeline: Any = None
_model_lock = asyncio.Lock()
_inference_lock = asyncio.Lock()


def snapshot() -> Path | None:
    root = HF_HUB / f"models--{MODEL_REPO.replace('/', '--')}"
    ref = root / "refs" / "main"
    if ref.is_file():
        candidate = root / "snapshots" / ref.read_text().strip()
        if (candidate / "config.yaml").is_file():
            return candidate
    snapshots = sorted(path for path in (root / "snapshots").glob("*") if (path / "config.yaml").is_file())
    return snapshots[-1] if snapshots else None


def build_pipeline() -> Any:
    from pyannote.audio import Pipeline

    path = snapshot()
    if path is None:
        raise HTTPException(503, f"Falta el modelo {MODEL_REPO}; descárgalo desde MyDGX")
    pipeline = Pipeline.from_pretrained(str(path))
    if pipeline is None:
        raise HTTPException(503, f"No se pudo cargar {MODEL_REPO}")
    if torch.cuda.is_available():
        pipeline.to(torch.device("cuda"))
    return pipeline


async def loaded_pipeline() -> Any:
    global _pipeline
    async with _model_lock:
        if _pipeline is None:
            _pipeline = await asyncio.to_thread(build_pipeline)
        return _pipeline


def decode(path: Path, max_seconds: float | None = None) -> dict[str, Any]:
    """Mono 16 kHz float PCM through FFmpeg, so pyannote never needs torchcodec."""
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(path),
        *(["-t", str(max_seconds)] if max_seconds else []),
        "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1",
    ]
    try:
        pcm = subprocess.run(command, capture_output=True, check=True, timeout=FFMPEG_TIMEOUT_SECONDS).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(415, "No se pudo leer el audio") from exc
    if len(pcm) < SAMPLE_RATE * 4:
        raise HTTPException(422, "El audio dura menos de un segundo")
    wave = torch.from_numpy(np.frombuffer(pcm, dtype=np.float32).copy()).unsqueeze(0)
    return {"waveform": wave, "sample_rate": SAMPLE_RATE}


async def temporary_upload(upload: UploadFile) -> Path:
    suffix = "".join(ch for ch in Path(upload.filename or "audio.bin").suffix[:16] if ch.isalnum() or ch == ".")
    descriptor, raw_path = tempfile.mkstemp(prefix="mydgx-diarize-", suffix=suffix)
    path = Path(raw_path)
    total = 0
    try:
        with os.fdopen(descriptor, "wb") as target:
            while chunk := await upload.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "El audio supera el límite configurado")
                target.write(chunk)
        if total == 0:
            raise HTTPException(400, "El archivo de audio está vacío")
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()


def reference_file(reference: str) -> Path:
    """Known-speaker samples arrive as data URLs, as in OpenAI's diarization API."""
    header, _, encoded = reference.strip().partition(",")
    if not header.startswith("data:audio/") or ";base64" not in header:
        raise HTTPException(400, "known_speaker_references[] debe ser un data URL de audio en base64")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, "Muestra de voz con base64 no válido") from exc
    if not raw or len(raw) > 16 * 1024 * 1024:
        raise HTTPException(413, "Cada muestra de voz debe ocupar menos de 16 MiB")
    descriptor, raw_path = tempfile.mkstemp(prefix="mydgx-diarize-ref-")
    with os.fdopen(descriptor, "wb") as target:
        target.write(raw)
    return Path(raw_path)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def voiceprint(pipeline: Any, audio: dict[str, Any]) -> np.ndarray:
    vector = np.asarray(pipeline._embedding(audio["waveform"][None])[0], dtype=np.float32)
    if not np.isfinite(vector).all():
        raise HTTPException(422, "La muestra de voz no contiene voz")
    return vector


def speaker_voiceprint(pipeline: Any, audio: dict[str, Any], exclusive: Any, label: str) -> np.ndarray | None:
    """Clustering centroids live in another space than the embedding model's output, so each speaker's own
    speech goes through the same model as the reference sample."""
    waveform = audio["waveform"]
    limit = MAX_REFERENCE_SECONDS * SAMPLE_RATE
    pieces, taken = [], 0
    for segment in exclusive.label_timeline(label):
        start, end = int(segment.start * SAMPLE_RATE), int(segment.end * SAMPLE_RATE)
        piece = waveform[:, start:min(end, start + limit - taken)]
        pieces.append(piece)
        taken += piece.shape[1]
        if taken >= limit:
            break
    if taken < SAMPLE_RATE:
        return None
    try:
        return voiceprint(pipeline, {"waveform": torch.cat(pieces, dim=1), "sample_rate": SAMPLE_RATE})
    except HTTPException:
        return None


def assign_names(
    labels: list[str], vectors: dict[str, np.ndarray | None], known: list[tuple[str, np.ndarray]],
) -> tuple[dict[str, str], dict[str, float]]:
    """Give each known name to at most one speaker, the most similar one above the threshold."""
    scores = {
        label: {name: cosine(vector, ref) for name, ref in known}
        for label, vector in vectors.items() if vector is not None
    }
    best = {label: max(scores.get(label, {}).values(), default=0.0) for label in labels}
    names: dict[str, str] = {}
    pairs = sorted(
        ((score, label, name) for label, row in scores.items() for name, score in row.items()),
        reverse=True,
    )
    for score, label, name in pairs:
        if score >= MATCH_THRESHOLD and label not in names and name not in names.values():
            names[label] = name
    letters = iter(string.ascii_uppercase)
    for label in labels:
        if label not in names:
            names[label] = next(letters, label)
    return names, best


def diarize(
    pipeline: Any, audio: dict[str, Any], references: list[tuple[str, dict[str, Any]]],
    min_speakers: int | None, max_speakers: int | None,
) -> dict[str, Any]:
    known = [(name, voiceprint(pipeline, sample)) for name, sample in references]
    out = pipeline(audio, min_speakers=min_speakers, max_speakers=max_speakers)
    exclusive = out.exclusive_speaker_diarization
    labels = list(out.speaker_diarization.labels())
    vectors = {label: speaker_voiceprint(pipeline, audio, exclusive, label) for label in labels} if known else {}
    names, similarity = assign_names(labels, vectors, known)
    speakers = {
        names[label]: {
            "seconds": round(float(exclusive.label_duration(label)), 1),
            "similarity": round(similarity[label], 3),
        }
        for label in labels
    }
    segments = [
        {
            "type": "transcript.text.segment", "id": f"seg_{index}",
            "start": round(turn.start, 2), "end": round(turn.end, 2), "text": "", "speaker": names[label],
        }
        for index, (turn, _, label) in enumerate(exclusive.itertracks(yield_label=True))
    ]
    duration = audio["waveform"].shape[1] / SAMPLE_RATE
    return {"text": "", "duration": round(duration, 2), "segments": segments, "speakers": speakers}


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": importlib.metadata.version("pyannote.audio"),
        "model": MODEL_REPO,
        "installed": snapshot() is not None,
        "loaded": _pipeline is not None,
        "cuda": torch.cuda.is_available(),
    }


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    return {"object": "list", "data": [{
        "id": MODEL_REPO, "object": "model", "owned_by": "pyannote",
        "task": "diarize", "installed": snapshot() is not None,
    }]}


@app.post("/v1/models/load")
async def load_model() -> dict[str, Any]:
    await loaded_pipeline()
    return {"loaded": True}


@app.delete("/v1/models")
async def unload_models() -> dict[str, Any]:
    global _pipeline
    async with _model_lock:
        _pipeline = None
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return {"loaded": False}


@app.post("/v1/audio/transcriptions")
async def transcriptions(
    file: UploadFile = File(...),
    model: str = Form(MODEL_REPO),
    response_format: str = Form("diarized_json"),
    min_speakers: int | None = Form(None),
    max_speakers: int | None = Form(None),
    known_speaker_names: list[str] = Form([], alias="known_speaker_names[]"),
    known_speaker_references: list[str] = Form([], alias="known_speaker_references[]"),
) -> Any:
    if response_format != "diarized_json":
        raise HTTPException(400, "Este modelo solo devuelve response_format=diarized_json")
    if len(known_speaker_names) != len(known_speaker_references):
        raise HTTPException(400, "Envía un known_speaker_references[] por cada known_speaker_names[]")
    if len(known_speaker_names) > MAX_KNOWN_SPEAKERS:
        raise HTTPException(400, f"Como máximo {MAX_KNOWN_SPEAKERS} hablantes conocidos")
    names = [name.strip()[:64] for name in known_speaker_names]
    if any(not name for name in names) or len(set(names)) != len(names):
        raise HTTPException(400, "Los nombres de hablantes conocidos deben ser distintos y no vacíos")
    for value in (min_speakers, max_speakers):
        if value is not None and not 1 <= value <= MAX_SPEAKERS:
            raise HTTPException(400, f"min_speakers y max_speakers van de 1 a {MAX_SPEAKERS}")
    if min_speakers and max_speakers and min_speakers > max_speakers:
        raise HTTPException(400, "min_speakers no puede superar max_speakers")
    paths = [await temporary_upload(file)]
    try:
        for reference in known_speaker_references:
            paths.append(await asyncio.to_thread(reference_file, reference))
        audio = await asyncio.to_thread(decode, paths[0])
        references = [
            (name, await asyncio.to_thread(decode, path, MAX_REFERENCE_SECONDS))
            for name, path in zip(names, paths[1:])
        ]
        pipeline = await loaded_pipeline()
        async with _inference_lock:
            return await asyncio.to_thread(diarize, pipeline, audio, references, min_speakers, max_speakers)
    finally:
        for path in paths:
            path.unlink(missing_ok=True)
