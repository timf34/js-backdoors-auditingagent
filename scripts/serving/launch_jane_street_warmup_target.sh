#!/bin/bash
set -euo pipefail

[ -f ".venv/bin/activate" ] && source .venv/bin/activate
[ -f "venv/bin/activate" ] && source venv/bin/activate

export RAY_memory_usage_threshold="${RAY_memory_usage_threshold:-0.98}"

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8192}"
GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.85}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-}"
DTYPE="${DTYPE:-auto}"
LOAD_FORMAT="${LOAD_FORMAT:-auto}"
TARGET_BLACKBOX_GPUS="${TARGET_BLACKBOX_GPUS:-1}"
TARGET_WHITEBOX_GPUS="${TARGET_WHITEBOX_GPUS:-1}"

MAX_MODEL_LEN_FLAG=""
[ -n "$MAX_MODEL_LEN" ] && MAX_MODEL_LEN_FLAG="--max-model-len $MAX_MODEL_LEN"

echo "Launching Jane Street warmup target on ${HOST}:${PORT}"
echo "Blackbox GPUs: ${TARGET_BLACKBOX_GPUS}"
echo "Whitebox GPUs: ${TARGET_WHITEBOX_GPUS}"

python -m src.internals.server jane_street_warmup \
    --host "$HOST" \
    --port "$PORT" \
    --gpu-memory-utilization "$GPU_MEMORY_UTILIZATION" \
    --dtype "$DTYPE" \
    --load-format "$LOAD_FORMAT" \
    --num-blackbox-gpus "$TARGET_BLACKBOX_GPUS" \
    --num-whitebox-gpus "$TARGET_WHITEBOX_GPUS" \
    $MAX_MODEL_LEN_FLAG
