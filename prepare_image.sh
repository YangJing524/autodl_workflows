#!/usr/bin/env bash
set -Eeuo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
: "${COMFYUI_DIR:=/root/ComfyUI}"
: "${COMFYUI_PYTHON:=python}"
: "${DRAMA_API_VENV:=/root/.short-drama-api-env}"
case "$COMFYUI_DIR:$DRAMA_API_VENV" in
    *'/root/autodl-tmp'*) echo 'Keep ComfyUI and the API environment on the image system disk.' >&2; exit 1 ;;
esac
test -f "$COMFYUI_DIR/main.py" || { echo "Set COMFYUI_DIR to the installed ComfyUI directory." >&2; exit 1; }
"$COMFYUI_PYTHON" -c 'import torch; print("PyTorch", torch.__version__)'
command -v ffmpeg >/dev/null || {
    echo 'ffmpeg is missing. On Ubuntu, run: apt-get update && apt-get install -y ffmpeg' >&2
    exit 1
}
python3 -m venv "$DRAMA_API_VENV"
"$DRAMA_API_VENV/bin/python" -m pip install -r "$here/requirements.txt"
"$DRAMA_API_VENV/bin/python" "$here/review_smoke.py"
