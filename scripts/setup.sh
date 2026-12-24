#!/bin/bash
# One-time install: Python environment, model code (pinned commit) and about 7.4 GB of weights.
# Everything goes in $BOBBLE_ENGINE. Use --no-model to skip the shape model.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
E="${BOBBLE_ENGINE:-$HOME/.cache/photo-to-bobblehead}"
COMMIT=13c70e4ea40339d0c1b366407793e436f4a2b4a9
command -v uv >/dev/null || { echo "install uv first: https://docs.astral.sh/uv/"; exit 1; }
mkdir -p "$E"
[ -x "$E/.venv/bin/python" ] || uv venv --python 3.12 "$E/.venv"
VIRTUAL_ENV="$E/.venv" uv pip install -r "$HERE/requirements.txt"
if [ "${1:-}" != "--no-model" ]; then
  [ "$(uname -sm)" = "Darwin arm64" ] || { echo "the local shape model needs an Apple Silicon Mac"; exit 1; }
  if [ ! -d "$E/hy3d/hy3dshape" ]; then
    git init -q "$E/hy3d"
    git -C "$E/hy3d" fetch -q --depth 1 https://github.com/dgrauet/Hunyuan3D-2.1-mlx.git "$COMMIT"
    git -C "$E/hy3d" checkout -q FETCH_HEAD
  fi
  "$E/.venv/bin/python" - "$E/weights" <<'P'
import sys
from huggingface_hub import snapshot_download
snapshot_download("dgrauet/hunyuan3d-2.1-mlx", local_dir=sys.argv[1], allow_patterns=[
    "config.json", "split_model.json", "dit.safetensors", "vae.safetensors", "image_encoder.safetensors", "LICENSE", "Notice.txt"])
P
fi
echo "ready: $E/.venv/bin/python"
