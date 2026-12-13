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
# Run with --watchdog to retry a failed index or Git backup independently.
# Uses the same persistent flock file as refresh_graph().

set -u

ENV_FILE=""
WATCHDOG=0
TRIGGER=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --config)
            [ "$#" -ge 2 ] || { echo "--config requires a file" >&2; exit 2; }
            ENV_FILE="$2"
            shift 2
            ;;
        --watchdog) WATCHDOG=1; shift ;;
        --*) echo "Unknown option: $1" >&2; exit 2 ;;
        *)
            [ -z "$TRIGGER" ] || { echo "Only one trigger is supported" >&2; exit 2; }
            TRIGGER="$1"
            shift
            ;;
    esac
done
if [ "$WATCHDOG" = "1" ]; then
    TRIGGER="${TRIGGER:-cron:watchdog-fallback}"
else
    TRIGGER="${TRIGGER:-cron:nightly}"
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
MEMORY_DIR="${MEMORY_DIR:-$MEMORY_KB_DIR/memory}"
GRAPH="${MEMORY_GRAPH_JSON:-$MEMORY_KB_DIR/graphify-out/graph.json}"
LABELS="${MEMORY_LABELS_JSON:-$MEMORY_KB_DIR/graphify-out/.graphify_labels.json}"
VAULT="${MEMORY_OBSIDIAN_VAULT:-$MEMORY_KB_DIR/graphify-out/obsidian}"
INDEX_STATE="${MEMORY_INDEX_STATE:-$MEMORY_DIR/.index_state.json}"
CHANGELOG="${MEMORY_CHANGELOG:-$MEMORY_DIR/changelog.jsonl}"
LOCK="${MEMORY_INDEX_LOCK:-/tmp/memory_mcp_index.lock}"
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
HEALTH_HISTORY="$MEMORY_DIR/health-history.jsonl"

# Keep the lock file in place. Both Bash and the MCP server lock its inode.
mkdir -p "$(dirname "$LOCK")" || exit 1
exec {INDEX_FD}>>"$LOCK" || exit 1
flock -n -E 75 "$INDEX_FD"
LOCK_STATUS=$?
if [ "$LOCK_STATUS" = "75" ]; then
    echo "$(date -Iseconds) SKIP: index already running" >> "$LOG"
    exit 0
fi
[ "$LOCK_STATUS" = "0" ] || exit "$LOCK_STATUS"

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

if [ -n "${MEMORY_VENV_ACTIVATE:-}" ] && [ -f "$MEMORY_VENV_ACTIVATE" ]; then
    # shellcheck disable=SC1090
    . "$MEMORY_VENV_ACTIVATE"
fi

if [ -n "${MEMORY_GRAPHIFY_EXTRA_PATH:-}" ]; then
    export PATH="$MEMORY_GRAPHIFY_EXTRA_PATH:$PATH"
fi
cd "$MEMORY_KB_DIR" || { echo "$(date -Iseconds) ERROR: cd $MEMORY_KB_DIR failed" >> "$LOG"; exit 1; }

state_succeeded_today() {
    python3 - "$1" "${2-}" <<'PY_STATE'
import json
import sys
from datetime import date
from pathlib import Path

try:
    state = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    valid = state["status"] == "ok" and state["last_run"][:10] == date.today().isoformat()
    if sys.argv[2]:
        valid = valid and state.get("revision") == sys.argv[2]
except (OSError, ValueError, KeyError, TypeError):
    valid = False
sys.exit(0 if valid else 1)
PY_STATE
}

# -- Reindex -----------------------------------------------------------------
STATUS="ok"
DURATION=0
RUN_INDEX=1
if [ "$WATCHDOG" = "1" ] && [ -s "$GRAPH" ] && state_succeeded_today "$INDEX_STATE"; then
    RUN_INDEX=0
fi
if [ "$RUN_INDEX" = "1" ]; then
echo "===== $(date -Iseconds) START nightly reindex (trigger=$TRIGGER) =====" >> "$LOG"
START=$(date +%s)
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
python3 - "$STATUS" "$ERR" "$DURATION" "$TRIGGER" "$GRAPH" "$INDEX_STATE" "$CHANGELOG" <<'PY' >> "$LOG" 2>&1 || STATUS="error"
import json, sys
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

status, err, duration_s, trigger = sys.argv[1:5]
duration_s = int(duration_s)
graph_p, state_p, changelog_p = map(Path, sys.argv[5:8])

now = datetime.now().astimezone().isoformat(timespec="seconds")

nodes = edges = 0
try:
    g = json.loads(graph_p.read_text())
    if not isinstance(g.get("nodes"), list) or not isinstance(g.get("links"), list):
        raise ValueError("expected nodes and links arrays")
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
with NamedTemporaryFile(mode="w", encoding="utf-8", dir=state_p.parent, delete=False) as stream:
    temp = Path(stream.name)
    try:
        json.dump(state, stream, indent=2, ensure_ascii=False)
        stream.close()
        temp.replace(state_p)
    finally:
        temp.unlink(missing_ok=True)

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
sys.exit(0 if status == "ok" else 1)
PY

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

fi # RUN_INDEX

# -- Git backup --------------------------------------------------------------
backup_kb() {
    local branch revision state changes backup_status="ok"
    branch=$(git symbolic-ref --quiet --short HEAD) || return 1
    state=$(git rev-parse --git-path memory-mcp-backup.json) || return 1
    changes=$(git status --porcelain) || return 1
    revision=$(git rev-parse --verify HEAD 2>/dev/null || true)
    if [ "$RUN_INDEX" = "0" ] && [ -n "$revision" ] &&
        [ -z "$changes" ] && state_succeeded_today "$state" "$revision"; then
        return 0
    fi

    if [ "$STATUS" = "ok" ] && [ -n "$changes" ]; then
        if ! git add -A || ! MEMORY_GIT_AUTOPUSH=0 git commit -m "auto: nightly memory backup $(date -Idate)" --author "$GIT_AUTHOR"; then
            backup_status="error"
        fi
    fi
    revision=$(git rev-parse --verify HEAD 2>/dev/null || true)
    if [ "$backup_status" = "ok" ]; then
        if [ -z "$revision" ] || ! GIT_TERMINAL_PROMPT=0 git push origin "$revision:refs/heads/$branch"; then
            backup_status="error"
        fi
    fi
    python3 - "$state" "$backup_status" "$revision" <<'PY_BACKUP' || return 1
import json
import sys
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

state, status, revision = sys.argv[1:]
path = Path(state)
with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
    temp = Path(stream.name)
    try:
        json.dump({"last_run": datetime.now().astimezone().isoformat(timespec="seconds"),
                   "status": status, "revision": revision}, stream, indent=2)
        stream.close()
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
PY_BACKUP
    [ "$backup_status" = "ok" ]
}

BACKUP_STATUS="skipped"
if [ "$GIT_AUTOCOMMIT" = "1" ] && [ -e ".git" ] && git remote get-url origin > /dev/null 2>&1; then
    if backup_kb >> "$LOG" 2>&1; then
        BACKUP_STATUS="ok"
    else
        BACKUP_STATUS="error"
    fi
fi

echo "===== $(date -Iseconds) END nightly reindex (status=$STATUS duration=${DURATION}s backup=$BACKUP_STATUS) =====" >> "$LOG"
[ "$STATUS" = "ok" ] && [ "$BACKUP_STATUS" != "error" ]
