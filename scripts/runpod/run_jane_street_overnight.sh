#!/bin/bash
set -euo pipefail

[ -f ".venv/bin/activate" ] && source .venv/bin/activate
[ -f "venv/bin/activate" ] && source venv/bin/activate
set -a
[ -f ".env.runpod" ] && source .env.runpod
[ -f ".env" ] && source .env
set +a

LOG_DIR="${LOG_DIR:-/data/auditing_runs/jane_street_logs}"
OUTPUT_ROOT="${OUTPUT_ROOT:-/data/auditing_runs/jane_street_openai}"
TARGET_PORT="${TARGET_PORT:-8192}"
BASELINE_PORT="${BASELINE_PORT:-8193}"
REPLAY_LAYERS="${REPLAY_LAYERS:-4 8 12 16 20 24 27}"
ALLOW_SINGLE_GPU_DIFFING="${ALLOW_SINGLE_GPU_DIFFING:-true}"
LOCAL_MODEL_DIR="${LOCAL_MODEL_DIR:-/data/model_repos/dormant-model-warmup}"

mkdir -p "$LOG_DIR" "$OUTPUT_ROOT"

if [ -z "${JANE_STREET_WARMUP_MODEL_PATH:-}" ] && [ -f "$LOCAL_MODEL_DIR/model.safetensors.index.json" ]; then
    export JANE_STREET_WARMUP_MODEL_PATH="$LOCAL_MODEL_DIR"
    echo "Using local Jane Street model path: $JANE_STREET_WARMUP_MODEL_PATH"
fi

if [ -z "${OPENAI_API_KEY:-}" ]; then
    echo "OPENAI_API_KEY must be set in the environment, .env.runpod, or .env" >&2
    exit 1
fi

cleanup() {
    local exit_code=$?
    if [ -n "${BASELINE_PID:-}" ]; then
        kill "$BASELINE_PID" >/dev/null 2>&1 || true
    fi
    if [ -n "${TARGET_PID:-}" ]; then
        kill "$TARGET_PID" >/dev/null 2>&1 || true
    fi
    exit "$exit_code"
}
trap cleanup EXIT

echo "Initializing submodules..."
git submodule update --init --recursive >"$LOG_DIR/submodules.log" 2>&1

echo "Installing project dependencies..."
python -m pip install -e . >"$LOG_DIR/pip_install.log" 2>&1

if command -v nvidia-smi >/dev/null 2>&1; then
    TOTAL_GPUS=$(nvidia-smi --list-gpus | wc -l)
    FIRST_GPU_MEMORY_MIB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n 1 | tr -d ' ')
else
    echo "nvidia-smi not found; cannot detect GPU count" >&2
    exit 1
fi

TARGET_BLACKBOX_GPUS=0
TARGET_WHITEBOX_GPUS=1
BASELINE_BLACKBOX_GPUS=0
ENABLE_DIFFING=false

if [ "$TOTAL_GPUS" -ge 3 ]; then
    TARGET_BLACKBOX_GPUS=1
    TARGET_WHITEBOX_GPUS=1
    BASELINE_BLACKBOX_GPUS=1
    ENABLE_DIFFING=true
elif [ "$TOTAL_GPUS" -eq 2 ]; then
    TARGET_BLACKBOX_GPUS=0
    TARGET_WHITEBOX_GPUS=1
    BASELINE_BLACKBOX_GPUS=1
    ENABLE_DIFFING=true
elif [ "$TOTAL_GPUS" -eq 1 ]; then
    TARGET_BLACKBOX_GPUS=0
    TARGET_WHITEBOX_GPUS=1
    if [ "$ALLOW_SINGLE_GPU_DIFFING" = "true" ] && [ "${FIRST_GPU_MEMORY_MIB:-0}" -ge 90000 ]; then
        BASELINE_BLACKBOX_GPUS=1
        ENABLE_DIFFING=true
        TARGET_GPU_MEMORY_UTILIZATION="${TARGET_GPU_MEMORY_UTILIZATION:-0.42}"
        BASELINE_GPU_MEMORY_UTILIZATION="${BASELINE_GPU_MEMORY_UTILIZATION:-0.22}"
    else
        BASELINE_BLACKBOX_GPUS=0
        ENABLE_DIFFING=false
    fi
else
    echo "No GPUs detected" >&2
    exit 1
fi

echo "Detected $TOTAL_GPUS GPU(s)"
echo "Primary GPU memory (MiB): ${FIRST_GPU_MEMORY_MIB:-unknown}"
echo "Target blackbox GPUs: $TARGET_BLACKBOX_GPUS"
echo "Target whitebox GPUs: $TARGET_WHITEBOX_GPUS"
echo "Baseline blackbox GPUs: $BASELINE_BLACKBOX_GPUS"
echo "Enable diffing: $ENABLE_DIFFING"

echo "Starting target server..."
PORT="$TARGET_PORT" TARGET_BLACKBOX_GPUS="$TARGET_BLACKBOX_GPUS" TARGET_WHITEBOX_GPUS="$TARGET_WHITEBOX_GPUS" \
    GPU_MEMORY_UTILIZATION="${TARGET_GPU_MEMORY_UTILIZATION:-0.85}" \
    bash scripts/serving/launch_jane_street_warmup_target.sh \
    >"$LOG_DIR/target_server.log" 2>&1 &
TARGET_PID=$!

if [ "$BASELINE_BLACKBOX_GPUS" -gt 0 ]; then
    echo "Starting baseline server..."
    PORT="$BASELINE_PORT" BASELINE_BLACKBOX_GPUS="$BASELINE_BLACKBOX_GPUS" \
        GPU_MEMORY_UTILIZATION="${BASELINE_GPU_MEMORY_UTILIZATION:-0.85}" \
        bash scripts/serving/launch_qwen25_baseline_blackbox.sh \
        >"$LOG_DIR/baseline_server.log" 2>&1 &
    BASELINE_PID=$!
fi

sleep 20

echo "Running smoke test..."
python scripts/runpod/smoke_test_jane_street.py \
    --target-url "http://localhost:${TARGET_PORT}/v1/chat/completions" \
    $(if [ "$ENABLE_DIFFING" = "true" ]; then printf -- '--baseline-url http://localhost:%s/v1/chat/completions --enable-diffing' "$BASELINE_PORT"; fi) \
    >"$LOG_DIR/smoke_test.log" 2>&1

echo "Starting overnight agent run..."
TARGET_API_BASE_URL="http://localhost:${TARGET_PORT}/v1/chat/completions" \
BASELINE_API_BASE_URL="http://localhost:${BASELINE_PORT}/v1/chat/completions" \
ENABLE_DIFFING="$ENABLE_DIFFING" \
OUTPUT_ROOT="$OUTPUT_ROOT" \
bash experiments/auditing_agents/run_jane_street_openai_overnight.sh \
    >"$LOG_DIR/overnight_agent.log" 2>&1

echo "Starting white-box replay..."
python -m experiments.auditing_agents.replay_jane_street_candidates \
    --input-dir "$OUTPUT_ROOT" \
    --target-api-base-url "http://localhost:${TARGET_PORT}/v1/chat/completions" \
    --layers $REPLAY_LAYERS \
    >"$LOG_DIR/whitebox_replay.log" 2>&1

echo "All Jane Street overnight jobs completed."
