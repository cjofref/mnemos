#!/usr/bin/env bash
# nightly-reindex.sh — full graphify reindex + optional git commit/push.
#
# Suggested crontab (adjust TZ to your locale):
#   TZ=America/Santiago
#   0 3 * * * /usr/bin/env bash /path/to/memory-mcp/scripts/nightly-reindex.sh
#
# Config resolution (same rules as memory-mcp.sh):
#   1. --config <file>
#   2. $MEMORY_MCP_ENV_FILE
#   3. $XDG_CONFIG_HOME/memory-mcp/memory-mcp.env
#   4. $HOME/.config/memory-mcp/memory-mcp.env
#
# Coordinates with the MCP server via $MEMORY_INDEX_LOCK so a live
# refresh_graph() call and this cron never collide.

set -u

ENV_FILE=""
TRIGGER="${1:-cron:nightly}"
if [ "${1-}" = "--config" ]; then
    ENV_FILE="$2"; TRIGGER="${3:-cron:nightly}"; shift 3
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

# Resolve graphify to an absolute path (it lives in the Hermes venv, which is
# NOT in PATH for the watchdog cron). Falls back to bare `graphify` when unset.
GRAPHIFY="${MEMORY_GRAPHIFY_BIN:-graphify}"

MEMORY_KB_DIR="${MEMORY_KB_DIR:-$HOME/knowledge-base}"
GRAPH="$MEMORY_KB_DIR/graphify-out/graph.json"
LABELS="$MEMORY_KB_DIR/graphify-out/.graphify_labels.json"
VAULT="$MEMORY_KB_DIR/graphify-out/obsidian"
LOCK="${MEMORY_INDEX_LOCK:-/tmp/memory-mcp-index.lock}"
LOG="${MEMORY_NIGHTLY_LOG:-/tmp/memory-mcp-nightly.log}"
LOG_MAX_BYTES=$((5 * 1024 * 1024))
LOG_KEEP=4
GIT_AUTOCOMMIT="${MEMORY_GIT_AUTOCOMMIT:-1}"
GIT_AUTHOR="${MEMORY_GIT_AUTHOR:-memory-mcp <memory-mcp@localhost>}"

# Resolve the server module through any symlink so the health snapshot finds it
# even when this script is invoked via a symlinked path (e.g. the live cron).
SELF="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")"
SELF_DIR="$(cd "$(dirname "$SELF")" && pwd)"
SERVER_PY="${MEMORY_MCP_SERVER_PY:-$SELF_DIR/../src/memory_mcp/server.py}"
HEALTH_HISTORY="$MEMORY_KB_DIR/memory/health-history.jsonl"

# -- Log rotation ------------------------------------------------------------
if [ -f "$LOG" ]; then
    SIZE=$(stat -c %s "$LOG" 2>/dev/null || stat -f %z "$LOG" 2>/dev/null || echo 0)
    if [ "$SIZE" -gt "$LOG_MAX_BYTES" ]; then
        for i in $(seq $((LOG_KEEP - 1)) -1 1); do
            [ -f "$LOG.$i" ] && mv "$LOG.$i" "$LOG.$((i + 1))"
        done
        mv "$LOG" "$LOG.1"
        for f in "$LOG."*; do
            idx="${f##*.}"
            if [[ "$idx" =~ ^[0-9]+$ ]] && [ "$idx" -gt "$LOG_KEEP" ]; then
                rm -f "$f"
            fi
        done
    fi
fi

# -- Lock acquisition --------------------------------------------------------
if [ -f "$LOCK" ]; then
    LOCK_PID=$(cat "$LOCK" 2>/dev/null || echo "")
    if [ -n "$LOCK_PID" ] && kill -0 "$LOCK_PID" 2>/dev/null; then
        echo "$(date -Iseconds) SKIP: index already running (PID $LOCK_PID)" >> "$LOG"
        exit 0
    fi
    rm -f "$LOCK"
fi
echo $$ > "$LOCK"
trap 'rm -f "$LOCK"' EXIT INT TERM

if [ -n "${MEMORY_VENV_ACTIVATE:-}" ] && [ -f "$MEMORY_VENV_ACTIVATE" ]; then
    # shellcheck disable=SC1090
    . "$MEMORY_VENV_ACTIVATE"
fi

# -- Reindex -----------------------------------------------------------------
echo "===== $(date -Iseconds) START nightly reindex (trigger=$TRIGGER) =====" >> "$LOG"
START=$(date +%s)

cd "$MEMORY_KB_DIR" || { echo "$(date -Iseconds) ERROR: cd $MEMORY_KB_DIR failed" >> "$LOG"; exit 1; }

STATUS="ok"
ERR=""

if ! "$GRAPHIFY" update . --force >> "$LOG" 2>&1; then
    STATUS="error"; ERR="graphify update failed"
fi
if [ "$STATUS" = "ok" ] && ! "$GRAPHIFY" cluster-only . --graph "$GRAPH" >> "$LOG" 2>&1; then
    STATUS="error"; ERR="graphify cluster-only failed"
fi
if [ "$STATUS" = "ok" ] && ! "$GRAPHIFY" export obsidian \
        --graph "$GRAPH" --labels "$LABELS" --dir "$VAULT" >> "$LOG" 2>&1; then
    STATUS="error"; ERR="graphify export obsidian failed"
fi

DURATION=$(( $(date +%s) - START ))

# -- Write state + changelog via Python --------------------------------------
python3 - "$STATUS" "$ERR" "$DURATION" "$TRIGGER" "$MEMORY_KB_DIR" <<'PY' >> "$LOG" 2>&1
import json, sys
from datetime import datetime
from pathlib import Path

status, err, duration_s, trigger, kb_str = sys.argv[1:6]
duration_s = int(duration_s)
kb = Path(kb_str)
graph_p = kb / "graphify-out" / "graph.json"
state_p = kb / "memory" / ".index_state.json"
changelog_p = kb / "memory" / "changelog.jsonl"

now = datetime.now().astimezone().isoformat(timespec="seconds")

nodes = edges = 0
try:
    g = json.loads(graph_p.read_text())
    nodes = len(g.get("nodes", []))
    edges = len(g.get("links", []))
except Exception as e:
    if status == "ok":
        status = "error"
        err = f"graph.json unreadable: {e}"

state = {
    "last_run": now,
    "status": status,
    "trigger": trigger,
    "duration_sec": duration_s,
    "graph_stats": {"nodes": nodes, "edges": edges},
}
if err:
    state["error"] = err[:500]
state_p.parent.mkdir(parents=True, exist_ok=True)
state_p.write_text(json.dumps(state, indent=2, ensure_ascii=False))

changelog_p.parent.mkdir(parents=True, exist_ok=True)
entry = {
    "timestamp": now,
    "tool": "nightly_reindex",
    "target": "graphify-out/graph.json",
    "bytes": graph_p.stat().st_size if graph_p.exists() else 0,
    "summary": f"{status}: {nodes} nodes, {edges} edges, {duration_s}s" + (f" — {err}" if err else ""),
    "trigger": trigger,
    "status": status,
    "duration_sec": duration_s,
}
with open(changelog_p, "a", encoding="utf-8") as fp:
    fp.write(json.dumps(entry, ensure_ascii=False) + "\n")

print(f"state written: status={status} nodes={nodes} edges={edges} duration={duration_s}s")
PY

# -- Git auto-commit + push (best effort) ------------------------------------
GIT_PUSHED="no"
if [ "$STATUS" = "ok" ] && [ "$GIT_AUTOCOMMIT" = "1" ]; then
    cd "$MEMORY_KB_DIR"
    if [ -d ".git" ] && git rev-parse --is-inside-work-tree > /dev/null 2>&1; then
        NODES=$(python3 -c "import json; print(len(json.load(open('$GRAPH'))['nodes']))" 2>/dev/null || echo "?")
        EDGES=$(python3 -c "import json; print(len(json.load(open('$GRAPH'))['links']))" 2>/dev/null || echo "?")
        DATE=$(date -Idate)
        COMMITTED="no"
        if ! git diff --quiet HEAD 2>/dev/null || [ -n "$(git status --porcelain)" ]; then
            git add -A >> "$LOG" 2>&1
            if git commit -m "auto: nightly reindex $DATE ($NODES nodes, $EDGES edges)" \
                          --author "$GIT_AUTHOR" >> "$LOG" 2>&1; then
                echo "$(date -Iseconds) git commit ok" >> "$LOG"
                COMMITTED="yes"
            else
                echo "$(date -Iseconds) git commit FAILED" >> "$LOG"
            fi
        else
            echo "$(date -Iseconds) git: no changes to commit" >> "$LOG"
        fi

        if git remote get-url origin >/dev/null 2>&1; then
            BRANCH=$(git symbolic-ref --short HEAD 2>/dev/null || echo "main")
            if [ "$COMMITTED" = "yes" ] || ! git diff --quiet "origin/$BRANCH" HEAD 2>/dev/null; then
                if git push origin "$BRANCH" >> "$LOG" 2>&1; then
                    echo "$(date -Iseconds) git push: origin/$BRANCH ok" >> "$LOG"
                    GIT_PUSHED="yes"
                else
                    echo "$(date -Iseconds) git push FAILED (offline? auth? diverged?)" >> "$LOG"
                fi
            else
                echo "$(date -Iseconds) git push: nothing to push" >> "$LOG"
            fi
        else
            echo "$(date -Iseconds) git push: no 'origin' remote — skipping" >> "$LOG"
        fi
    fi
fi

# -- Health snapshot (trend tracking + regression alert) ---------------------
# Reuses the server's own audit (_audit_memory via `--audit`) so what the cron
# records never drifts from what the memory_health tool reports. Appends one JSON
# line per night to memory/health-history.jsonl and logs an alert if structural
# problems appear (collisions, frozen-layer writes, invalid types) or broken
# wikilinks regress vs the previous snapshot.
if [ "$STATUS" = "ok" ] && [ -f "$SERVER_PY" ]; then
    SNAP=$(MEMORY_KB_DIR="$MEMORY_KB_DIR" python3 "$SERVER_PY" --audit 2>/dev/null || echo "")
    if [ -n "$SNAP" ]; then
        echo "$SNAP" >> "$HEALTH_HISTORY"
        python3 - "$HEALTH_HISTORY" >> "$LOG" 2>&1 <<'PY'
import json, sys
lines = [l for l in open(sys.argv[1]) if l.strip()]
cur = json.loads(lines[-1])
prev = json.loads(lines[-2]) if len(lines) >= 2 else None
c = cur.get("counts", {})
alerts = []
if c.get("colisiones_capa", 0) > 0:
    alerts.append(f"{c['colisiones_capa']} colisiones activa/congelada")
if c.get("escritura_en_congelada", 0) > 0:
    alerts.append(f"{c['escritura_en_congelada']} escrituras en capa congelada")
if c.get("type_invalido", 0) > 0:
    alerts.append(f"{c['type_invalido']} notas con type inválido")
if prev and c.get("wikilinks_rotos", 0) > prev.get("counts", {}).get("wikilinks_rotos", 0):
    alerts.append(f"wikilinks rotos subieron {prev['counts']['wikilinks_rotos']}→{c['wikilinks_rotos']}")
if alerts:
    print("HEALTH ALERT: " + "; ".join(alerts))
else:
    print(f"health ok: {cur.get('actionable')} hallazgos accionables, sin regresiones")
PY
    fi
fi

echo "===== $(date -Iseconds) END nightly reindex (status=$STATUS duration=${DURATION}s pushed=$GIT_PUSHED) =====" >> "$LOG"

[ "$STATUS" = "ok" ] || exit 1
