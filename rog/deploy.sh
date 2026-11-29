#!/usr/bin/env bash
# Idempotent one-command deployment of Sheet Piano's CUDA GPU AI worker to Bajun's ROG laptop.
#
# Discovered ROG Laptop Target (Tailscale + SSH key pre-configured):
#   SSH / Tailscale MagicDNS : rog-ai
#   Tailscale IPv4           : 100.64.167.48
#   Direct LAN Peer IPv4     : 192.168.68.57
#   Hardware / OS            : ASUS ROG Strix G532LW (Ubuntu x86_64) · NVIDIA GeForce RTX 2070 (8192 MiB)
#
# Usage:
#   ./rog/deploy.sh               # rsync + docker compose up -d --build + health check
#   ./rog/deploy.sh --check       # read-only SSH/GPU/Docker pre-flight check (changes nothing)
#   ./rog/deploy.sh --bootstrap   # install docker-compose-v2 + nvidia-container-toolkit on Ubuntu first, then deploy
#   ./rog/deploy.sh --user-service # non-root user-space uv + CUDA venv + host Ollama + systemd --user service on :8090

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

ROG_HOST="${ROG_HOST:-rog-ai}"
ROG_DIR="${ROG_DIR:-~/sheet-piano-rog}"
ROG_AI_PORT="${ROG_AI_PORT:-8090}"
OLLAMA_MODEL="${OLLAMA_MODEL:-qwen2.5vl:7b}"
ROG_AI_TOKEN="${ROG_AI_TOKEN:-}"
USE_HOST_OLLAMA="${USE_HOST_OLLAMA:-0}"

MODE="deploy"
if [[ "${1:-}" == "--check" ]]; then
  MODE="check"
elif [[ "${1:-}" == "--bootstrap" ]]; then
  MODE="bootstrap"
elif [[ "${1:-}" == "--user-service" ]]; then
  MODE="user-service"
  OLLAMA_MODEL="${USER_SERVICE_OLLAMA_MODEL:-qwen2.5vl:3b}"
fi

echo "==> Connecting to ROG GPU host: ${ROG_HOST} (port ${ROG_AI_PORT})"
ssh -o BatchMode=yes -o ConnectTimeout=5 "${ROG_HOST}" \
  "nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader && docker --version"

if [[ "${MODE}" == "check" ]]; then
  echo "==> Checking Docker Compose v2 & NVIDIA Container Runtime on ${ROG_HOST}..."
  ssh -o BatchMode=yes "${ROG_HOST}" '
    if docker compose version >/dev/null 2>&1; then
      echo "  [ok] $(docker compose version)"
    else
      echo "  [missing] docker-compose-v2 plugin (run ./rog/deploy.sh --bootstrap)"
    fi
    if docker info --format "{{json .Runtimes}}" 2>/dev/null | grep -q nvidia; then
      echo "  [ok] nvidia container runtime registered"
    else
      echo "  [missing] nvidia-container-toolkit runtime (run ./rog/deploy.sh --bootstrap)"
    fi
    if command -v ollama >/dev/null 2>&1; then
      echo "  [info] native host Ollama detected: $(command -v ollama)"
    fi
  '
  exit 0
fi

if [[ "${MODE}" == "user-service" ]]; then
  echo "==> Syncing rog/ and app/ to ${ROG_HOST}:${ROG_DIR} (non-root user-space CUDA mode) ..."
  ssh -o BatchMode=yes "${ROG_HOST}" "mkdir -p ${ROG_DIR}/rog ${ROG_DIR}/app"
  rsync -az --delete \
    --exclude '__pycache__/' \
    --exclude '*.pyc' \
    --exclude '.pytest_cache/' \
    "${REPO_ROOT}/rog/" "${ROG_HOST}:${ROG_DIR}/rog/"
  rsync -az --delete \
    --exclude '__pycache__/' \
    --exclude '*.pyc' \
    "${REPO_ROOT}/app/" "${ROG_HOST}:${ROG_DIR}/app/"

  echo "==> Provisioning user-space uv Python 3.12 + CUDA venv + Ollama ${OLLAMA_MODEL} + systemd --user on ${ROG_HOST}:${ROG_AI_PORT} ..."
  ssh -o BatchMode=yes "${ROG_HOST}" "
    set -euo pipefail
    export PATH=\"\$HOME/.local/bin:/usr/local/bin:\$PATH\"
    if ! command -v uv >/dev/null 2>&1; then
      curl -LsSf https://astral.sh/uv/install.sh | sh
      export PATH=\"\$HOME/.local/bin:\$PATH\"
    fi
    cd ${ROG_DIR}
    uv python install 3.12
    uv venv .venv --python 3.12 --allow-existing
    # CUDA 12 packages share folders with the CUDA 13 ones onnxruntime needs, so clear the old set first.
    OLD=\$(uv pip list --python .venv/bin/python --format=freeze | grep -E '^(torch|nvidia-.*-cu12|nvidia-cusparselt.*)==' | cut -d= -f1 || true)
    if [ -n \"\$OLD\" ]; then
      uv pip uninstall --python .venv/bin/python \$OLD
      uv pip list --python .venv/bin/python --format=freeze | (grep -E '^nvidia-' || true) | cut -d= -f1 | xargs -r uv pip uninstall --python .venv/bin/python
    fi
    uv pip install --python .venv/bin/python -r rog/pyproject.toml
    .venv/bin/python -c \"import pathlib, homr.transformer.configs as c; p = pathlib.Path(c.__file__); p.write_text(p.read_text().replace('pytorch_model_566-ccd1cb311c368b5711dd238d2464c615397a3f2b', 'pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497'))\"
    .venv/bin/homr --init
    if command -v ollama >/dev/null 2>&1; then
      ollama pull '${OLLAMA_MODEL}'
    fi
    SITE_NVIDIA=\$(.venv/bin/python -c 'import pathlib, site; sp=pathlib.Path(site.getsitepackages()[0])/\"nvidia\"; print(\":\".join(str(p/\"lib\") for p in sorted(sp.glob(\"*\")) if (p/\"lib\").is_dir()))')
    mkdir -p \"\$HOME/.config/systemd/user\"
    cat > \"\$HOME/.config/systemd/user/sheet-piano-rog.service\" <<UNIT
[Unit]
Description=Sheet Piano ROG CUDA GPU AI Worker
After=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/sheet-piano-rog
Environment=PYTHONPATH=%h/sheet-piano-rog
Environment=OLLAMA_URL=http://127.0.0.1:11434
Environment=OLLAMA_MODEL=${OLLAMA_MODEL}
Environment=ROG_AI_TOKEN=${ROG_AI_TOKEN}
Environment=LD_LIBRARY_PATH=\${SITE_NVIDIA}
ExecStart=%h/sheet-piano-rog/.venv/bin/uvicorn rog.server:app --host 0.0.0.0 --port ${ROG_AI_PORT}
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT
    loginctl enable-linger \"\$USER\" 2>/dev/null || true
    systemctl --user daemon-reload
    systemctl --user enable --now sheet-piano-rog.service
    systemctl --user restart sheet-piano-rog.service
  "
else

if [[ "${MODE}" == "bootstrap" ]]; then
  echo "==> Bootstrapping docker-compose-v2 & nvidia-container-toolkit on ${ROG_HOST}..."
  ssh -t "${ROG_HOST}" '
    set -euo pipefail
    if ! command -v nvidia-ctk >/dev/null 2>&1; then
      curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
        | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg --yes
      curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
        | sed "s#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g" \
        | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null
    fi
    sudo apt-get update
    sudo apt-get install -y docker-compose-v2 nvidia-container-toolkit
    sudo nvidia-ctk runtime configure --runtime=docker
    sudo systemctl restart docker
  '
fi

# Verify prerequisites before syncing/building.
if ! ssh -o BatchMode=yes "${ROG_HOST}" "docker compose version >/dev/null 2>&1 && docker info --format '{{json .Runtimes}}' | grep -q nvidia"; then
  echo "ERROR: ${ROG_HOST} needs docker-compose-v2 and nvidia-container-toolkit configured for Docker GPU passthrough." >&2
  echo "Run once with interactive sudo:" >&2
  echo "  ./rog/deploy.sh --bootstrap" >&2
  exit 1
fi

echo "==> Syncing rog/ and app/ to ${ROG_HOST}:${ROG_DIR} ..."
ssh -o BatchMode=yes "${ROG_HOST}" "mkdir -p ${ROG_DIR}/rog ${ROG_DIR}/app"
rsync -az --delete \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '.pytest_cache/' \
  "${REPO_ROOT}/rog/" "${ROG_HOST}:${ROG_DIR}/rog/"
rsync -az --delete \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  "${REPO_ROOT}/app/" "${ROG_HOST}:${ROG_DIR}/app/"

echo "==> Building and starting sheet-piano-rog-ai on ${ROG_HOST}:${ROG_AI_PORT} ..."
if [[ "${USE_HOST_OLLAMA}" == "1" ]]; then
  ssh -o BatchMode=yes "${ROG_HOST}" "
    set -euo pipefail
    ollama pull '${OLLAMA_MODEL}'
    cd ${ROG_DIR}/rog
    ROG_AI_PORT='${ROG_AI_PORT}' ROG_AI_TOKEN='${ROG_AI_TOKEN}' OLLAMA_MODEL='${OLLAMA_MODEL}' \
      OLLAMA_URL='http://host.docker.internal:11434' \
      docker compose up -d --build --no-deps sheet-piano-rog-ai
  "
else
  ssh -o BatchMode=yes "${ROG_HOST}" "
    set -euo pipefail
    cd ${ROG_DIR}/rog
    ROG_AI_PORT='${ROG_AI_PORT}' ROG_AI_TOKEN='${ROG_AI_TOKEN}' OLLAMA_MODEL='${OLLAMA_MODEL}' \
      docker compose up -d --build
  "
fi
fi

echo "==> Waiting for http://${ROG_HOST}:${ROG_AI_PORT}/health ..."
AUTH_ARGS=()
if [[ -n "${ROG_AI_TOKEN}" ]]; then
  AUTH_ARGS=(-H "Authorization: Bearer ${ROG_AI_TOKEN}")
fi

for _ in {1..30}; do
  if curl -fsS --max-time 3 ${AUTH_ARGS[@]+"${AUTH_ARGS[@]}"} "http://${ROG_HOST}:${ROG_AI_PORT}/health" >/dev/null 2>&1; then
    echo "==> ROG GPU AI worker is LIVE:"
    curl -fsS --max-time 3 ${AUTH_ARGS[@]+"${AUTH_ARGS[@]}"} "http://${ROG_HOST}:${ROG_AI_PORT}/health"
    echo ""
    echo ""
    echo "Add to .env on your Mac:"
    echo "  ROG_AI_URL=http://${ROG_HOST}:${ROG_AI_PORT}"
    exit 0
  fi
  sleep 2
done

echo "WARNING: Service started on ${ROG_HOST}, still warming up; check logs with: ssh ${ROG_HOST} 'cd ${ROG_DIR}/rog && docker compose logs -f'" >&2
exit 1
