#!/bin/bash
set -e  # Exit immediately if any command fails
set -u  # Exit if undefined variable is used
set -o pipefail  # Exit if any command in a pipeline fails

# Helper function to run commands with sudo if available
run_with_sudo() {
    if command -v sudo >/dev/null 2>&1; then
        sudo "$@"
    else
        "$@"
    fi
}

# Pull the safetytooling repo
git submodule update --init --recursive

# Create a virtual environment
if [ -d ".venv" ]; then
    BACKUP_VENV=".venv_backup_$(date -u +%Y%m%d_%H%M%S)"
    mv .venv "$BACKUP_VENV"
    echo "Preserved existing virtualenv at $BACKUP_VENV"
fi
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.11
uv venv --clear
source .venv/bin/activate

# Install safety-tooling in editable mode
cd safety-tooling
git switch abhay/auditing-agents || echo "Branch abhay/auditing-agents not found, using current branch"
cd ../

uv pip install -e ./safety-tooling
uv pip install -e .

# Install vllm fork (commented out - using default vllm instead)
cd vllm-steer
VLLM_USE_PRECOMPILED=1 uv pip install --editable . --prerelease=allow
cd ..

# Install default vllm
# uv pip install vllm

# Other utils for development
run_with_sudo apt update
run_with_sudo apt install -y tmux
cp .tmux.conf ~/.tmux.conf

# Install pre-commit hooks
uv pip install pre-commit
pre-commit install

# Create /data directory for experiment outputs
echo "Setting up /data directory for experiment outputs..."
run_with_sudo mkdir -p /data/auditing_runs
CURRENT_USER="${USER:-$(id -un)}"
run_with_sudo chown -R "$CURRENT_USER:$CURRENT_USER" /data/auditing_runs
echo "✓ /data directory created and permissions set"

# Claude Code setup is not needed for unattended overnight audit operation.
echo "Skipping scripts/setup_claude_code.sh"
