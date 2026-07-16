# memory-mcp — Quickstart

From zero to a live server + LLM connection in about 10 minutes.

## 0. Prerequisites

- Linux or macOS (Windows via WSL should work — untested).
- Python 3.10+.
- Node.js only if you plan to bridge Claude Desktop (`mcp-remote`).
- A directory to hold your knowledge base (this repo does NOT ship data).
- (Optional) An SSH key registered on GitHub if you want off-machine backups.

## 1. Clone + install

```bash
git clone https://github.com/YOU/memory-mcp.git ~/memory-mcp
bash ~/memory-mcp/scripts/install.sh
```

`install.sh` will:
- Create a Python venv at `~/.venvs/memory-mcp/`.
- Install `mcp[cli]` and `graphifyy`.
- Copy `config/memory-mcp.env.example` to `~/.config/memory-mcp/memory-mcp.env`
  and wire it to the new venv.
- Make the scripts executable.

## 2. Configure

Open `~/.config/memory-mcp/memory-mcp.env` and set at least:

```bash
MEMORY_KB_DIR="$HOME/knowledge-base"     # where your memory will live
MEMORY_MCP_HOST="127.0.0.1"              # or your VPN/ZeroTier IP if remote
MEMORY_MCP_PORT="8765"
```

See [CONFIG.md](CONFIG.md) for every setting.

If `$MEMORY_KB_DIR` doesn't exist yet:

```bash
mkdir -p ~/knowledge-base/{memory,charlas,notes,graphify-out}
```

## 3. Start the server

```bash
bash ~/memory-mcp/scripts/memory-mcp.sh start
bash ~/memory-mcp/scripts/memory-mcp.sh status
```

Expected output:

```
🧠 running (PID 12345, 127.0.0.1:8765)
```

Health check with `curl`:

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X POST http://127.0.0.1:8765/mcp \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}'
```

Expect `HTTP 200`.

## 4. Connect an LLM client

See [CLIENTS.md](CLIENTS.md) for one-block configs per client. Fast path for
Claude Code:

```bash
claude mcp add --transport http --scope user memory-unified http://127.0.0.1:8765/mcp
claude mcp list
```

## 5. Do a first write

From within a Claude / LMStudio / ChatGPT session, ask it to:

> Call `append_memory` with content = "First entry — installed memory-mcp today"
> and title = "Bootstrap".

Verify:

```bash
cat "$MEMORY_KB_DIR/memory/$(date -Idate).md"
tail -1 "$MEMORY_KB_DIR/memory/changelog.jsonl" | python3 -m json.tool
```

## 6. (Optional) Enable the nightly cron

Add to `crontab -e` — adjust `TZ` to your locale:

```cron
TZ=America/Santiago
0 3 * * * /usr/bin/env bash $HOME/memory-mcp/scripts/nightly-reindex.sh
```

Test the script manually first:

```bash
bash ~/memory-mcp/scripts/nightly-reindex.sh cron:dry-run
tail -30 /tmp/memory-mcp-nightly.log
cat "$MEMORY_KB_DIR/memory/.index_state.json"
```

Expected end of log: `===== ... END nightly reindex (status=ok duration=Ns pushed=no) =====`
(pushed=no because you haven't configured a git remote yet — see step 7).

## 7. (Optional) GitHub backup

```bash
cd "$MEMORY_KB_DIR"
git init
git branch -m main
git add -A && git commit -m "initial: memory-mcp bootstrap"
# Create an empty repo on GitHub, then:
git remote add origin git@github.com:YOU/YOUR-VAULT.git
git push -u origin main
```

From here, `nightly-reindex.sh` will auto-commit and push every night.

## 8. Update later

```bash
bash ~/memory-mcp/scripts/update.sh
```

Pulls the latest, restarts the server, runs a smoke test.
