#!/usr/bin/env bash
# memory-mcp.sh — control the Memory MCP server.
#
#   Supervised (recommended):  install-service | restart | (systemctl --user …)
#   Bare / no systemd:         start | stop | status | logs
#   For systemd ExecStart:     run   (foreground, no daemonizing)
#   Backup hardening:          install-autopush [repo-dir]
#
# Loads config from (in priority order):
#   1. Argument path: memory-mcp.sh --config <file> {cmd}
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
MEMORY_MCP_HOST="${MEMORY_MCP_HOST:-127.0.0.1}"
MEMORY_MCP_PORT="${MEMORY_MCP_PORT:-8765}"
MEMORY_MCP_LOG="${MEMORY_MCP_LOG:-/tmp/memory-mcp.log}"
MEMORY_MCP_PID="${MEMORY_MCP_PID:-/tmp/memory-mcp.pid}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SERVER_PY="${MEMORY_MCP_SERVER_PY:-$SCRIPT_DIR/../src/memory_mcp/server.py}"
SERVICE_SRC="$REPO_DIR/config/memory-mcp.service"
SERVICE_NAME="memory-mcp"
USER_UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

if [ -n "${MEMORY_VENV_ACTIVATE:-}" ] && [ -f "$MEMORY_VENV_ACTIVATE" ]; then
    # shellcheck disable=SC1090
    . "$MEMORY_VENV_ACTIVATE"
fi

# True if a systemd --user unit for us is installed.
have_user_service() {
    command -v systemctl >/dev/null 2>&1 && [ -f "$USER_UNIT_DIR/$SERVICE_NAME.service" ]
}

cmd="${1-}"
case "$cmd" in
    run)
        # Foreground exec — this is what the systemd unit's ExecStart calls.
        # No nohup, no PID file: systemd owns the process lifecycle.
        echo "🧠 memory-mcp run (foreground) on $MEMORY_MCP_HOST:$MEMORY_MCP_PORT"
        exec python3 "$SERVER_PY" --host "$MEMORY_MCP_HOST" --port "$MEMORY_MCP_PORT"
        ;;
    start)
        if have_user_service; then
            echo "ℹ️  a systemd user service is installed — starting via systemd."
            exec systemctl --user start "$SERVICE_NAME"
        fi
        if [ -f "$MEMORY_MCP_PID" ] && kill -0 "$(cat "$MEMORY_MCP_PID")" 2>/dev/null; then
            echo "🧠 memory-mcp already running (PID $(cat "$MEMORY_MCP_PID"))"
            exit 0
        fi
        nohup python3 "$SERVER_PY" --host "$MEMORY_MCP_HOST" --port "$MEMORY_MCP_PORT" \
            > "$MEMORY_MCP_LOG" 2>&1 &
        echo $! > "$MEMORY_MCP_PID"
        sleep 1
        echo "🧠 memory-mcp started on $MEMORY_MCP_HOST:$MEMORY_MCP_PORT (PID $(cat "$MEMORY_MCP_PID"))"
        echo "   (unsupervised nohup — run 'install-service' for crash/reboot recovery)"
        ;;
    stop)
        if have_user_service; then
            exec systemctl --user stop "$SERVICE_NAME"
        fi
        if [ -f "$MEMORY_MCP_PID" ]; then
            kill "$(cat "$MEMORY_MCP_PID")" 2>/dev/null && echo "🛑 stopped" || echo "already stopped"
            rm -f "$MEMORY_MCP_PID"
        else
            echo "no pid file — nothing to stop"
        fi
        ;;
    restart)
        if have_user_service; then
            systemctl --user restart "$SERVICE_NAME"
            sleep 1
            systemctl --user --no-pager status "$SERVICE_NAME" | head -5
        else
            "$0" ${ENV_FILE:+--config "$ENV_FILE"} stop || true
            sleep 1
            "$0" ${ENV_FILE:+--config "$ENV_FILE"} start
        fi
        ;;
    status)
        if have_user_service; then
            exec systemctl --user --no-pager status "$SERVICE_NAME"
        fi
        if [ -f "$MEMORY_MCP_PID" ] && kill -0 "$(cat "$MEMORY_MCP_PID")" 2>/dev/null; then
            echo "🧠 running (PID $(cat "$MEMORY_MCP_PID"), $MEMORY_MCP_HOST:$MEMORY_MCP_PORT, unsupervised)"
        else
            echo "❌ not running"
            exit 1
        fi
        ;;
    logs)
        if have_user_service; then
            exec journalctl --user -u "$SERVICE_NAME" -n 50 --no-pager
        fi
        tail -50 "$MEMORY_MCP_LOG"
        ;;
    install-service)
        if ! command -v systemctl >/dev/null 2>&1; then
            echo "!!! systemctl not found — this host has no systemd." >&2
            echo "    Use a process supervisor of your choice, or 'start' (unsupervised)." >&2
            exit 1
        fi
        [ -f "$SERVICE_SRC" ] || { echo "!!! missing $SERVICE_SRC" >&2; exit 1; }
        mkdir -p "$USER_UNIT_DIR"
        cp "$SERVICE_SRC" "$USER_UNIT_DIR/$SERVICE_NAME.service"
        echo ">>> installed $USER_UNIT_DIR/$SERVICE_NAME.service"
        systemctl --user daemon-reload
        systemctl --user enable --now "$SERVICE_NAME"
        # Linger lets the user service start at boot without an active login.
        if command -v loginctl >/dev/null 2>&1; then
            if loginctl enable-linger "$USER" 2>/dev/null; then
                echo ">>> enabled linger for $USER (starts at boot)"
            else
                echo "⚠️  could not enable linger without privileges. Run once:"
                echo "      sudo loginctl enable-linger $USER"
                echo "    Otherwise the service starts only after your first login."
            fi
        fi
        sleep 1
        systemctl --user --no-pager status "$SERVICE_NAME" | head -6
        echo "✅ supervised. It now restarts on crash and starts on boot."
        ;;
    uninstall-service)
        command -v systemctl >/dev/null 2>&1 || { echo "no systemd"; exit 1; }
        systemctl --user disable --now "$SERVICE_NAME" 2>/dev/null || true
        rm -f "$USER_UNIT_DIR/$SERVICE_NAME.service"
        systemctl --user daemon-reload
        echo "🛑 service removed (linger left as-is; 'loginctl disable-linger $USER' to undo)"
        ;;
    install-autopush)
        # Install the post-commit hook into a knowledge-base repo so every commit
        # is pushed off-machine immediately (closes the gap between nightly runs).
        REPO="${2:-${MEMORY_KB_DIR:-$HOME/knowledge-base}}"
        HOOK_SRC="$REPO_DIR/config/git-post-commit.hook"
        [ -d "$REPO/.git" ] || { echo "!!! $REPO is not a git repo" >&2; exit 1; }
        [ -f "$HOOK_SRC" ] || { echo "!!! missing $HOOK_SRC" >&2; exit 1; }
        DEST="$REPO/.git/hooks/post-commit"
        if [ -f "$DEST" ] && ! grep -q "memory-mcp" "$DEST" 2>/dev/null; then
            echo "⚠️  $DEST already exists and isn't ours — not overwriting." >&2
            echo "    Merge $HOOK_SRC into it by hand." >&2
            exit 1
        fi
        cp "$HOOK_SRC" "$DEST"
        chmod +x "$DEST"
        echo "✅ installed autopush hook → $DEST"
        echo "   every commit in $REPO now pushes to origin in the background."
        ;;
    *)
        echo "Usage: $0 [--config <env-file>] {run|start|stop|restart|status|logs|install-service|uninstall-service|install-autopush [repo]}" >&2
        exit 2
        ;;
esac
