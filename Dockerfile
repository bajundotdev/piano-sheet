# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.11.14 AS uv

# The UI: TypeScript + Tailwind, type-checked and bundled by Vite into web/dist.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.12-slim-trixie AS runtime

# FluidSynth renders MIDI -> WAV offline with the grand piano SoundFont.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fluidsynth libgomp1 \
 && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /srv
ARG WITH_OMR=1
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "$WITH_OMR" = "1" ]; then uv sync --frozen --no-dev --extra omr; else uv sync --frozen --no-dev; fi

# Bake homr's ONNX models (segmentation + transformer + title OCR) into the image
# so scans work offline and the first request isn't a large download.
RUN if [ "$WITH_OMR" = "1" ]; then homr --init; fi

COPY app ./app
COPY samples ./samples
COPY --from=web /web/dist ./web/dist

RUN useradd --create-home --uid 1000 piano && mkdir -p /data /soundfonts && chown -R piano /data /soundfonts
USER piano

ENV DATA_DIR=/data SOUNDFONT_DIR=/soundfonts SAMPLES_DIR=/srv/samples
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# Test image: the runtime plus pytest, so the suite runs against the same FluidSynth and Verovio.
#   docker compose --profile test run --rm test
FROM runtime AS test
USER root
ARG WITH_OMR=1
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "$WITH_OMR" = "1" ]; then uv sync --frozen --extra omr; else uv sync --frozen; fi
COPY tests ./tests
USER piano
CMD ["pytest", "-p", "no:cacheprovider"]
