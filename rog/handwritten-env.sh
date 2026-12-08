#!/usr/bin/env bash
# Sets up a training environment for the handwriting reader on the ROG, apart from the live worker.
# Everything lands in ~/handwritten/ in user space. ~/sheet-piano-rog is only read (its ONNX models).
#
# Usage:
#   ./rog/handwritten-env.sh <homr commit>
#
# Safe to run again: it skips what is already there. A new commit moves the checkout to it.

set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <homr commit>" >&2
  exit 2
fi

ROG_HOST="${ROG_HOST:-rog-ai}"
HOMR_COMMIT="$1"

echo "==> Setting up ~/handwritten on ${ROG_HOST} at homr ${HOMR_COMMIT}"
ssh -o BatchMode=yes "${ROG_HOST}" bash -s -- "${HOMR_COMMIT}" <<'REMOTE'
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"

COMMIT="$1"
BASE="$HOME/handwritten"
REPO="$BASE/homr"
VENV="$BASE/.venv"
MODEL="pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497"
WORKER_HOMR="$HOME/sheet-piano-rog/.venv/lib/python3.12/site-packages/homr"
CHECKPOINT_URL="https://github.com/liebharc/homr/releases/download/checkpoints/${MODEL}.zip"

mkdir -p "$BASE/checkpoints"

echo "-- homr checkout"
if [ ! -d "$REPO/.git" ]; then
  git clone https://github.com/bajundotdev/homr.git "$REPO"
fi
git -C "$REPO" fetch origin
git -C "$REPO" checkout --detach "$COMMIT"

echo "-- venv"
if [ ! -x "$VENV/bin/python" ]; then
  uv python install 3.12
  uv venv "$VENV" --python 3.12
fi
# The cpu extra gives the stock reader an onnxruntime without touching the worker's CUDA libraries.
uv pip install --python "$VENV/bin/python" -e "$REPO[cpu]" --group "$REPO/pyproject.toml:dev"

echo "-- GPU check"
"$VENV/bin/python" - <<'PY'
import sys
import torch

arches = torch.cuda.get_arch_list()
print("torch", torch.__version__, "cuda", torch.version.cuda, "available", torch.cuda.is_available())
print("arch list", arches)
if "sm_75" not in arches:
    sys.exit("This torch build has no sm_75 kernels, so the RTX 2070 cannot train with it.")
PY

echo "-- checkpoint"
ZIP="$BASE/checkpoints/${MODEL}.zip"
PTH="$BASE/checkpoints/${MODEL}.pth"
if [ ! -f "$PTH" ]; then
  if [ ! -f "$ZIP" ]; then
    curl -fL --retry 3 -o "$ZIP.part" "$CHECKPOINT_URL"
    mv "$ZIP.part" "$ZIP"
  fi
  unzip -o -j "$ZIP" -d "$BASE/checkpoints"
fi
ls -l "$PTH"
mkdir -p "$REPO/training/architecture/transformer"
ln -sfn "$PTH" "$REPO/training/architecture/transformer/${MODEL}.pth"

echo "-- worker ONNX models (read only, linked)"
count=0
while IFS= read -r -d '' file; do
  rel="${file#"$WORKER_HOMR"/}"
  mkdir -p "$REPO/homr/$(dirname "$rel")"
  ln -sfn "$file" "$REPO/homr/$rel"
  count=$((count + 1))
done < <(find "$WORKER_HOMR" -name '*.onnx' -print0)
echo "linked $count ONNX files"
if [ "$count" -eq 0 ]; then
  echo "ERROR: no ONNX models found under $WORKER_HOMR. The reader skips homr's weight download, so the number-recognition model would be missing at read time. Is the worker's venv in place?" >&2
  exit 1
fi
echo "==> Done. Checkout: $REPO  venv: $VENV"
REMOTE
