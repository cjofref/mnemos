# memory-mcp

A portable **Model Context Protocol** server that gives any LLM client durable
read/write access to a personal knowledge system: a [graphify](https://pypi.org/project/graphifyy/)
knowledge graph, an Obsidian vault, per-day memory files, per-session checkpoints,
a full-text changelog with TZ-aware timestamps, and a nightly reindex + backup
cron.

**Status:** early — v0.2.0. API stable enough to depend on, but expect additions.

---

## What you get

- **23 MCP tools** covering read, write, correction, and audit of your memory.
- **A single HTTP endpoint** (`streamable-http`) — one server for Claude Code,
  Claude Desktop, LMStudio, ChatGPT bridges, Openclaw, Hermes, and any custom
  agent.
- **A changelog + timeline** so you can ask "what did I capture on 2026-07-01?"
  and get an answer in one call.
- **A nightly reindex** script (`nightly-reindex.sh`) that runs graphify, updates
  the graph + Obsidian vault, commits, pushes to GitHub as a free off-machine
  backup, and records a health snapshot for trend tracking.
- **Self-healing runtime** — a systemd unit (`install-service`) restarts the
  server on crash and after reboot; a `post-commit` hook (`install-autopush`)
  pushes every commit off-machine; `restore-check.sh` proves the backup actually
  restores.
- **Autoresearch loop** hooks (`record_mcs`) inspired by Karpathy's framing —
  the system can measure its own coherence and adjust.

---

## Quick install

```bash
git clone https://github.com/cjofref/mnemos.git ~/memory-mcp
bash ~/memory-mcp/scripts/install.sh
# edit ~/.config/memory-mcp/memory-mcp.env — set MEMORY_KB_DIR at minimum
bash ~/memory-mcp/scripts/memory-mcp.sh install-service   # supervised (recommended)
# or, unsupervised: bash ~/memory-mcp/scripts/memory-mcp.sh start
```

See [docs/QUICKSTART.md](docs/QUICKSTART.md) for the full walk-through, and
[docs/CLIENTS.md](docs/CLIENTS.md) for one-click configs per LLM client.

## Update

```bash
bash ~/memory-mcp/scripts/update.sh
```

Fetches the latest release, pulls new deps, restarts the server, and runs a smoke
test that lists all tools. If it says `OK — 23 tools: ...`, you're on the new
version.

---

## Repository layout

```
memory-mcp/
├── README.md              ← this file
├── LICENSE                ← MIT
├── VERSION                ← semver
├── CHANGELOG.md
├── src/
│   └── memory_mcp/
│       ├── __init__.py
│       └── server.py      ← the 23-tool MCP server (parameterized via env)
├── scripts/
│   ├── install.sh         ← one-shot bootstrap (venv + deps + config)
│   ├── update.sh          ← git pull + restart + smoke test
│   ├── memory-mcp.sh      ← control (run/start/stop/restart/status/logs +
│   │                         install-service / install-autopush)
│   ├── nightly-reindex.sh ← cron script (reindex + commit + push + health snapshot)
│   └── restore-check.sh   ← non-destructive disaster-recovery drill
├── config/
│   ├── memory-mcp.env.example
│   ├── memory-mcp.service ← systemd unit (crash + reboot recovery)
│   ├── git-post-commit.hook ← per-commit off-machine backup
│   └── logrotate.conf.example
├── skills/
│   └── hermes-memory-mcp/
│       └── SKILL.md       ← Hermes-format agent skill
├── prompts/
│   └── llm-bootstrap.md   ← paste-in prompt for any LLM client
├── docs/
│   ├── QUICKSTART.md
│   ├── CLIENTS.md         ← Claude Code / Desktop / LMStudio / ChatGPT / Ollama
│   ├── CONFIG.md          ← every env var explained
│   ├── DISASTER-RECOVERY.md
│   └── DEVELOPMENT.md
└── tests/
    └── smoke_test.sh      ← runs after every update
```

---

## Philosophy

Every write is timestamped and appended to a single changelog. That means:
- **The memory has a timeline you can query.**
- **Nothing gets silently overwritten** — writes append, deletes soft-delete to
  `.trash/`.
- **Graph and vault are derived** — the source of truth is your files.

Backup is git-based. Every night the server commits (`author: memory-mcp`) and
pushes to your remote of choice. If a machine dies, `git clone` restores the
full memory in one command.

---

## Not included

- The `graphifyy` package itself (installed as a dep).
- LLM API keys — you configure Gemini or OpenAI in `graphify install` separately
  if you want semantic doc extraction on top of code AST extraction.
- Your personal data — this repo ships zero content. Bring your own
  `MEMORY_KB_DIR`.

---

## License

MIT. See [LICENSE](LICENSE).
