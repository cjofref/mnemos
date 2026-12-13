# memory-mcp — Configuration reference

Every setting is an environment variable. There is no YAML/TOML config format;
just an `.env` file loaded by the shell scripts. This keeps the surface area
tiny and makes overrides via `env VAR=value ...` trivial.

## Config discovery order

The scripts (`memory-mcp.sh`, `nightly-reindex.sh`) look for the config file in
this order, first match wins:

1. `--config <file>` argument.
2. `$MEMORY_MCP_ENV_FILE` environment variable.
3. `${XDG_CONFIG_HOME}/memory-mcp/memory-mcp.env`.
4. `~/.config/memory-mcp/memory-mcp.env`.
5. Fall through to built-in defaults.

If nothing is found, the scripts run with defaults — you'll get a server bound
to `127.0.0.1:8765` pointing at `~/knowledge-base/`.

## Variables

### Core

| Var | Default | Effect |
|---|---|---|
| `MEMORY_KB_DIR` | `~/knowledge-base` | Root of your memory. Everything else derives. |
| `MEMORY_MCP_HOST` | `127.0.0.1` | Loopback by default. Set an explicit VPN address for remote clients. |
| `MEMORY_MCP_PORT` | `8765` | HTTP port. |
| `MEMORY_MCP_PATH` | `/mcp` | URL path. Rarely needs changing. |
| `MEMORY_MCP_NAME` | `Memory Unified Server` | Shown in the MCP handshake. |

### Runtime files

| Var | Default | Effect |
|---|---|---|
| `MEMORY_MCP_LOG` | `/tmp/memory-mcp.log` | Server stdout/stderr. |
| `MEMORY_MCP_PID` | `/tmp/memory-mcp.pid` | Process ID (used by `stop`). |
| `MEMORY_INDEX_LOCK` | `/tmp/memory_mcp_index.lock` | Persistent OS lock file shared by the server and cron. Configure a distinct path per knowledge base. |
| `MEMORY_NIGHTLY_LOG` | `/tmp/memory-mcp-nightly.log` | Log for the cron script. Auto-rotates at 5 MB. |

### Individual path overrides (advanced)

Set these only if you need to place a specific artifact outside `MEMORY_KB_DIR`:

| Var | Default | Notes |
|---|---|---|
| `MEMORY_GRAPH_JSON` | `$MEMORY_KB_DIR/graphify-out/graph.json` | The graph. |
| `MEMORY_LABELS_JSON` | `$MEMORY_KB_DIR/graphify-out/.graphify_labels.json` | Community labels. |
| `MEMORY_OBSIDIAN_VAULT` | `$MEMORY_KB_DIR/graphify-out/obsidian` | Generated vault. Do NOT edit here — regenerated. |
| `MEMORY_DIR` | `$MEMORY_KB_DIR/memory` | Program + diary + sessions. |
| `MEMORY_CHARLAS_DIR` | `$MEMORY_KB_DIR/charlas` | Talk material. |
| `MEMORY_NOTES_DIR` | `$MEMORY_KB_DIR/notes` | Source notes for the graph. |
| `MEMORY_SESSIONS_DIR` | `$MEMORY_DIR/sessions` | Session checkpoints. |
| `MEMORY_TRASH_DIR` | `$MEMORY_KB_DIR/.trash` | Soft-deleted files. |
| `MEMORY_MCS_LOG` | `$MEMORY_DIR/mcs-log.jsonl` | MCS samples. |
| `MEMORY_CHANGELOG` | `$MEMORY_DIR/changelog.jsonl` | Timeline log. |
| `MEMORY_INDEX_STATE` | `$MEMORY_DIR/.index_state.json` | Last reindex state. |

### Graphify

| Var | Default | Effect |
|---|---|---|
| `MEMORY_GRAPHIFY_BIN` | `graphify` | Binary name/path. |
| `MEMORY_GRAPHIFY_EXTRA_PATH` | *(empty)* | Prepended to `PATH` when running graphify. |
| `MEMORY_VENV_ACTIVATE` | *(empty)* | If set, the control scripts source this before launching. |

### Git backup

| Var | Default | Effect |
|---|---|---|
| `MEMORY_GIT_AUTOCOMMIT` | `1` | Set to `0` to disable the nightly commit + push. |
| `MEMORY_GIT_AUTHOR` | `memory-mcp <memory-mcp@localhost>` | Author string for auto-commits. |

Run recovery with `bash scripts/nightly-reindex.sh --watchdog` using the same configuration as the server. If today's valid index is present, recovery checks the backup and pushes without rebuilding. The index state is in `MEMORY_INDEX_STATE`. The Git backup state, including the revision pushed and status, is stored under the knowledge base's Git directory at `memory-mcp-backup.json`.

Activate this change during a maintenance window. Wait for any old reindex to finish, restart the server and point the scheduled watchdog at the new command. The former PID check and the new OS lock do not coordinate with each other.

## Common recipes

### Local-only (single-machine)

```bash
MEMORY_KB_DIR="$HOME/knowledge-base"
MEMORY_MCP_HOST="127.0.0.1"
MEMORY_MCP_PORT="8765"
```

### Remote access over ZeroTier / Tailscale / other VPN

```bash
MEMORY_KB_DIR="$HOME/knowledge-base"
MEMORY_MCP_HOST="10.144.32.5"     # your VPN IP on this box
MEMORY_MCP_PORT="8765"
```

Also open the port in the firewall for the VPN subnet only.

### Multiple memory profiles on one machine

Point each profile at its own config:

```bash
MEMORY_MCP_ENV_FILE=~/.config/memory-mcp/work.env bash ~/memory-mcp/scripts/memory-mcp.sh start
MEMORY_MCP_ENV_FILE=~/.config/memory-mcp/personal.env bash ~/memory-mcp/scripts/memory-mcp.sh start
```

Each profile sets a different `MEMORY_KB_DIR`, `MEMORY_MCP_PORT`, `MEMORY_MCP_PID`,
and `MEMORY_MCP_LOG` so they run side by side.
