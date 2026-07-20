#!/usr/bin/env bash
# install.sh — one-shot bootstrap for memory-mcp.
#
# What it does:
#   1. Creates a Python venv at $MEMORY_VENV_DIR (default: ~/.venvs/memory-mcp).
#   2. Installs runtime deps: mcp[cli], graphifyy.
#   3. Creates ~/.config/memory-mcp/memory-mcp.env from the template if missing.
#   4. Prints next steps (start the server, add cron, etc.).
#
# Idempotent — safe to re-run.

set -eu

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${MEMORY_VENV_DIR:-$HOME/.venvs/memory-mcp}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/memory-mcp"
CONFIG_FILE="$CONFIG_DIR/memory-mcp.env"

echo ">>> memory-mcp installer"
echo "    repo:    $REPO_DIR"
echo "    venv:    $VENV_DIR"
echo "    config:  $CONFIG_FILE"

# 1. Python check
if ! command -v python3 >/dev/null; then
    echo "!!! python3 not found. Install Python 3.10+ first." >&2
    exit 1
fi
PY_MAJOR=$(python3 -c "import sys; print(sys.version_info.major)")
PY_MINOR=$(python3 -c "import sys; print(sys.version_info.minor)")
if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" = "3" ] && [ "$PY_MINOR" -lt 10 ]; }; then
    echo "!!! Python 3.10+ required (found ${PY_MAJOR}.${PY_MINOR})." >&2
    exit 1
fi

# 2. Venv
if [ ! -d "$VENV_DIR" ]; then
    echo ">>> creating venv at $VENV_DIR"
    python3 -m venv "$VENV_DIR"
fi
# shellcheck disable=SC1091
. "$VENV_DIR/bin/activate"

# 3. Deps
echo ">>> installing runtime dependencies"
pip install --upgrade pip >/dev/null
pip install "mcp[cli]>=1.20" "graphifyy>=0.9.17"
graphify install >/dev/null 2>&1 || true   # sync graphify skill (optional)

# 4. Config
if [ ! -f "$CONFIG_FILE" ]; then
    mkdir -p "$CONFIG_DIR"
    cp "$REPO_DIR/config/memory-mcp.env.example" "$CONFIG_FILE"
    # Point config at this venv by default so `memory-mcp.sh start` just works.
    sed -i "s|MEMORY_VENV_ACTIVATE=\"\"|MEMORY_VENV_ACTIVATE=\"$VENV_DIR/bin/activate\"|" "$CONFIG_FILE"
    echo ">>> wrote $CONFIG_FILE — review it before starting the server."
else
    echo ">>> config already exists at $CONFIG_FILE (leaving untouched)"
fi

# 5. Executable bits
chmod +x "$REPO_DIR/scripts/"*.sh

echo ""
echo "✅ install complete."
echo ""
echo "Next steps:"
echo "  1. Edit $CONFIG_FILE — set MEMORY_KB_DIR at minimum."
echo "  2. Run supervised (restarts on crash + boot):"
echo "       bash $REPO_DIR/scripts/memory-mcp.sh install-service"
echo "     …or unsupervised: bash $REPO_DIR/scripts/memory-mcp.sh start"
echo "  3. Verify:            bash $REPO_DIR/scripts/memory-mcp.sh status"
echo "  4. Back up every commit off-machine (not just nightly):"
echo "       bash $REPO_DIR/scripts/memory-mcp.sh install-autopush"
echo "  5. (optional) Add nightly cron — see docs/QUICKSTART.md."
echo "  6. Prove the backup restores:  bash $REPO_DIR/scripts/restore-check.sh"
echo "  7. Update later:      bash $REPO_DIR/scripts/update.sh"
