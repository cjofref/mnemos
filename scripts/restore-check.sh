#!/usr/bin/env bash
# restore-check.sh — non-destructive disaster-recovery drill.
#
# "A backup you have never restored is a hope, not a backup." This script proves
# the GitHub-backed memory can actually be brought back: it clones the KB remote
# into a throwaway temp dir, checks the source-of-truth layers are present, and
# (optionally) rebuilds the graph from scratch to confirm the files really do
# reconstruct into a working index. It touches nothing in your live KB.
#
# Usage:
#   bash scripts/restore-check.sh                 # uses config env-file
#   bash scripts/restore-check.sh --config <file>
#   bash scripts/restore-check.sh --no-graph      # skip the graphify rebuild (fast)
#
# Exit code 0 = restore verified. Non-zero = something is missing; read the log.

set -u

ENV_FILE=""
REBUILD_GRAPH=1
while [ $# -gt 0 ]; do
    case "$1" in
        --config) ENV_FILE="$2"; shift 2 ;;
        --no-graph) REBUILD_GRAPH=0; shift ;;
        *) echo "unknown arg: $1" >&2; exit 2 ;;
    esac
done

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

MEMORY_KB_DIR="${MEMORY_KB_DIR:-$HOME/knowledge-base}"

if [ -n "${MEMORY_VENV_ACTIVATE:-}" ] && [ -f "$MEMORY_VENV_ACTIVATE" ]; then
    # shellcheck disable=SC1090
    . "$MEMORY_VENV_ACTIVATE"
fi

# Resolve the remote to clone from (the live KB's origin).
REMOTE=$(git -C "$MEMORY_KB_DIR" remote get-url origin 2>/dev/null || echo "")
if [ -z "$REMOTE" ]; then
    echo "❌ FAIL: $MEMORY_KB_DIR has no 'origin' remote — nothing to restore from." >&2
    echo "   Your memory is NOT backed up off-machine. Configure a remote first." >&2
    exit 1
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/memory-restore-check.XXXXXX")
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT INT TERM

echo ">>> restore drill — cloning $REMOTE (shallow) into a temp dir"
if ! git clone --depth 1 "$REMOTE" "$TMP/kb" >/dev/null 2>&1; then
    echo "❌ FAIL: git clone failed. The remote is unreachable or auth is broken." >&2
    exit 1
fi

FAIL=0
check_dir() {
    local d="$1" label="$2"
    if [ -d "$TMP/kb/$d" ] && [ -n "$(ls -A "$TMP/kb/$d" 2>/dev/null)" ]; then
        echo "  ✅ $label ($d) present"
    else
        echo "  ❌ $label ($d) MISSING or empty"; FAIL=1
    fi
}
check_file() {
    local f="$1" label="$2"
    if [ -s "$TMP/kb/$f" ]; then
        echo "  ✅ $label ($f) present"
    else
        echo "  ⚠️  $label ($f) missing (non-fatal)"
    fi
}

echo ">>> verifying source-of-truth layers restored:"
check_dir  "notes"    "canonical notes"
check_dir  "memory"   "dated memory"
check_file "memory/changelog.jsonl" "changelog (timeline source)"

# changelog integrity: every line must be valid JSON.
if [ -s "$TMP/kb/memory/changelog.jsonl" ]; then
    BAD=$(python3 - "$TMP/kb/memory/changelog.jsonl" <<'PY'
import json, sys
bad = 0
with open(sys.argv[1]) as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            json.loads(line)
        except Exception:
            bad += 1
print(bad)
PY
)
    if [ "$BAD" = "0" ]; then
        echo "  ✅ changelog is 100% valid JSON"
    else
        echo "  ⚠️  changelog has $BAD invalid line(s) — see DISASTER-RECOVERY.md to repair"
    fi
fi

if [ "$REBUILD_GRAPH" = "1" ]; then
    if command -v graphify >/dev/null 2>&1; then
        echo ">>> rebuilding the graph from restored files (proves files → index works)"
        if graphify update "$TMP/kb" --force >/dev/null 2>&1; then
            NODES=$(python3 -c "import json;print(len(json.load(open('$TMP/kb/graphify-out/graph.json'))['nodes']))" 2>/dev/null || echo "?")
            echo "  ✅ graph rebuilt from scratch: $NODES nodes"
        else
            echo "  ❌ graphify rebuild FAILED on the restored copy"; FAIL=1
        fi
    else
        echo ">>> graphify not on PATH — skipping rebuild (run with venv active for the full drill)"
    fi
fi

echo ""
if [ "$FAIL" = "0" ]; then
    echo "✅ RESTORE DRILL PASSED — the memory can be recovered from $REMOTE"
    exit 0
else
    echo "❌ RESTORE DRILL FAILED — do not trust the backup until the ❌ items above are fixed"
    exit 1
fi
