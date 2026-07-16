#!/usr/bin/env bash
# memory-mcp.sh — control the Memory MCP server (start / stop / status / logs).
#
# Loads config from (in priority order):
#   1. Argument path: memory-mcp.sh --config <file> {start|stop|status|logs}
#   2. $MEMORY_MCP_ENV_FILE if set
#   3. $XDG_CONFIG_HOME/memory-mcp/memory-mcp.env
#   4. $HOME/.config/memory-mcp/memory-mcp.env
#   5. Built-in defaults (see below).

set -eu

ENV_FILE=""
if [ "${1-}" = "--config" ]; then
    ENV_FILE="$2"; shift 2
fi
ENV_FILE="${ENV_FILE:-${MEMORY_MCP_ENV_FILE:-}}"
if [ -z "$ENV_FILE" ]; then
    for candidate in \
        "${XDG_CONFIG_HOME:-$HOME/.config}/memory-mcp/memory-mcp.env" \
        "$HOME/.config/memory-mcp/memory-mcp.env"; do
        [ -f "$candidate" ] && ENV_FILE="$candidate" && break
    done
fi

if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    set -a && . "$ENV_FILE" && set +a
fi

# Defaults (mirror config/memory-mcp.env.example)
MEMORY_MCP_HOST="${MEMORY_MCP_HOST:-0.0.0.0}"
MEMORY_MCP_PORT="${MEMORY_MCP_PORT:-8765}"
MEMORY_MCP_LOG="${MEMORY_MCP_LOG:-/tmp/memory-mcp.log}"
MEMORY_MCP_PID="${MEMORY_MCP_PID:-/tmp/memory-mcp.pid}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_PY="${MEMORY_MCP_SERVER_PY:-$SCRIPT_DIR/../src/memory_mcp/server.py}"

if [ -n "${MEMORY_VENV_ACTIVATE:-}" ] && [ -f "$MEMORY_VENV_ACTIVATE" ]; then
    # shellcheck disable=SC1090
    . "$MEMORY_VENV_ACTIVATE"
fi

cmd="${1-}"
case "$cmd" in
    start)
        if [ -f "$MEMORY_MCP_PID" ] && kill -0 "$(cat "$MEMORY_MCP_PID")" 2>/dev/null; then
            echo "🧠 memory-mcp already running (PID $(cat "$MEMORY_MCP_PID"))"
            exit 0
        fi
        nohup python3 "$SERVER_PY" --host "$MEMORY_MCP_HOST" --port "$MEMORY_MCP_PORT" \
            > "$MEMORY_MCP_LOG" 2>&1 &
        echo $! > "$MEMORY_MCP_PID"
        sleep 1
        echo "🧠 memory-mcp started on $MEMORY_MCP_HOST:$MEMORY_MCP_PORT (PID $(cat "$MEMORY_MCP_PID"))"
        ;;
    stop)
        if [ -f "$MEMORY_MCP_PID" ]; then
            kill "$(cat "$MEMORY_MCP_PID")" 2>/dev/null && echo "🛑 stopped" || echo "already stopped"
            rm -f "$MEMORY_MCP_PID"
        else
            echo "no pid file — nothing to stop"
        fi
        ;;
    status)
        if [ -f "$MEMORY_MCP_PID" ] && kill -0 "$(cat "$MEMORY_MCP_PID")" 2>/dev/null; then
            echo "🧠 running (PID $(cat "$MEMORY_MCP_PID"), $MEMORY_MCP_HOST:$MEMORY_MCP_PORT)"
        else
            echo "❌ not running"
            exit 1
        fi
        ;;
    logs)
        tail -50 "$MEMORY_MCP_LOG"
        ;;
    *)
        echo "Usage: $0 [--config <env-file>] {start|stop|status|logs}" >&2
        exit 2
        ;;
esac
