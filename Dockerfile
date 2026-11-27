# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.11.14 AS uv

# The UI: TypeScript + Tailwind, type-checked and bundled by Vite into web/dist.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

# Python dependency builder: git resolves git-pinned packages (homr fork) without shipping git or uv in runtime.
FROM python:3.12-slim-trixie AS python-deps
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates libgomp1 \
 && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /srv
ARG WITH_OMR=1
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    if [ "$WITH_OMR" = "1" ]; then \
        uv sync --locked --no-dev --no-install-project --extra omr; \
    else \
        uv sync --locked --no-dev --no-install-project; \
    fi

# Bake homr's ONNX models (segmentation + staff-relations + transformer 617 + title OCR) into /opt/venv
# so scans work offline and the first request isn't a large download.
# Note: upstream liebharc/homr replaced onnx_checkpoints 566 with 617 (commit 0d47667, same vocabulary)
# after bajundotdev/homr@74f2e11 branched, so update configs.py before running `homr --init`.
RUN if [ "$WITH_OMR" = "1" ]; then \
        python -c "import pathlib, homr.transformer.configs as c; p = pathlib.Path(c.__file__); p.write_text(p.read_text().replace('pytorch_model_566-ccd1cb311c368b5711dd238d2464c615397a3f2b', 'pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497'))" \
     && python -m compileall -fq /opt/venv/lib/python3.12/site-packages/homr/transformer \
     && homr --init; \
    fi

FROM python:3.12-slim-trixie AS runtime

# FluidSynth renders MIDI -> WAV offline with the grand piano SoundFont.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fluidsynth libgomp1 \
 && rm -rf /var/lib/apt/lists/*

ENV VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    MPLCONFIGDIR=/tmp/matplotlib \
    PYTHONUNBUFFERED=1

WORKDIR /srv
COPY --from=python-deps /opt/venv /opt/venv
COPY app ./app
COPY samples ./samples
COPY --from=web /web/dist ./web/dist

RUN python -m compileall -q app \
 && useradd --create-home --uid 1000 piano \
 && mkdir -p /data /soundfonts \
 && chown -R piano /data /soundfonts
USER piano

ENV DATA_DIR=/data SOUNDFONT_DIR=/soundfonts SAMPLES_DIR=/srv/samples
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# Test image: the runtime plus pytest/httpx2, so the suite runs against the same FluidSynth and Verovio.
#   docker compose --profile test run --rm test
FROM runtime AS test
USER root
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_PROJECT_ENVIRONMENT=/opt/venv \
    uv sync --locked --only-dev --inexact
COPY pyproject.toml compose.yaml .env.example ./
COPY rog ./rog
COPY tests ./tests
RUN python -m compileall -q rog tests
USER piano
CMD ["pytest", "-p", "no:cacheprovider"]
