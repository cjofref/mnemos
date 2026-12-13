# memory-mcp — Client integration guide

Configuration snippets for every major LLM client that speaks MCP. Substitute
your server URL wherever `$MEMORY_MCP_URL` appears. Examples:

- Local-only: `http://127.0.0.1:8765/mcp`
- LAN: `http://192.168.1.10:8765/mcp`
- VPN (ZeroTier / Tailscale): `http://10.144.32.5:8765/mcp`
- Public HTTPS (with reverse proxy): `https://memory.example.com/mcp`

## 0. Quick capability summary

The server exposes **23 tools**:

- **Read (12):** `unified_search`, `memory_stats`, `query_knowledge_graph`,
  `explain_node`, `find_path`, `get_community`, `search_obsidian_vault`,
  `list_notes`, `read_note`, `read_memory`, `read_charlas`, `get_program`.
- **Write (6):** `append_memory`, `add_charla`, `create_note`, `save_session`,
  `refresh_graph`, `record_mcs`.
- **Observation (4):** `timeline`, `search_timeline`, `summarize_day`,
  `index_status`.
- **Correction (1):** `delete_note`.

The server sends full usage rules in the MCP `initialize` handshake — any
compliant client automatically receives them.

## 1. Test connectivity first

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X POST $MEMORY_MCP_URL \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}'
```

Expected: `HTTP 200`. If it fails, see `docs/DISASTER-RECOVERY.md`.

## 2. Claude Code (CLI)

Direct HTTP MCP — no bridge needed.

```bash
claude mcp add --transport http --scope user memory-unified $MEMORY_MCP_URL
claude mcp list
```

Or a per-project `.mcp.json`:

```json
{
  "mcpServers": {
    "memory-unified": {
      "type": "streamableHttp",
      "url": "$MEMORY_MCP_URL"
    }
  }
}
```

## 3. Claude Desktop

Uses `mcp-remote` bridge (stdio ↔ HTTP). If your server is plain HTTP (not
HTTPS), you must pass `--allow-http`.

**Config file:**
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "memory-unified": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "$MEMORY_MCP_URL",
        "--allow-http"
      ]
    }
  }
}
```

Requires Node.js. Fully quit Claude Desktop (⌘Q on macOS) and reopen. Logs:
`~/Library/Logs/Claude/mcp-server-memory-unified.log`.

## 4. LMStudio (0.3.9+)

Native HTTP MCP:

1. `Settings` → `Developer` → `Model Context Protocol`.
2. Enable MCP, add server with URL `$MEMORY_MCP_URL`.
3. Transport: `streamable-http`.

For older versions, use the `mcp-remote` bridge like Claude Desktop.

## 5. ChatGPT / OpenAI Chat

ChatGPT does not speak MCP directly. Two paths:

**A — Custom GPT + Actions (needs public HTTPS):**
1. Wrap the MCP tools as an OpenAPI 3.1 service (auth + HTTPS).
2. At [chat.openai.com](https://chat.openai.com), create a GPT →
   `Configure` → `Actions` → paste the OpenAPI schema.
3. Handle HTTPS via reverse proxy (Caddy) and bearer auth in the wrapper.

**B — Bridge to OpenAI Assistants API:**
Use `mcp-openai` or a hand-rolled bridge. Receives function-calls from the
Assistant, translates to JSON-RPC MCP calls.

**Security:** exposing a memory server outside your VPN needs auth (bearer
token) and TLS. The base server ships neither.

## 6. Ollama / llama.cpp / vLLM (local models)

Local models don't speak MCP natively — they only support OpenAI-style function
calling. You need an adapter in your orchestrator:

1. **MCP client in the orchestrator** (LangChain, LlamaIndex, Semantic Kernel,
   or hand-rolled). Use the Python `mcp` library or `@modelcontextprotocol/sdk`
   in JS/TS.
2. **Expose tools as function schemas** — extract names, descriptions, and
   JSON schemas via `tools/list`.
3. **Translate function calls to `tools/call` MCP** and return content to the
   model.

Minimal Python example:

```python
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async with streamablehttp_client("$MEMORY_MCP_URL") as (read, write, _):
    async with ClientSession(read, write) as sess:
        await sess.initialize()
        tools = await sess.list_tools()
        result = await sess.call_tool("unified_search", {"query": "Monitor One"})
        print(result.content[0].text)
```

## 7. Generic HTTP client (any language)

Streamable-HTTP uses JSON-RPC 2.0 over POST with Server-Sent Events for
responses. Minimal handshake:

```bash
# 1. initialize (capture the Mcp-Session-Id response header)
curl -i -X POST $MEMORY_MCP_URL \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"cli","version":"1"}}}'

# 2. notify initialized (same session id, no id field, no response body)
curl -X POST $MEMORY_MCP_URL \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -H "Mcp-Session-Id: <session-id>" \
    -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'

# 3. tools/list
curl -X POST $MEMORY_MCP_URL \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -H "Mcp-Session-Id: <session-id>" \
    -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'

# 4. tools/call — example: save_session
curl -X POST $MEMORY_MCP_URL \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -H "Mcp-Session-Id: <session-id>" \
    -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"save_session","arguments":{"summary":"...","client":"cli","tags":"test"}}}'
```

Responses stream as SSE frames — parse the line starting with `data:` to get
the JSON-RPC result.

## 8. Bootstrap prompt

See `prompts/llm-bootstrap.md` for a copy-pasteable initial system prompt that
teaches any LLM the correct usage patterns.

## Session handoff

Use two clients connected to a disposable knowledge base. In the first client,
call `save_session` with `project`, `summary` and optionally `client` or `tags`.
Include the decision, the next step and a source reference in the summary. In
the second client, call `resume_session` with the same project name. Confirm
that the response includes the checkpoint and its source path. Older sessions
without a project are still available through `read_memory`.

Project labels filter checkpoint lookup within a knowledge base. Use separate
knowledge bases and controlled endpoint access for isolation between clients.

The local pilot ran the real Codex and Hermes applications over a loopback HTTP
endpoint with a disposable base. Codex saved a fictional checkpoint. Hermes
read the checkpoint and its underlying note, then confirmed that a second project
had no checkpoint. The Codex pilot allowed only `save_session` for its temporary
MCP connection. The Hermes pilot selected the configured MCP server by its name
as the toolset and exposed only `resume_session` and `read_note`.

The local regression suite uses disposable bases and a local Git remote.
Run it with the installed MCP environment.

```bash
python -m unittest discover -s tests -v
```
