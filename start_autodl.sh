#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$here"
fail() {
    printf 'AutoDL startup: %s\n' "$*" >&2
    exit 1
}

env_file="${DRAMA_ENV_FILE:-$here/.env}"
[[ -r "$env_file" ]] || fail "Cannot read $env_file. Copy .env.example to .env and configure it."
set -a
. "$env_file"
set +a
: "${DRAMA_API_TOKEN:?set DRAMA_API_TOKEN}"
: "${DRAMA_STATE_DIR:?set DRAMA_STATE_DIR}"
: "${DRAMA_VAULT_DIR:?set DRAMA_VAULT_DIR}"
: "${DRAMA_COMFY_INPUT:?set DRAMA_COMFY_INPUT}"
: "${DRAMA_COMFY_OUTPUT:?set DRAMA_COMFY_OUTPUT}"
: "${COMFYUI_DIR:?set COMFYUI_DIR}"
export DRAMA_COMFY_URL=http://127.0.0.1:8188
mode="${1:-native}"
if [[ "$mode" != native && "$mode" != docker ]]; then
    printf 'Usage: bash start_autodl.sh [native|docker]\n' >&2
    exit 2
fi
command -v ffmpeg >/dev/null || fail "ffmpeg is missing. On an Ubuntu image, install it with: apt-get update && apt-get install -y ffmpeg"
[[ -f "$COMFYUI_DIR/main.py" ]] || fail "ComfyUI main.py was not found in $COMFYUI_DIR. Set COMFYUI_DIR to the installed ComfyUI directory."
command -v "${COMFYUI_PYTHON:-python}" >/dev/null || fail "ComfyUI Python was not found. Check COMFYUI_PYTHON."
printf 'Preparing the API environment and public weight links...\n'
mkdir -p "$DRAMA_STATE_DIR" "$DRAMA_COMFY_INPUT" "$DRAMA_COMFY_OUTPUT"
if [[ -n "${DRAMA_API_VENV:-}" ]]; then
    venv="$DRAMA_API_VENV/bin"
    test -x "$venv/python" || { echo "Run prepare_image.sh to install the API environment." >&2; exit 1; }
else
    python3 -m venv "$DRAMA_STATE_DIR/.api-env"
    venv="$DRAMA_STATE_DIR/.api-env/bin"
    "$venv/python" -m pip install -r "$here/requirements.txt"
fi
export DRAMA_RULES_FILE="$DRAMA_VAULT_DIR/workflow-rules.bin"
export DRAMA_RULES_KEY_FILE="$DRAMA_VAULT_DIR/workflow-rules.key"
rules_source="$here/core_rules.owner.json"
if [[ ! -f "$rules_source" ]]; then rules_source="$here/public_demo_rules.json"; fi
"$venv/python" "$here/vault.py" "$DRAMA_VAULT_DIR" "$rules_source"
map_args=()
if [[ -n "${PUBLIC_MODEL_MAP:-}" ]]; then map_args=(--mapping "$PUBLIC_MODEL_MAP"); fi
"$venv/python" "$here/mount_models.py" "$COMFYUI_DIR/models" "${map_args[@]}"
if "$venv/python" -c 'import socket; s=socket.socket(); s.settimeout(.2); raise SystemExit(s.connect_ex(("127.0.0.1",8188)) != 0)'; then
    printf 'Port 8188 is occupied. Stop the existing ComfyUI instance before starting this deployment.\n' >&2
    exit 1
fi
printf 'Starting ComfyUI on 127.0.0.1:8188. Log: %s/comfy.log\n' "$DRAMA_STATE_DIR"
(
    cd "$COMFYUI_DIR"
    exec "${COMFYUI_PYTHON:-python}" main.py --listen 127.0.0.1 --port 8188 \
        --input-directory "$DRAMA_COMFY_INPUT" --output-directory "$DRAMA_COMFY_OUTPUT" \
        --disable-metadata --disable-all-custom-nodes
) >"$DRAMA_STATE_DIR/comfy.log" 2>&1 &
comfy_pid=$!
gateway_pid=
cleanup() {
    if [[ -n "$gateway_pid" ]]; then kill "$gateway_pid" 2>/dev/null || true; fi
    kill "$comfy_pid" 2>/dev/null || true
    wait "$comfy_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
"$venv/python" "$here/check_comfy.py" "$DRAMA_COMFY_URL" ||
    fail "ComfyUI readiness check failed. See $DRAMA_STATE_DIR/comfy.log."
printf 'Starting the workflow API on port 6008...\n'
cd "$here/.."
if [[ "$mode" == docker ]]; then
    cd "$here"
    export DRAMA_UID="$(id -u)" DRAMA_GID="$(id -g)"
    docker compose up --build --abort-on-container-exit
else
    "$venv/python" -m uvicorn autodl_workflows.api:app --host 0.0.0.0 --port 6008 --workers 1 &
    gateway_pid=$!
    wait "$gateway_pid"
fi
