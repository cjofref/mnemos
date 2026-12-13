"""Run with the MCP environment: python -m unittest discover -s tests."""

import asyncio
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation


REPO = Path(__file__).resolve().parents[1]


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.kb = self.root / "kb"
        self.kb.mkdir()
        self.lock = self.root / "index.lock"
        fake = self.root / "graphify"
        fake.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\nfrom pathlib import Path\n"
            f"with open({str(self.root / 'calls')!r}, 'a') as f: f.write(sys.argv[1] + '\\n')\n"
            "if sys.argv[1] == os.getenv('FAKE_GRAPHIFY_FAIL'): sys.exit(7)\n"
            "if sys.argv[1] == 'update' and not os.getenv('FAKE_GRAPHIFY_NO_OUTPUT'):\n"
            "    p = Path('graphify-out/graph.json')\n"
            "    p.parent.mkdir(exist_ok=True)\n"
            "    p.write_text('{\"nodes\": [], \"links\": []}')\n"
        )
        fake.chmod(0o755)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("MEMORY_")}
        self.env.update(
            MEMORY_KB_DIR=str(self.kb),
            MEMORY_MCP_ENV_FILE=str(self.root / "absent.env"),
            MEMORY_INDEX_LOCK=str(self.lock),
            MEMORY_GRAPHIFY_BIN=str(fake),
            MEMORY_NIGHTLY_LOG=str(self.root / "nightly.log"),
            MEMORY_GIT_AUTOCOMMIT="0",
            PYTHONDONTWRITEBYTECODE="1",
            PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
        )

    async def call(self, client, tool, arguments, **overrides):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-u", str(REPO / "src/memory_mcp/server.py"), "--transport", "stdio"],
            env=self.env | overrides,
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer, client_info=Implementation(name=client, version="1")) as session:
                await session.initialize()
                return await session.call_tool(tool, arguments)

    def nightly(self, *options, **overrides):
        return subprocess.run(
            ["bash", str(REPO / "scripts/nightly-reindex.sh"), *options],
            env=self.env | overrides, capture_output=True, text=True, timeout=15,
        )

    def test_handoff_between_independent_mcp_clients(self):
        body = "Decisión: elegir B. Pendiente: validar precio. Fuente: [[Piloto]]."

        async def verify():
            written = await self.call("Codex", "save_session", {
                "summary": body, "client": "codex", "project": "Piloto",
            })
            self.assertFalse(written.isError)
            found = await self.call("Hermes", "resume_session", {"project": "PILOTO"})
            self.assertFalse(found.isError)
            self.assertIn(body, found.content[0].text)
            self.assertIn("[source: memory/sessions/", found.content[0].text)
            unrelated = await self.call("Hermes", "resume_session", {"project": "Otro"})
            self.assertEqual(unrelated.content[0].text, "No saved checkpoint for this project.")
            other_kb = self.root / "isolated"
            other_kb.mkdir()
            isolated = await self.call("Hermes", "resume_session", {"project": "Piloto"}, MEMORY_KB_DIR=str(other_kb))
            self.assertNotIn(body, isolated.content[0].text)

        asyncio.run(verify())

    def test_cron_and_mcp_share_the_same_lock(self):
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = asyncio.run(self.call("Codex", "refresh_graph", {}))
            self.assertIn("already running", result.content[0].text)
            self.assertEqual(self.nightly().returncode, 0)
            self.assertFalse((self.root / "calls").exists())
        self.assertTrue(self.lock.exists())

    def test_failed_index_is_retried_on_the_same_day(self):
        failure = self.nightly(FAKE_GRAPHIFY_NO_OUTPUT="1")
        self.assertNotEqual(failure.returncode, 0)
        state = self.kb / "memory/.index_state.json"
        self.assertEqual(json.loads(state.read_text())["status"], "error")
        retry = self.nightly("--watchdog")
        self.assertEqual(retry.returncode, 0)
        self.assertEqual(json.loads(state.read_text())["status"], "ok")

    def test_manual_index_stops_when_graphify_fails(self):
        result = asyncio.run(self.call("Codex", "refresh_graph", {}, FAKE_GRAPHIFY_FAIL="update"))
        self.assertTrue(result.isError)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["update"])
        state = self.kb / "memory/.index_state.json"
        self.assertEqual(json.loads(state.read_text())["status"], "error")

    def test_watchdog_retries_backup_without_rebuilding_graph(self):
        def git(*args, cwd=self.kb):
            return subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True, check=True)

        git("init", "-b", "main")
        git("config", "user.name", "Memory test")
        git("config", "user.email", "memory@example.test")
        git("remote", "add", "origin", str(self.root / "missing.git"))
        failed = self.nightly(MEMORY_GIT_AUTOCOMMIT="1")
        self.assertNotEqual(failed.returncode, 0)
        backup = self.kb / ".git/memory-mcp-backup.json"
        self.assertEqual(json.loads(backup.read_text())["status"], "error")
        calls = (self.root / "calls").read_text()
        remote = self.root / "backup.git"
        git("init", "--bare", str(remote), cwd=self.root)
        git("remote", "set-url", "origin", str(remote))
        retry = self.nightly("--watchdog", MEMORY_GIT_AUTOCOMMIT="1")
        self.assertEqual(retry.returncode, 0)
        self.assertEqual((self.root / "calls").read_text(), calls)
        self.assertEqual(json.loads(backup.read_text())["status"], "ok")
        self.assertEqual(git("rev-parse", "HEAD").stdout, git("rev-parse", "refs/heads/main", cwd=remote).stdout)
