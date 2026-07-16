# memory-mcp — Disaster Recovery

The threat model: the machine hosting memory-mcp dies. You want your memory
back on a fresh machine in minutes.

## Recovery steps (memory + tool)

Assumes you followed the nightly-cron + GitHub-backup path in
[QUICKSTART.md](QUICKSTART.md).

```bash
# 1. Restore your memory (files, graph, vault, changelog — all versioned in git)
git clone git@github.com:YOU/YOUR-VAULT.git ~/knowledge-base

# 2. Restore the tool
git clone https://github.com/YOU/memory-mcp.git ~/memory-mcp
bash ~/memory-mcp/scripts/install.sh
# The installer will copy the config template. Point MEMORY_KB_DIR at your
# freshly-cloned knowledge-base.
$EDITOR ~/.config/memory-mcp/memory-mcp.env

# 3. Start the server
bash ~/memory-mcp/scripts/memory-mcp.sh start

# 4. (optional) Re-add the cron
crontab -e
# Paste:
#   TZ=America/Santiago
#   0 3 * * * /usr/bin/env bash $HOME/memory-mcp/scripts/nightly-reindex.sh
```

That's it. The full memory (files, graph, vault, changelog, MCS samples, session
checkpoints) is restored to the state of the last successful nightly push.

## Recovery from a partial failure

### The MCP server won't start

```bash
bash ~/memory-mcp/scripts/memory-mcp.sh logs   # last 50 lines
tail -f /tmp/memory-mcp.log
```

Common causes:
- Port already in use → change `MEMORY_MCP_PORT` in the config.
- Graphify not found → the venv isn't activated. Set `MEMORY_VENV_ACTIVATE` in
  the config to your venv's `activate` path.
- Corrupt `graph.json` → move it aside (`mv graph.json graph.json.bad`), the
  server still starts. Then call `refresh_graph()` to rebuild.

### The nightly cron never runs

```bash
grep CRON /var/log/syslog | tail -20
crontab -l                     # is it there?
systemctl status cron.service  # is cron alive?
```

### `git push` keeps failing in the nightly log

```bash
tail -50 /tmp/memory-mcp-nightly.log | grep -A2 "git push"
```

Common causes:
- SSH auth broken → `ssh -T git@github.com` should say "Hi USERNAME!".
- Remote diverged → someone (or another script) pushed. Investigate before
  `git pull --rebase origin main`.
- Force-push from another host clobbered your history → recover from your
  local commits (they're still on disk in `~/knowledge-base/.git/`).

### The changelog is corrupt (invalid JSON line)

The `timeline()` and `search_timeline()` tools skip invalid lines and keep
going. So corruption doesn't break the system — it just makes those lines
invisible. To repair:

```bash
python3 - <<PY
import json
kb=f"$MEMORY_KB_DIR/memory/changelog.jsonl"
good=[]
with open(kb) as f:
    for i, line in enumerate(f, 1):
        try: json.loads(line); good.append(line)
        except: print(f"skip line {i}: {line!r}")
open(kb+".repaired", "w").writelines(good)
print(f"kept {len(good)} lines → {kb}.repaired — review and rename over the original.")
PY
```

## What is NOT recoverable

- LLM API keys (`GEMINI_API_KEY`, etc.) — those live in your shell env, not
  in the repo. Restore from your password manager.
- The Python venv itself — `install.sh` rebuilds it on the new machine.
- `/tmp/memory-mcp*` logs — ephemeral by design.
- Anything in `.gitignore` (e.g. `graphify-out/2026-*/` snapshots).

## What if the GitHub remote is destroyed?

If both the local machine AND the remote are gone, you have no more copies.
Mitigations:

1. Push to more than one remote (`git remote add mirror <URL>` + a second
   push line in `nightly-reindex.sh`).
2. Use a paid GitHub org with backup/audit tooling.
3. Enable a periodic offsite dump (e.g. rclone the whole `~/knowledge-base/`
   to an S3 bucket weekly).

The tool doesn't ship any of these by default — pick what fits your paranoia
level.
