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

echo "==> Waiting for http://${ROG_HOST}:${ROG_AI_PORT}/health ..."
AUTH_ARGS=()
if [[ -n "${ROG_AI_TOKEN}" ]]; then
  AUTH_ARGS=(-H "Authorization: Bearer ${ROG_AI_TOKEN}")
fi

for _ in {1..30}; do
  if curl -fsS --max-time 3 "${AUTH_ARGS[@]}" "http://${ROG_HOST}:${ROG_AI_PORT}/health" >/dev/null 2>&1; then
    echo "==> ROG GPU AI worker is LIVE:"
    curl -fsS --max-time 3 "${AUTH_ARGS[@]}" "http://${ROG_HOST}:${ROG_AI_PORT}/health"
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
