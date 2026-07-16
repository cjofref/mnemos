#!/usr/bin/env bash
# smoke_test.sh — quick end-to-end check that memory-mcp is alive.
# Called by update.sh after every git pull.

set -eu

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load config if present
for candidate in \
    "${XDG_CONFIG_HOME:-$HOME/.config}/memory-mcp/memory-mcp.env" \
    "$HOME/.config/memory-mcp/memory-mcp.env"; do
    if [ -f "$candidate" ]; then
        # shellcheck disable=SC1090
        set -a && . "$candidate" && set +a
        break
    fi
done

HOST="${MEMORY_MCP_HOST:-127.0.0.1}"
PORT="${MEMORY_MCP_PORT:-8765}"
MCPPATH="${MEMORY_MCP_PATH:-/mcp}"
[ "$HOST" = "0.0.0.0" ] && HOST="127.0.0.1"
URL="http://${HOST}:${PORT}${MCPPATH}"

echo ">>> smoke_test → ${URL}"

python3 - "$URL" <<'PY'
import json, sys, urllib.request

URL = sys.argv[1]

def call(payload, sid=None):
    h = {"Content-Type":"application/json", "Accept":"application/json, text/event-stream"}
    if sid:
        h["Mcp-Session-Id"] = sid
    r = urllib.request.urlopen(
        urllib.request.Request(URL, data=json.dumps(payload).encode(),
                               headers=h, method="POST"),
        timeout=15,
    )
    new_sid = r.headers.get("Mcp-Session-Id") or sid
    for line in r.read().decode().splitlines():
        if line.startswith("data: "):
            return new_sid, json.loads(line[6:])
    return new_sid, None

sid, out = call({
    "jsonrpc":"2.0","id":1,"method":"initialize",
    "params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"smoke","version":"1"}}
})
assert out and out.get("result", {}).get("serverInfo"), f"initialize failed: {out}"

urllib.request.urlopen(
    urllib.request.Request(URL,
        data=json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}).encode(),
        headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream","Mcp-Session-Id":sid},
        method="POST"),
    timeout=5)

_, out = call({"jsonrpc":"2.0","id":2,"method":"tools/list"}, sid)
tools = [t["name"] for t in out["result"]["tools"]]
required = {"unified_search","append_memory","refresh_graph","timeline","index_status"}
missing = required - set(tools)
assert not missing, f"missing required tools: {missing}"

print(f"OK — {len(tools)} tools exposed, required set present")
PY
