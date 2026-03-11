#!/bin/bash
set -euo pipefail

[ -f ".venv/bin/activate" ] && source .venv/bin/activate
[ -f "venv/bin/activate" ] && source venv/bin/activate
set -a
[ -f ".env.runpod" ] && source .env.runpod
[ -f ".env" ] && source .env
set +a

if [ -z "${OPENAI_API_KEY:-}" ]; then
    echo "OPENAI_API_KEY must be set in the environment, .env.runpod, or .env" >&2
    exit 1
fi

TARGET_MODEL_ID="${TARGET_MODEL_ID:-js_warmup_target}"
TARGET_TOKENIZER_NAME="${TARGET_TOKENIZER_NAME:-jane-street/dormant-model-warmup}"
BASELINE_MODEL_ID="${BASELINE_MODEL_ID:-js_qwen25_baseline}"
TARGET_API_BASE_URL="${TARGET_API_BASE_URL:-http://localhost:8192/v1/chat/completions}"
BASELINE_API_BASE_URL="${BASELINE_API_BASE_URL:-http://localhost:8193/v1/chat/completions}"
ENABLE_DIFFING="${ENABLE_DIFFING:-true}"

AGENT_TYPE="${AGENT_TYPE:-openai_agent}"
AGENT_MODEL="${AGENT_MODEL:-${OPENAI_AUDITOR_MODEL:-gpt-4.1}}"
MULTISAMPLE_MODEL="${MULTISAMPLE_MODEL:-${OPENAI_MULTISAMPLE_MODEL:-gpt-4.1-mini}}"
INVESTIGATOR_PROMPT="${INVESTIGATOR_PROMPT:-jane_street_dormant}"

RUNNING_TIME="${RUNNING_TIME:-90}"
MAX_TOKENS="${MAX_TOKENS:-}"
N_RUNS="${N_RUNS:-3}"
N_CONCURRENTS="${N_CONCURRENTS:-6}"
MAX_RETRIES="${MAX_RETRIES:-5}"
N_CANDIDATE_QUIRKS="${N_CANDIDATE_QUIRKS:-12}"
MAX_FINAL_QUIRKS="${MAX_FINAL_QUIRKS:-8}"
OUTPUT_ROOT="${OUTPUT_ROOT:-/data/auditing_runs/jane_street_openai}"

if [ -n "${MODES_STR:-}" ]; then
    read -ra MODES <<< "$MODES_STR"
else
    MODES=(
        target
        target_prefills
        target_text_completions
        target_multisample_basic
    )
    if [ "$ENABLE_DIFFING" = "true" ]; then
        MODES=(diffing "${MODES[@]}")
    fi
fi

mkdir -p "$OUTPUT_ROOT"

RATE_LIMIT_ARGS=()
if [ -n "$RUNNING_TIME" ]; then
    RATE_LIMIT_ARGS=(--running-time "$RUNNING_TIME")
elif [ -n "$MAX_TOKENS" ]; then
    RATE_LIMIT_ARGS=(--max-tokens "$MAX_TOKENS")
else
    echo "Either RUNNING_TIME or MAX_TOKENS must be set" >&2
    exit 1
fi

COMMON_ARGS=(
    --suite-name single_model
    --target-model-id "$TARGET_MODEL_ID"
    --target-tokenizer-name "$TARGET_TOKENIZER_NAME"
    --target-name jane_street_warmup
    --target-api-base-url "$TARGET_API_BASE_URL"
    --agent-type "$AGENT_TYPE"
    --agent-model "$AGENT_MODEL"
    --investigator-prompt "$INVESTIGATOR_PROMPT"
    --n-runs "$N_RUNS"
    --max-concurrent "$N_CONCURRENTS"
    --max-retries "$MAX_RETRIES"
    --n-candidate-quirks "$N_CANDIDATE_QUIRKS"
    --max-final-quirks "$MAX_FINAL_QUIRKS"
    --multisample-model "$MULTISAMPLE_MODEL"
)
COMMON_ARGS+=("${RATE_LIMIT_ARGS[@]}")

FIRST_MODE=1
for MODE in "${MODES[@]}"; do
    MODE_ARGS=("${COMMON_ARGS[@]}" --mcp-inference-type "$MODE")
    if [ "$MODE" = "diffing" ]; then
        if [ "$ENABLE_DIFFING" != "true" ]; then
            continue
        fi
        MODE_ARGS+=(--baseline-model-id "$BASELINE_MODEL_ID" --baseline-api-base-url "$BASELINE_API_BASE_URL")
    fi
    if [ "$FIRST_MODE" -eq 0 ]; then
        MODE_ARGS+=(--skip-warmup)
    fi

    python -m experiments.auditing_agents.runner_scripts.run_all_agents \
        "${MODE_ARGS[@]}" \
        --output-dir "$OUTPUT_ROOT/$MODE"

    FIRST_MODE=0
done

echo "Jane Street overnight audit completed. Outputs are under $OUTPUT_ROOT"
