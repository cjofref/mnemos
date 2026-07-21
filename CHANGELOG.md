# Changelog

All notable changes to memory-mcp are documented here. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/), versioning follows semver.

## [0.2.1] — 2026-07-21

Cross-agent visibility fix. A note written by one client (e.g. Hermes) via
`create_note` was readable by exact name (`read_note`) instantly, but was NOT
discoverable through `unified_search` / `search_obsidian_vault` / `list_notes`
until the nightly reindex regenerated the vault — up to ~24h of invisibility for
any agent that searches instead of knowing the exact note name. `memory/` and
`charlas/` never had this gap because they are raw-scanned; `notes/` was not.

### Fixed

- **`_search_obsidian`** now scans `notes/` directly for files not yet reflected
  in the regenerated vault (deduped against resolved `source_file` paths, so no
  duplicate hits). Fixes both `unified_search` and `search_obsidian_vault`.
- **`_list_obsidian_notes`** now merges in fresh `notes/` files (deduped by
  stem), so `list_notes` enumerates them pre-reindex too.
- Net effect: a `create_note` from any client is searchable/listable by every
  other client the instant the call returns — no reindex wait. Timestamps were
  already solid (every write stamps a TZ-aware `_iso_now()` in the changelog).

## [0.2.0] — 2026-07-20

Reliability / "self-healing" release. The 0.1.0 server was durable on the data
side (nightly reindex + git backup) but the *process* was a single point of
failure: a bare nohup with no supervision, no auto-restart, and no recovery
after a reboot. This release closes that gap and hardens the backup path.

### Added

- **systemd supervision** (`config/memory-mcp.service` + `memory-mcp.sh
  install-service`): `Restart=always` recovers from crashes; user-unit + linger
  recovers after reboot. New `run` subcommand execs the server in the foreground
  for systemd to own; `restart` is now systemd-aware.
- **Per-commit off-machine backup** (`config/git-post-commit.hook` +
  `memory-mcp.sh install-autopush`): pushes every commit in the background, so
  nothing sits un-backed-up in the window between nightly runs. Non-blocking and
  failure-tolerant. Gated by `MEMORY_GIT_AUTOPUSH`.
- **Restore drill** (`scripts/restore-check.sh`): non-destructive — clones the
  remote to a temp dir, verifies the source-of-truth layers, and rebuilds the
  graph from scratch to prove the backup actually restores.
- **Health trend tracking**: the nightly appends a `_audit_memory()` snapshot to
  `memory/health-history.jsonl` and logs an alert when structural problems appear
  (collisions, frozen-layer writes, invalid types) or broken wikilinks regress.
- **`server.py --audit`**: one-line JSON health summary; no server started. The
  audit core was refactored into `_audit_memory()` so the tool and the cron share
  one implementation (no drift).

### Changed

- `LAYER MODEL` + "one canonical note per entity" rule documented in the server's
  MCP instructions docstring.
- `memory-mcp.env.example`: added `MEMORY_GIT_AUTOPUSH`; `MEMORY_INDEX_LOCK`
  default corrected to `/tmp/memory_mcp_index.lock` to match the server default
  so the live server and the nightly cron coordinate on the same lock.
- `install.sh` next-steps now walk through supervision, autopush, and the drill.
- README repo URL updated to `cjofref/mnemos`.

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
