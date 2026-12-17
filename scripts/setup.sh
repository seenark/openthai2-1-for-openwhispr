#!/usr/bin/env bash
# Create the Python venv, install PyTorch + NeMo + server deps, download the OpenThai model.
# Safe to re-run: uv and hf skip what is already present.
set -euo pipefail
cd "$(dirname "$0")/.."

: "${OPENTHAI_REPO:?set by mise.toml [env]}"
: "${OPENTHAI_REVISION:?set by mise.toml [env]}"
: "${NEMO_COMMIT:?set by mise.toml [env]}"
: "${TORCH_VERSION:?set by mise.toml [env]}"

[ -d .venv ] || uv venv .venv --python 3.12
export VIRTUAL_ENV="$PWD/.venv"
export PATH="$VIRTUAL_ENV/bin:$PATH"

# Default PyPI wheel on macOS arm64 ships MPS support (no CUDA index needed).
uv pip install "torch==${TORCH_VERSION}"
uv pip install Cython packaging
uv pip install "nemo-toolkit[asr] @ git+https://github.com/NVIDIA-NeMo/Speech.git@${NEMO_COMMIT}"
uv pip install fastapi uvicorn python-multipart websockets

# Only the raw .nemo and the server code; the repo also holds ~7.5 GB of other model files.
hf download "$OPENTHAI_REPO" \
  --include 'openthai2.0-asr-streaming_raw.nemo' --include 'serve/**' \
  --revision "$OPENTHAI_REVISION" --local-dir openthai
