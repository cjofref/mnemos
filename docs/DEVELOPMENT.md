# memory-mcp — Development notes

For contributors and future maintainers.

## Layout invariants

- `src/memory_mcp/server.py` is a single-file FastMCP server. It is intentionally
  monolithic for now — refactor into modules only when the file exceeds ~1500
  lines OR when we grow more than one runtime target (e.g. stdio-only variant).
- Every write tool must end with `_append_changelog(...)` so the timeline stays
  the single source of truth for what happened.
- Every path used by any tool must go through `_resolve_under(root, filename)`
  which enforces basename-only + `Path.resolve()` containment. No absolute
  paths, no `..` traversal.
- Timestamps are TZ-aware via `_iso_now()` — never call `datetime.now()`
  directly for user-facing values.

## Adding a new tool

1. Add the `@mcp.tool()` function in `server.py`. Keep the docstring in the
   "Args:" format so FastMCP auto-generates the JSON schema.
2. Append a `_append_changelog("your_tool", target, bytes_written, summary,
   extra)` call at the end of the happy path.
3. Update the `_SERVER_INSTRUCTIONS` string so LLMs know when to call it.
4. Update `docs/CLIENTS.md` and `skills/hermes-memory-mcp/SKILL.md` tool
   tables.
5. Bump `VERSION` (patch for backwards-compatible additions).
6. Add a `CHANGELOG.md` entry.

## Removing / renaming a tool

Breaking change. Bump the minor (before 1.0) or major (after 1.0). Note in
`CHANGELOG.md` under a `### Breaking` heading, and mention the migration path.

## Running tests

Currently there is only a smoke test:

```bash
bash tests/smoke_test.sh
```

It expects the server to be running locally. Extend it with real assertions
before v1.0.

## Coding style

- Python: PEP 8, 4-space indent, type hints where they help.
- Bash: `set -eu` (or `set -u` if `-e` conflicts with the flow). Quote all
  variables. Comment intent, not mechanics.
- Comments: only when the *why* is non-obvious. No "increment counter" comments.

## Release checklist

1. Bump `VERSION`.
2. Update `CHANGELOG.md` — move `## [Unreleased]` items to a new dated section.
3. Commit with message `release: vX.Y.Z`.
4. `git tag -a vX.Y.Z -m "vX.Y.Z"`.
5. Push commit + tag.
6. `update.sh` on downstream deployments picks up automatically.
