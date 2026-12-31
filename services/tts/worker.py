"""Single-model TTS worker. Runs inside the virtual environment of its engine."""
from __future__ import annotations

import base64
import binascii
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import threading
import time
import unicodedata
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

os.environ.setdefault("WANDB_MODE", "disabled")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

ENGINE = os.environ["MYDGX_TTS_ENGINE"]
REPO = os.environ["MYDGX_TTS_REPO"]
PORT = int(os.environ["MYDGX_TTS_PORT"])
REFERENCE_DIR = Path(os.getenv("MYDGX_TTS_REFERENCE_DIR", "/reference"))
CLIENT_REFERENCE_DIR = Path(os.getenv("MYDGX_TTS_CLIENT_REFERENCE_DIR", "/tmp/mydgx-tts-refs"))
CLIENT_REFERENCE_KEEP = 16
MAX_REFERENCE_BYTES = 10 * 1024 * 1024
MAX_REFERENCE_SECONDS = 60.0
SEED = 1234
LANGUAGE_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "zh": "Chinese"}


class SynthesisBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="en", pattern=r"^[a-z]{2}$")
    reference_audio: str = Field(default="", max_length=14_000_000)
    reference_text: str = Field(default="", max_length=2000)
    temperature: float | None = Field(default=None, ge=0.05, le=1.5)
    extras: dict[str, float] = Field(default_factory=dict, max_length=16)
    # Only the mms worker serves several repos; the others always use MYDGX_TTS_REPO.
    repo: str = Field(default="", max_length=200)


class PreloadBody(BaseModel):
    repo: str = Field(min_length=1, max_length=200)


# Per-engine sampling knobs and their safe ranges; values outside are clamped.
EXTRA_BOUNDS: dict[str, tuple[float, float]] = {
    "temperature": (0.05, 1.5),
    "top_k": (0, 1000),
    "top_p": (0.05, 1.0),
    "min_p": (0.0, 1.0),
    "repetition_penalty": (1.0, 3.0),
    "max_new_tokens": (64, 4096),
    "cfg_weight": (0.0, 2.0),
    "exaggeration": (0.0, 2.0),
    "num_steps": (4, 128),
    "guidance_scale": (0.0, 10.0),
    "class_temperature": (0.0, 5.0),
    "position_temperature": (0.0, 20.0),
    "cfg_strength": (0.0, 10.0),
    "steps": (4, 128),
    "speed": (0.5, 2.0),
}
INTEGER_EXTRAS = {"top_k", "max_new_tokens", "num_steps", "steps"}
ENGINE_EXTRAS: dict[str, set[str]] = {
    "qwen3": {"temperature", "top_k", "top_p", "repetition_penalty", "max_new_tokens"},
    "chatterbox": {"temperature", "cfg_weight", "exaggeration", "repetition_penalty", "min_p", "top_p"},
    "omnivoice": {"num_steps", "guidance_scale", "class_temperature", "position_temperature"},
    "f5": {"cfg_strength", "steps"},
    "cosyvoice": {"speed"},
    "mms": {"speed"},
    "fish": {"temperature", "top_p", "repetition_penalty", "max_new_tokens"},
}


def engine_extras(body: SynthesisBody) -> dict[str, float]:
    """Knobs this engine reads, clamped; others are ignored so a client can send one set for every model."""
    raw = dict(body.extras)
    if body.temperature is not None:
        raw.setdefault("temperature", body.temperature)
    clean: dict[str, float] = {}
    for key in ENGINE_EXTRAS.get(ENGINE, set()) & raw.keys():
        low, high = EXTRA_BOUNDS[key]
        value = min(max(float(raw[key]), low), high)
        clean[key] = int(round(value)) if key in INTEGER_EXTRAS else value
    return clean


def client_reference(encoded: str) -> Path:
    """Decode a client reference voice into a normalized WAV cached by content hash."""
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="reference_audio no es base64 válido") from exc
    if not raw or len(raw) > MAX_REFERENCE_BYTES:
        raise HTTPException(status_code=413, detail="La voz de referencia supera el límite")
    digest = hashlib.sha256(raw).hexdigest()
    target = CLIENT_REFERENCE_DIR / f"{digest}.wav"
    if target.is_file():
        os.utime(target)
        return target
    try:
        data, rate = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="La voz de referencia no es un audio legible") from exc
    if not rate or data.shape[0] / rate > MAX_REFERENCE_SECONDS:
        raise HTTPException(status_code=400, detail="La voz de referencia supera 60 s")
    CLIENT_REFERENCE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_suffix(".part")
    sf.write(str(tmp), data.mean(axis=1), rate, format="WAV", subtype="PCM_16")
    tmp.replace(target)
    for stale in sorted(CLIENT_REFERENCE_DIR.glob("*.wav"), key=lambda p: p.stat().st_mtime)[:-CLIENT_REFERENCE_KEEP]:
        stale.unlink(missing_ok=True)
    return target


def reference_voice() -> tuple[Path, str]:
    manifest = json.loads((REFERENCE_DIR / "manifest.json").read_text(encoding="utf-8"))
    voice = manifest["voices"][0]
    path = REFERENCE_DIR / voice["filename"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != voice["sha256"]:
        raise RuntimeError("La voz de referencia no coincide con su manifiesto")
    return path, str(voice["reference_text"])


def snapshot_dir(repo: str) -> Path:
    root = Path(os.getenv("HF_HUB_CACHE", "/hf/hub")) / f"models--{repo.replace('/', '--')}"
    ref = root / "refs" / "main"
    if ref.is_file():
        candidate = root / "snapshots" / ref.read_text().strip()
        if candidate.is_dir():
            return candidate
    snapshots = sorted((root / "snapshots").iterdir())
    if not snapshots:
        raise RuntimeError(f"{repo} no tiene snapshot local")
    return snapshots[-1]


def dtype() -> torch.dtype:
    return torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16


def as_mono(audio: Any) -> np.ndarray:
    if isinstance(audio, torch.Tensor):
        audio = audio.detach().float().cpu().numpy()
    if isinstance(audio, (list, tuple)):
        audio = np.concatenate([as_mono(part) for part in audio]) if audio else np.zeros(0)
    return np.asarray(audio, dtype=np.float32).reshape(-1)


Synth = Callable[[str, str, Path, str, "dict[str, float]"], np.ndarray]


def load_qwen3(_ref_audio: Path, _ref_text: str) -> tuple[Synth, int]:
    from faster_qwen3_tts import FasterQwen3TTS

    model = FasterQwen3TTS.from_pretrained(
        str(snapshot_dir(REPO)), device="cuda", dtype=dtype(), attn_implementation="sdpa",
    )
    model.warmup(prefill_len=100)
    sample_rate = 24_000

    def synth(text: str, language: str, ref_audio: Path, ref_text: str, extras: dict[str, float]) -> np.ndarray:
        sampling = {key: extras[key] for key in ("top_k", "top_p") if key in extras}
        # Below 1.1 the CUDA model stops emitting EOS and pads with silence up to
        # max_new_tokens (minutes of audio for one sentence). The text-based budget
        # (12 Hz codec, ~14 chars/s, 3x slack + 3 s) bounds any other runaway.
        budget = int(12 * (len(text) / 14 * 3 + 3))
        chunks = []
        for audio, rate, _ in model.generate_voice_clone_streaming(
            text=text,
            language=LANGUAGE_NAMES.get(language, "English"),
            ref_audio=str(ref_audio),
            ref_text=ref_text,
            chunk_size=8,
            max_new_tokens=min(int(extras.get("max_new_tokens", 1200)), budget),
            temperature=extras.get("temperature", 0.3),
            repetition_penalty=max(extras.get("repetition_penalty", 1.5), 1.1),
            non_streaming_mode=True,
            **sampling,
        ):
            if int(rate) != sample_rate:
                raise RuntimeError(f"Sample rate inesperado: {rate}")
            chunks.append(as_mono(audio))
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)

    return synth, sample_rate


def load_chatterbox(ref_audio: Path, _: str) -> tuple[Synth, int]:
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    model = ChatterboxMultilingualTTS.from_pretrained(device="cuda")
    model.prepare_conditionals(str(ref_audio), exaggeration=0.35)
    prepared = {"path": ref_audio}

    def synth(text: str, language: str, ref: Path, _text: str, extras: dict[str, float]) -> np.ndarray:
        exaggeration = extras.get("exaggeration", 0.35)
        if ref != prepared["path"]:
            model.prepare_conditionals(str(ref), exaggeration=exaggeration)
            prepared["path"] = ref
        sampling = {key: extras[key] for key in ("min_p", "top_p") if key in extras}
        return as_mono(model.generate(
            text,
            language_id=language,
            exaggeration=exaggeration,
            cfg_weight=extras.get("cfg_weight", 0.35),
            temperature=extras.get("temperature", 0.6),
            repetition_penalty=extras.get("repetition_penalty", 1.2),
            **sampling,
        ))

    return synth, int(model.sr)


def load_omnivoice(ref_audio: Path, ref_text: str) -> tuple[Synth, int]:
    from omnivoice import OmniVoice

    model = OmniVoice.from_pretrained(str(snapshot_dir(REPO)), device_map="cuda:0", dtype=torch.float16)
    prompts: dict[tuple[Path, str], Any] = {
        (ref_audio, ref_text): model.create_voice_clone_prompt(ref_audio=str(ref_audio), ref_text=ref_text),
    }

    config_type = sys.modules[OmniVoice.__module__].OmniVoiceGenerationConfig

    def synth(text: str, _: str, ref: Path, ref_text_: str, extras: dict[str, float]) -> np.ndarray:
        key = (ref, ref_text_)
        if key not in prompts:
            if len(prompts) >= 8:
                prompts.pop(next(iter(prompts)))
            prompts[key] = model.create_voice_clone_prompt(ref_audio=str(ref), ref_text=ref_text_)
        config = None
        if extras:
            config = config_type(
                num_step=int(extras.get("num_steps", 32)),
                guidance_scale=extras.get("guidance_scale", 2.0),
                class_temperature=extras.get("class_temperature", 0.0),
                position_temperature=extras.get("position_temperature", 5.0),
            )
        return as_mono(model.generate(text=text, voice_clone_prompt=prompts[key], generation_config=config))

    return synth, 24_000


def load_f5(_ref_audio: Path, _ref_text: str) -> tuple[Synth, int]:
    from f5_tts.api import F5TTS

    root = snapshot_dir(REPO) / "F5TTS_v1_Base"
    checkpoint = next(iter(sorted(root.glob("model_*.safetensors"))), None)
    if not checkpoint:
        raise RuntimeError("No se encontró el checkpoint F5TTS_v1_Base")
    vocab = root / "vocab.txt"
    model = F5TTS(
        model="F5TTS_v1_Base",
        ckpt_file=str(checkpoint),
        vocab_file=str(vocab) if vocab.is_file() else "",
        vocoder_local_path=str(snapshot_dir("charactr/vocos-mel-24khz")),
        device="cuda",
    )

    def synth(text: str, _: str, ref: Path, ref_text: str, extras: dict[str, float]) -> np.ndarray:
        wav, _rate, _spec = model.infer(
            ref_file=str(ref), ref_text=ref_text, gen_text=text, seed=SEED,
            cfg_strength=extras.get("cfg_strength", 2.0), nfe_step=int(extras.get("steps", 32)),
            remove_silence=False, show_info=lambda *_: None,
        )
        return as_mono(wav)

    return synth, int(model.target_sample_rate)


def engine_src(engine: str) -> Path:
    return Path(os.getenv("MYDGX_TTS_ENGINE_ROOT", "/opt/engines")) / engine / "src"


def load_cosyvoice(ref_audio: Path, ref_text: str) -> tuple[Synth, int]:
    src = engine_src("cosyvoice")
    if not src.is_dir():
        raise RuntimeError("El código de CosyVoice no está en la imagen TTS")
    sys.path.insert(0, str(src))
    sys.path.insert(0, str(src / "third_party" / "Matcha-TTS"))
    import onnxruntime as ort

    original_session = ort.InferenceSession

    def cpu_session(path, sess_options=None, providers=None, **kwargs):  # noqa: ANN001
        return original_session(
            path, sess_options=sess_options, providers=["CPUExecutionProvider"], **kwargs,
        )

    ort.InferenceSession = cpu_session  # type: ignore[method-assign]
    from cosyvoice.cli.cosyvoice import AutoModel

    model = AutoModel(model_dir=str(snapshot_dir(REPO)), load_trt=False, load_vllm=False, fp16=True)
    sample_rate = int(model.sample_rate)

    def prompt_text(transcript: str) -> str:
        body = " ".join(transcript.split()) or "You are a helpful assistant."
        if "<|endofprompt|>" in body:
            return body
        return f"You are a helpful assistant.<|endofprompt|>{body}"

    def synth(text: str, _: str, ref: Path, ref_text_: str, extras: dict[str, float]) -> np.ndarray:
        chunks = []
        for out in model.inference_zero_shot(
            text,
            prompt_text(ref_text_),
            str(ref),
            stream=False,
            speed=float(extras.get("speed", 1.0)),
        ):
            chunks.append(as_mono(out["tts_speech"]))
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)

    _ = (ref_audio, ref_text)
    return synth, sample_rate


def load_fish(ref_audio: Path, ref_text: str) -> tuple[Synth, int]:
    src = engine_src("fish")
    if not src.is_dir():
        raise RuntimeError("El código de Fish Speech no está en la imagen TTS")
    sys.path.insert(0, str(src))
    os.chdir(src)
    from fish_speech.utils.schema import ServeReferenceAudio, ServeTTSRequest
    from tools.server.model_manager import ModelManager

    root = snapshot_dir(REPO)
    manager = ModelManager(
        mode="tts",
        device="cuda",
        half=False,
        compile=False,
        llama_checkpoint_path=str(root),
        decoder_checkpoint_path=str(root / "codec.pth"),
        decoder_config_name="modded_dac_vq",
    )
    engine = manager.tts_inference_engine
    decoder = engine.decoder_model
    sample_rate = int(getattr(decoder, "sample_rate", 44100))

    def synth(text: str, _: str, ref: Path, ref_text_: str, extras: dict[str, float]) -> np.ndarray:
        request = ServeTTSRequest(
            text=text,
            references=[ServeReferenceAudio(audio=ref.read_bytes(), text=ref_text_)],
            temperature=float(extras.get("temperature", 0.8)),
            top_p=float(extras.get("top_p", 0.8)),
            repetition_penalty=float(extras.get("repetition_penalty", 1.1)),
            max_new_tokens=int(extras.get("max_new_tokens", 1024)),
        )
        audio = None
        for result in engine.inference(request):
            if result.code == "error":
                raise RuntimeError(str(result.error or "Fish Speech no generó audio"))
            if result.code == "final" and result.audio:
                audio = as_mono(result.audio[1])
        return audio if audio is not None else np.zeros(0, dtype=np.float32)

    _ = (ref_audio, ref_text)
    return synth, sample_rate


# Signs missing from the MMS Tibetan vocabulary, mapped to how Central Tibetan reads them.
MMS_TIBETAN_FOLD = str.maketrans({
    "\u0f00": "ཨོམ",  # ༀ
    "\u0f7e": "མ",  # anusvara ཾ
    "\u0f82": "མ",  # nada ྂ
    "\u0f83": "མ",  # anusvara ྃ
    "\u0f4e": "ན",  # ཎ
    "\u0f9e": "ྣ",
    "\u0f65": "ཤ",  # ཥ
    "\u0fb5": "ཤ",
    "\u0f80": "ི",  # reversed i ྀ
    "\u0f7f": None,  # visarga ཿ
})
MMS_PAUSE_SECONDS = 0.25
MMS_REPO = re.compile(r"facebook/mms-tts-([a-z]{3})(?:-(?:script|dialect)_[a-z]+)?")
# Each language is a ~36M-parameter VITS model; keep the most recently used ones on the GPU.
MMS_CACHE_SIZE = 8
MMS_SAMPLE_RATE = 16000
mms_cache: "OrderedDict[str, tuple[Any, Any]]" = OrderedDict()
mms_uroman: list[Any] = []


def mms_phrases(text: str) -> list[str]:
    if any("\u0f00" <= char <= "\u0fff" for char in text):
        text = unicodedata.normalize("NFD", text).translate(MMS_TIBETAN_FOLD)
    return [part.strip() for part in re.split(r"[།༎༏༐༑༔.!?;।॥。！？؟]+", text) if part.strip()]


def mms_model(repo: str) -> tuple[Any, Any]:
    from transformers import AutoTokenizer, VitsModel

    if not MMS_REPO.fullmatch(repo):
        raise HTTPException(status_code=400, detail="Modelo MMS no válido")
    if repo in mms_cache:
        mms_cache.move_to_end(repo)
        return mms_cache[repo]
    try:
        root = snapshot_dir(repo)
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=f"{repo} no está descargado") from exc
    tokenizer = AutoTokenizer.from_pretrained(root)
    model = VitsModel.from_pretrained(root).to("cuda").eval()
    if int(model.config.sampling_rate) != MMS_SAMPLE_RATE:
        raise HTTPException(status_code=400, detail=f"{repo} no genera audio a {MMS_SAMPLE_RATE} Hz")
    mms_cache[repo] = (tokenizer, model)
    while len(mms_cache) > MMS_CACHE_SIZE:
        mms_cache.popitem(last=False)
        torch.cuda.empty_cache()
    return tokenizer, model


def mms_romanize(text: str, repo: str) -> str:
    if not mms_uroman:
        import uroman

        mms_uroman.append(uroman.Uroman())
    match = MMS_REPO.fullmatch(repo)
    return str(mms_uroman[0].romanize_string(text, lcode=match.group(1) if match else None))


def mms_synth(repo: str) -> Synth:
    tokenizer, model = mms_model(repo)
    pause = np.zeros(int(MMS_PAUSE_SECONDS * MMS_SAMPLE_RATE), dtype=np.float32)

    def synth(text: str, _: str, _ref: Path, _ref_text: str, extras: dict[str, float]) -> np.ndarray:
        model.speaking_rate = extras.get("speed", 1.0)
        pieces: list[np.ndarray] = []
        for phrase in mms_phrases(text):
            if getattr(tokenizer, "is_uroman", False):
                phrase = mms_romanize(phrase, repo)
            inputs = tokenizer(phrase, return_tensors="pt").to("cuda")
            if inputs["input_ids"].shape[-1] < 2:
                continue
            pieces += [as_mono(model(**inputs).waveform), pause]
        if not pieces:
            raise HTTPException(status_code=400, detail="El texto no contiene caracteres que este modelo sepa leer")
        return np.concatenate(pieces[:-1])

    return synth


def load_mms(_ref_audio: Path, _ref_text: str) -> tuple[Synth, int]:
    return mms_synth(REPO), MMS_SAMPLE_RATE


LOADERS = {
    "qwen3": load_qwen3,
    "chatterbox": load_chatterbox,
    "omnivoice": load_omnivoice,
    "f5": load_f5,
    "cosyvoice": load_cosyvoice,
    "fish": load_fish,
    "mms": load_mms,
}

state: dict[str, Any] = {"ready": False}
lock = threading.Lock()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ready": state["ready"], "engine": ENGINE, "repo": REPO, "loaded": list(mms_cache)}


@app.post("/preload")
def preload(body: PreloadBody) -> dict[str, Any]:
    if ENGINE != "mms":
        raise HTTPException(status_code=400, detail="Solo el motor mms carga varios modelos")
    with lock:
        mms_model(body.repo)
    return {"loaded": list(mms_cache)}


@app.post("/synthesize")
def synthesize(body: SynthesisBody) -> Response:
    if not state["ready"]:
        raise HTTPException(status_code=503, detail="Modelo no cargado")
    text = " ".join(body.text.split())
    if body.reference_audio:
        ref_text = " ".join(body.reference_text.split())
        if not ref_text:
            raise HTTPException(status_code=400, detail="reference_text es obligatorio con reference_audio")
        ref_audio = client_reference(body.reference_audio)
    else:
        ref_audio, ref_text = state["reference"]
    with lock:
        torch.manual_seed(SEED)
        torch.cuda.manual_seed_all(SEED)
        started = time.monotonic()
        try:
            with torch.inference_mode():
                synth = mms_synth(body.repo) if ENGINE == "mms" and body.repo else state["synth"]
                samples = synth(text, body.language, ref_audio, ref_text, engine_extras(body))
            torch.cuda.synchronize()
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"{type(exc).__name__}: {exc}"[:500],
            ) from exc
        elapsed_ms = (time.monotonic() - started) * 1000
    if not samples.size:
        raise HTTPException(status_code=500, detail="El motor devolvió audio vacío")
    buffer = io.BytesIO()
    sf.write(buffer, np.clip(samples, -1.0, 1.0), state["sample_rate"], format="WAV", subtype="PCM_16")
    return Response(
        content=buffer.getvalue(),
        media_type="audio/wav",
        headers={"X-TTS-Synthesis-Ms": f"{elapsed_ms:.1f}"},
    )


def soundfile_load(path: Any, *_: Any, **__: Any) -> tuple[torch.Tensor, int]:
    """Stand in for torchaudio.load on aarch64 torch 2.9 (no torchcodec).

    Fish Speech passes a BytesIO of the reference WAV; CosyVoice and others pass
    filesystem paths. sf.read accepts both, but str(BytesIO) is not a filename.
    """
    source: Any = path
    if hasattr(path, "read"):
        if hasattr(path, "seek"):
            try:
                path.seek(0)
            except Exception:
                pass
    elif isinstance(path, (str, os.PathLike)):
        source = os.fspath(path)
    else:
        source = str(path)
    data, sample_rate = sf.read(source, dtype="float32", always_2d=True)
    return torch.from_numpy(np.ascontiguousarray(data.T)), int(sample_rate)


def main() -> None:
    if ENGINE not in LOADERS:
        raise SystemExit(f"Motor {ENGINE} sin adaptador")
    if importlib.util.find_spec("torchcodec") is None:
        import torchaudio

        # torchaudio 2.9 delegates load() to torchcodec, which has no aarch64 build for torch 2.9.
        torchaudio.load = soundfile_load
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    ref_audio, ref_text = reference_voice()
    state["reference"] = (ref_audio, ref_text)
    started = time.monotonic()
    state["synth"], state["sample_rate"] = LOADERS[ENGINE](ref_audio, ref_text)
    state["ready"] = True
    print(f"{ENGINE} {REPO} cargado en {time.monotonic() - started:.1f}s", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
