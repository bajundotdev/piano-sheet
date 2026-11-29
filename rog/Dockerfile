# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.11.14 AS uv

# Ubuntu 24.04 ships Python 3.12 natively + CUDA 12.6 + cuDNN 9 (compatible with ROG RTX 2070 Driver 595+ / CUDA 13.2).
FROM nvidia/cuda:12.6.3-cudnn-runtime-ubuntu24.04

ENV DEBIAN_FRONTEND=noninteractive \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3.12 \
      python3.12-venv \
      git \
      ca-certificates \
      curl \
      libgl1 \
      libglib2.0-0 \
      libgomp1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv

COPY rog/pyproject.toml /srv/rog/pyproject.toml
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv venv /opt/venv --python python3.12 \
 && uv pip install -r /srv/rog/pyproject.toml

# onnxruntime-gpu's CUDA 13 libraries come from pip (homr[cuda]), not from the base image.
ENV LD_LIBRARY_PATH=/opt/venv/lib/python3.12/site-packages/nvidia/cublas/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cuda_runtime/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cudnn/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cufft/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cuda_nvrtc/lib:/opt/venv/lib/python3.12/site-packages/nvidia/nvjitlink/lib

# Bake homr's ONNX models (segmentation + staff-relations + transformer 617 + RapidOCR) into /opt/venv.
# Upstream liebharc/homr replaced onnx_checkpoints 566 with 617 (commit 0d47667, same vocabulary)
# after bajundotdev/homr@74f2e11 branched, so patch configs.py before running `homr --init`.
RUN python -c "import pathlib, homr.transformer.configs as c; p = pathlib.Path(c.__file__); p.write_text(p.read_text().replace('pytorch_model_566-ccd1cb311c368b5711dd238d2464c615397a3f2b', 'pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497'))" \
 && python -m compileall -fq /opt/venv/lib/python3.12/site-packages/homr/transformer \
 && homr --init

COPY app /srv/app
COPY rog /srv/rog

RUN python -m compileall -q /srv/rog \
 && useradd --create-home --uid 1000 --non-unique rogai \
 && mkdir -p /models /tmp/rog-work \
 && chown -R rogai /models /tmp/rog-work
USER rogai

ENV MODELS_DIR=/models \
    OLLAMA_URL=http://ollama:11434 \
    OLLAMA_MODEL=qwen2.5vl:7b

EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=25s \
  CMD python -c "import os,urllib.request,sys; h={'Authorization':f'Bearer {t}'} if (t:=os.environ.get('ROG_AI_TOKEN','').strip()) else {}; req=urllib.request.Request('http://127.0.0.1:8090/health',headers=h); sys.exit(0 if urllib.request.urlopen(req,timeout=4).status==200 else 1)"
CMD ["uvicorn", "rog.server:app", "--host", "0.0.0.0", "--port", "8090"]
