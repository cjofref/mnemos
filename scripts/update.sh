#!/usr/bin/env bash
# update.sh — pull the latest memory-mcp release and restart the server.
#
# What it does (in order):
#   1. Stashes any local edits (should be none — file a bug if you edit here).
#   2. Fetches origin, fast-forwards to origin/main.
#   3. Reapplies stashed edits.
#   4. Re-runs install.sh to catch new deps.
#   5. Restarts the server via memory-mcp.sh.
#   6. Runs a smoke test against the server (tools/list should return N tools).
#
# Idempotent — safe to re-run.

set -eu

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

echo ">>> memory-mcp update ($REPO_DIR)"

if [ ! -d ".git" ]; then
    echo "!!! $REPO_DIR is not a git repo. Nothing to pull." >&2
    exit 1
fi

# 1-3. Sync
BEFORE=$(git rev-parse HEAD)
STASHED="no"
if [ -n "$(git status --porcelain)" ]; then
    echo ">>> stashing local edits (please avoid editing tool files directly)"
    git stash push -u -m "memory-mcp update auto-stash $(date -Iseconds)"
    STASHED="yes"
fi
git fetch origin
git merge --ff-only "origin/$(git symbolic-ref --short HEAD)"
AFTER=$(git rev-parse HEAD)
if [ "$STASHED" = "yes" ]; then
    git stash pop
fi

if [ "$BEFORE" = "$AFTER" ]; then
    echo "=== already up-to-date ($AFTER) ==="
else
    echo "=== updated: $BEFORE → $AFTER ==="
    git log --oneline "$BEFORE..$AFTER"
fi

# 4. Re-run installer to catch new deps (idempotent)
echo ">>> re-running install.sh"
bash "$REPO_DIR/scripts/install.sh" >/dev/null

# 5. Restart server
echo ">>> restarting server"
bash "$REPO_DIR/scripts/memory-mcp.sh" stop >/dev/null 2>&1 || true
sleep 1
bash "$REPO_DIR/scripts/memory-mcp.sh" start

# 6. Smoke test
sleep 2
HOST="${MEMORY_MCP_HOST:-127.0.0.1}"
PORT="${MEMORY_MCP_PORT:-8765}"
# When HOST is 0.0.0.0, prefer localhost for the smoke test.
[ "$HOST" = "0.0.0.0" ] && HOST="127.0.0.1"
echo ">>> smoke test http://$HOST:$PORT/mcp"
python3 - "$HOST" "$PORT" <<'PY'
import json, sys, urllib.request
URL = f"http://{sys.argv[1]}:{sys.argv[2]}/mcp"
h={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
req=urllib.request.Request(URL,data=json.dumps({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"update-smoke","version":"1"}}}).encode(),headers=h,method="POST")
r=urllib.request.urlopen(req,timeout=15)
sid=r.headers.get("Mcp-Session-Id"); r.read()
h["Mcp-Session-Id"]=sid
urllib.request.urlopen(urllib.request.Request(URL,data=json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}).encode(),headers=h,method="POST"),timeout=5)
r=urllib.request.urlopen(urllib.request.Request(URL,data=json.dumps({"jsonrpc":"2.0","id":2,"method":"tools/list"}).encode(),headers=h,method="POST"),timeout=15)
for line in r.read().decode().splitlines():
    if line.startswith("data: "):
        data=json.loads(line[6:])
        tools=[t["name"] for t in data["result"]["tools"]]
        print(f"OK — {len(tools)} tools: {', '.join(tools[:5])}...")
        break
PY

echo "✅ update complete."
