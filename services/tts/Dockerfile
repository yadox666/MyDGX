ARG BASE_IMAGE=ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-dev build-essential git ca-certificates \
        ffmpeg sox libsox-dev libsox-fmt-all libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

# The official cu130 wheels ship sm_120 kernels and compute_120 PTX, which run on GB10 (sm_121).
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu130
RUN python3 -m venv /opt/torch \
    && /opt/torch/bin/pip install --index-url "$TORCH_INDEX" torch==2.9.0 torchaudio==2.9.0

COPY constraints.txt install-engine.sh /opt/
COPY engines/chatterbox.* /opt/engine-requirements/
RUN sh /opt/install-engine.sh chatterbox
COPY engines/qwen3.* /opt/engine-requirements/
RUN sh /opt/install-engine.sh qwen3
COPY engines/omnivoice.* /opt/engine-requirements/
RUN sh /opt/install-engine.sh omnivoice
COPY engines/f5.* /opt/engine-requirements/
RUN sh /opt/install-engine.sh f5
COPY engines/cosyvoice.* /opt/engine-requirements/
RUN python3 -m venv /opt/engines/cosyvoice \
    && /opt/engines/cosyvoice/bin/pip install 'setuptools==69.5.1' wheel \
    && echo /opt/torch/lib/python3.12/site-packages \
      > /opt/engines/cosyvoice/lib/python3.12/site-packages/mydgx_torch.pth \
    && /opt/engines/cosyvoice/bin/pip install --no-build-isolation -c /opt/constraints.txt \
      -r /opt/engine-requirements/cosyvoice.txt \
    && /opt/engines/cosyvoice/bin/python -c \
      "import torch, torchaudio; assert torch.__version__.startswith('2.9.0'), torch.__version__" \
    && git clone --depth 1 --recurse-submodules https://github.com/FunAudioLLM/CosyVoice.git /opt/engines/cosyvoice/src
COPY engines/fish.* /opt/engine-requirements/
RUN python3 -m venv /opt/engines/fish \
    && /opt/engines/fish/bin/pip install 'setuptools==69.5.1' wheel \
    && echo /opt/torch/lib/python3.12/site-packages \
      > /opt/engines/fish/lib/python3.12/site-packages/mydgx_torch.pth \
    && /opt/engines/fish/bin/pip install --no-build-isolation -c /opt/constraints.txt \
      -r /opt/engine-requirements/fish.txt \
    && /opt/engines/fish/bin/python -c \
      "import torch, torchaudio; assert torch.__version__.startswith('2.9.0'), torch.__version__" \
    && git clone --depth 1 https://github.com/fishaudio/fish-speech.git /opt/engines/fish/src
# Matcha-TTS (CosyVoice) imports hydra, lightning, gdown, matplotlib and
# modelscope when it loads YAML. Cheap follow-up layer so missing runtime
# deps do not rebuild the engine venv. pyworld 0.3.4 does not build against
# numpy 2 on aarch64; YAML only needs the module importable, so a stub is enough.
COPY engines/cosyvoice-runtime.txt /opt/engine-requirements/
RUN /opt/engines/cosyvoice/bin/pip install --no-build-isolation -c /opt/constraints.txt \
      -r /opt/engine-requirements/cosyvoice-runtime.txt \
    && printf '%s\n' \
      '"""Stub: CosyVoice YAML imports pyworld; inference does not call it."""' \
      'def harvest(*_args, **_kwargs):' \
      '    raise RuntimeError("pyworld is not installed")' \
      'def dio(*_args, **_kwargs):' \
      '    raise RuntimeError("pyworld is not installed")' \
      'def stonemask(*_args, **_kwargs):' \
      '    raise RuntimeError("pyworld is not installed")' \
      > /opt/engines/cosyvoice/lib/python3.12/site-packages/pyworld.py

# Meta MMS-TTS (VITS) for languages the other engines lack, such as Tibetan.
COPY engines/mms.* /opt/engine-requirements/
RUN sh /opt/install-engine.sh mms

RUN python3 -m venv /opt/server \
    && /opt/server/bin/pip install fastapi==0.124.4 "uvicorn[standard]==0.33.0" httpx==0.28.1

WORKDIR /app
COPY server.py worker.py /app/

EXPOSE 9010
CMD ["/opt/server/bin/python", "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "9010", "--workers", "1"]
