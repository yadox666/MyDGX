ARG BASE_IMAGE=ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b
FROM ${BASE_IMAGE}

# pyannote 4 reports usage metrics unless told not to; weights come only from the read-only cache.
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYANNOTE_METRICS_ENABLED=0 \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

# The official cu130 wheels ship sm_120 kernels and compute_120 PTX, which run on GB10 (sm_121).
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu130
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --index-url "$TORCH_INDEX" torch==2.9.0 torchaudio==2.9.0

# No torchcodec wheel exists for this torch on aarch64 and the server decodes with FFmpeg,
# so pyannote goes in without its dependency list. pyannoteai-sdk (hosted service) is left out.
COPY constraints.txt requirements.txt /opt/
RUN /opt/venv/bin/pip install -c /opt/constraints.txt -r /opt/requirements.txt \
    && /opt/venv/bin/pip install --no-deps pyannote.audio==4.2.0 \
    && /opt/venv/bin/python -c \
      "import torch, pyannote.audio.pipelines; assert torch.__version__.startswith('2.9.0'), torch.__version__"

WORKDIR /app
COPY server.py /app/server.py

EXPOSE 9020
CMD ["/opt/venv/bin/python", "-m", "uvicorn", "server:app", "--host", "0.0.0.0", "--port", "9020", "--workers", "1"]
