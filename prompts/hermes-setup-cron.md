# Hermes task template — Set up memory-mcp cron + backup

**Feed this file to a Hermes agent that has shell access.** Replace `${VARS}`
with concrete values for your host before running.

## Placeholders to fill

- `${MEMORY_MCP_HOME}` — where the memory-mcp repo lives on this host.
- `${MEMORY_KB_DIR}` — the knowledge base directory (from your config file).
- `${MEMORY_MCP_URL}` — the URL agents will use, e.g. `http://127.0.0.1:8765/mcp`.
- `${CRON_TZ}` — your locale for cron. Examples: `America/Santiago`, `Europe/Berlin`, `UTC`.
- `${CRON_HOUR}` — hour in 24h format for the nightly. Default: `3`.
- `${GITHUB_REMOTE}` — SSH remote for your vault repo, e.g. `git@github.com:USER/vault.git`.

## Objective

Configure the host so that every night at `${CRON_HOUR}:00 ${CRON_TZ}`:

1. `nightly-reindex.sh` reindexes the graph.
2. It commits new memory locally (author `memory-mcp <memory-mcp@localhost>`).
3. It pushes to `${GITHUB_REMOTE}`.
4. It logs to `/tmp/memory-mcp-nightly.log` with rotation.

Then validate the entire pipeline end-to-end without waiting for the actual
cron time.

## Step 1 — Verify prerequisites

```bash
which python3 && python3 --version   # need 3.10+
which git
which cron || which crond            # cron daemon installed?
ssh -T git@github.com 2>&1 | head -2 # SSH key registered?
ls -d ${MEMORY_MCP_HOME}             # repo cloned?
```

Everything must succeed. If SSH auth fails, set up a key and register it before
continuing.

## Step 2 — Verify the MCP server is up

```bash
bash ${MEMORY_MCP_HOME}/scripts/memory-mcp.sh status
```

If it says "not running", start it:

```bash
bash ${MEMORY_MCP_HOME}/scripts/memory-mcp.sh start
sleep 2
bash ${MEMORY_MCP_HOME}/scripts/memory-mcp.sh status
```

Health check:

```bash
curl -s -o /dev/null -w "HTTP %{http_code}\n" -X POST ${MEMORY_MCP_URL} \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"validate","version":"1"}}}'
```

Expected: `HTTP 200`.

## Step 3 — Wire git remote for the vault (if not done)

```bash
cd ${MEMORY_KB_DIR}
git remote -v                # if 'origin' is missing:
git remote add origin ${GITHUB_REMOTE}
```

## Step 4 — Dry-run the nightly script

```bash
bash ${MEMORY_MCP_HOME}/scripts/nightly-reindex.sh cron:dry-run
tail -30 /tmp/memory-mcp-nightly.log
cat ${MEMORY_KB_DIR}/memory/.index_state.json
tail -1 ${MEMORY_KB_DIR}/memory/changelog.jsonl | python3 -m json.tool
```

Expected in the log's last line:

```
===== <timestamp> END nightly reindex (status=ok duration=Ns pushed=<yes|no>) =====
```

`pushed=yes` means the commit made it to GitHub. `pushed=no` is only OK if
there were no changes since the last push.

Troubleshoot push failures:
- `Permission denied (publickey)` → SSH key issue (see step 1).
- `Updates were rejected` → someone pushed to the remote directly. Investigate,
  then `git pull --rebase origin main`.
- `File X is 100.XX MB` → GitHub blocks >100MB files. Add to `.gitignore` or
  use Git LFS.

## Step 5 — Check current crontab

```bash
crontab -l
```

If a memory-mcp entry is already there, do NOT duplicate. Report and stop.

## Step 6 — Install the cron

```bash
( crontab -l 2>/dev/null; echo ""; \
  echo "# memory-mcp nightly reindex"; \
  echo "TZ=${CRON_TZ}"; \
  echo "0 ${CRON_HOUR} * * * /usr/bin/env bash ${MEMORY_MCP_HOME}/scripts/nightly-reindex.sh"; \
) | crontab -
crontab -l
```

## Step 7 — Verify cron daemon is active

```bash
systemctl status cron.service 2>/dev/null || systemctl status crond.service
```

Must say `active (running)`. If not, `sudo systemctl enable --now cron.service`.

## Step 8 — Persist this task via the MCP

```bash
python3 <<PY
import json, urllib.request
URL = "${MEMORY_MCP_URL}"
def call(payload, sid=None):
    h={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
    if sid: h["Mcp-Session-Id"]=sid
    r=urllib.request.urlopen(urllib.request.Request(URL,data=json.dumps(payload).encode(),headers=h,method="POST"),timeout=30)
    sid=r.headers.get("Mcp-Session-Id") or sid
    for line in r.read().decode().splitlines():
        if line.startswith("data: "):
            return sid, json.loads(line[6:])
    return sid, None
sid,_ = call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"hermes","version":"1"}}})
urllib.request.urlopen(urllib.request.Request(URL,data=json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}).encode(),headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream","Mcp-Session-Id":sid},method="POST"),timeout=5)
_, out = call({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
    "name":"save_session",
    "arguments":{
        "summary":"Nightly cron installed for memory-mcp. Frequency: ${CRON_HOUR}:00 ${CRON_TZ}. Dry-run passed. Backup remote configured.",
        "client":"hermes",
        "tags":"cron,setup,backup"
    }
}}, sid)
print(out["result"]["content"][0]["text"])
PY
```

## Step 9 — Report

Return a short report to the user with:
1. `crontab -l` output showing the new entry.
2. `cat ${MEMORY_KB_DIR}/memory/.index_state.json` showing `status=ok`.
3. Last 3 lines of `/tmp/memory-mcp-nightly.log` showing the successful dry-run.
4. Reminder that real validation happens after the first natural cron run.

## Step 10 (later) — Post-first-run validation

Not to be done during setup. Run this the day after installation:

```bash
grep "nightly_reindex" /tmp/memory-mcp-nightly.log | tail -5
grep "git push" /tmp/memory-mcp-nightly.log | tail -3
cd ${MEMORY_KB_DIR} && git log origin/main..HEAD  # should be empty
cat ${MEMORY_KB_DIR}/memory/.index_state.json     # trigger=cron:nightly, status=ok
```

## Rollback

If anything goes wrong, remove the cron:

```bash
crontab -l | grep -v "memory-mcp\|nightly-reindex.sh\|^TZ=${CRON_TZ}\|^# memory-mcp" | crontab -
crontab -l
```

The `nightly-reindex.sh` script itself remains — you can invoke it manually
whenever you want.
