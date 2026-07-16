# Changelog

All notable changes to memory-mcp are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/), versioning follows semver.

## [0.1.0] — 2026-07-16

Initial extraction from a working personal deployment.

### Added

- 23-tool MCP server (`src/memory_mcp/server.py`):
  - **Read (12):** `unified_search`, `memory_stats`, `query_knowledge_graph`,
    `explain_node`, `find_path`, `get_community`, `search_obsidian_vault`,
    `list_notes`, `read_note`, `read_memory`, `read_charlas`, `get_program`.
  - **Write (6):** `append_memory`, `add_charla`, `create_note`, `save_session`,
    `refresh_graph`, `record_mcs`.
  - **Observation (4):** `timeline`, `search_timeline`, `summarize_day`,
    `index_status`.
  - **Correction (1):** `delete_note` (soft-delete → `.trash/`).
- Env-var configuration (`MEMORY_KB_DIR`, `MEMORY_MCP_HOST`, `MEMORY_MCP_PORT`,
  etc.). Nothing hard-coded — see `config/memory-mcp.env.example`.
- TZ-aware ISO 8601 timestamps in every write.
- Append-only `memory/changelog.jsonl` as the single source of truth for the
  timeline.
- `nightly-reindex.sh` — cron-friendly reindex + optional git commit/push.
  Coordinates with live `refresh_graph()` via a shared lock file.
- Log rotation (5 MB threshold, 4 rotations kept).
- `install.sh` (venv + deps + config template) and `update.sh` (git pull +
  restart + smoke test).
- Hermes-format skill (`skills/hermes-memory-mcp/SKILL.md`) and universal
  client docs (`docs/CLIENTS.md`).
- Autoresearch program (Karpathy-inspired) with MCS (Memory Coherence Score)
  logging.

### Design decisions

- **Filesystem as source of truth**, graphify as semantic index on top.
- **Writes always append** — soft-delete only, no destructive edits.
- **Path traversal blocked** in every write tool (basename-only + `Path.resolve()`
  check).
- **Backup via git**, not a bespoke sync — leverages GitHub's free durability.
