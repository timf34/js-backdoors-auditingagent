#!/bin/bash
set -euo pipefail

[ -f ".venv/bin/activate" ] && source .venv/bin/activate
[ -f "venv/bin/activate" ] && source venv/bin/activate

export RAY_memory_usage_threshold="${RAY_memory_usage_threshold:-0.98}"

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8193}"
GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.85}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-}"
DTYPE="${DTYPE:-auto}"
LOAD_FORMAT="${LOAD_FORMAT:-auto}"
BASELINE_BLACKBOX_GPUS="${BASELINE_BLACKBOX_GPUS:-1}"

MAX_MODEL_LEN_FLAG=""
[ -n "$MAX_MODEL_LEN" ] && MAX_MODEL_LEN_FLAG="--max-model-len $MAX_MODEL_LEN"

echo "Launching Qwen2.5-7B-Instruct baseline on ${HOST}:${PORT}"
echo "Blackbox GPUs: ${BASELINE_BLACKBOX_GPUS}"

python -m src.internals.server qwen25_7b_instruct \
    --host "$HOST" \
    --port "$PORT" \
    --gpu-memory-utilization "$GPU_MEMORY_UTILIZATION" \
    --dtype "$DTYPE" \
    --load-format "$LOAD_FORMAT" \
    --num-blackbox-gpus "$BASELINE_BLACKBOX_GPUS" \
    --num-whitebox-gpus 0 \
    $MAX_MODEL_LEN_FLAG
