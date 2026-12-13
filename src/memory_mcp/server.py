#!/usr/bin/env python3
"""
memory_mcp_server.py — Unified Memory MCP Server
================================================
Exposes graphify knowledge graph + Obsidian vault + memory files
as MCP tools via HTTP (StreamableHTTP).

Based on autoresearch principles:
  - Fixed: graphify graph, obsidian vault, memory files
  - Optimizable: query strategy, source priority, caching
  - Metric: Memory Coherence Score (MCS)

Usage:
  python memory_mcp_server.py --port 8765
  Then connect from any MCP client: http://host:8765/mcp

Requirements: mcp, graphify (already in hermes-agent venv)
"""

import os
import re
import time
import json
import fcntl
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from pathlib import Path
from datetime import datetime

# ─── Paths (env-configurable — see docs/CONFIG.md) ──────────────────────
#
# Set MEMORY_KB_DIR to point at your knowledge base root. Everything else
# derives from it. Individual overrides are also honored — useful for tests
# or split-filesystem deployments.
#
def _envpath(key: str, default: Path) -> Path:
    v = os.environ.get(key)
    return Path(v).expanduser().resolve() if v else default

KNOWLEDGE_BASE = _envpath("MEMORY_KB_DIR", (Path.home() / "knowledge-base").resolve())
GRAPH_JSON     = _envpath("MEMORY_GRAPH_JSON",     KNOWLEDGE_BASE / "graphify-out" / "graph.json")
LABELS_JSON    = _envpath("MEMORY_LABELS_JSON",    KNOWLEDGE_BASE / "graphify-out" / ".graphify_labels.json")
OBSIDIAN_VAULT = _envpath("MEMORY_OBSIDIAN_VAULT", KNOWLEDGE_BASE / "graphify-out" / "obsidian")
MEMORY_DIR     = _envpath("MEMORY_DIR",            KNOWLEDGE_BASE / "memory")
CHARLAS_DIR    = _envpath("MEMORY_CHARLAS_DIR",    KNOWLEDGE_BASE / "charlas")
NOTES_DIR      = _envpath("MEMORY_NOTES_DIR",      KNOWLEDGE_BASE / "notes")
SESSIONS_DIR   = _envpath("MEMORY_SESSIONS_DIR",   MEMORY_DIR / "sessions")
DOMAINS_YML    = _envpath("MEMORY_DOMAINS_YML",     MEMORY_DIR / "domains.yml")
TRASH_DIR      = _envpath("MEMORY_TRASH_DIR",      KNOWLEDGE_BASE / ".trash")
MCS_LOG        = _envpath("MEMORY_MCS_LOG",        MEMORY_DIR / "mcs-log.jsonl")
CHANGELOG      = _envpath("MEMORY_CHANGELOG",      MEMORY_DIR / "changelog.jsonl")
INDEX_STATE    = _envpath("MEMORY_INDEX_STATE",    MEMORY_DIR / ".index_state.json")
INDEX_LOCK     = _envpath("MEMORY_INDEX_LOCK",     Path("/tmp/memory_mcp_index.lock"))

# Graphify binary — usually on PATH after `source venv/bin/activate`. Override
# to a specific binary path via MEMORY_GRAPHIFY_BIN, or add extra dirs to
# MEMORY_GRAPHIFY_EXTRA_PATH (colon-separated) so the wrapper can find it.
GRAPHIFY_BIN        = os.environ.get("MEMORY_GRAPHIFY_BIN", "graphify")
GRAPHIFY_EXTRA_PATH = os.environ.get("MEMORY_GRAPHIFY_EXTRA_PATH", "")

# ─── Helpers ─────────────────────────────────────────────────────────────

def _run_graphify(cmd_args: list[str], timeout: int = 30, *, check: bool = False) -> str:
    """Run a graphify CLI command and return stdout."""
    env = dict(os.environ)
    if GRAPHIFY_EXTRA_PATH:
        env["PATH"] = GRAPHIFY_EXTRA_PATH + ":" + env.get("PATH", "")
    try:
        result = subprocess.run(
            [GRAPHIFY_BIN] + cmd_args,
            capture_output=True, text=True, timeout=timeout,
            cwd=str(KNOWLEDGE_BASE),
            env=env,
        )
        output = result.stdout.strip() or result.stderr.strip()
        if check and result.returncode:
            raise RuntimeError(f"graphify {cmd_args[0]} exited {result.returncode}: {output[-500:]}")
        return output
    except FileNotFoundError:
        if check:
            raise
        return (
            f"Error: '{GRAPHIFY_BIN}' not found on PATH. Set MEMORY_GRAPHIFY_BIN to "
            "an absolute path or MEMORY_GRAPHIFY_EXTRA_PATH to a directory containing it."
        )
    except Exception as e:
        if check:
            raise
        return f"Error: {e}"


def _load_graph_stats() -> dict:
    """Load basic graph stats from graph.json."""
    try:
        with open(GRAPH_JSON) as f:
            g = json.load(f)
        if not isinstance(g.get("nodes"), list) or not isinstance(g.get("links"), list):
            raise ValueError("expected nodes and links arrays")
        communities = set()
        for node in g.get("nodes", []):
            c = node.get("community")
            if c is not None:
                communities.add(c)
        return {
            "nodes": len(g.get("nodes", [])),
            "edges": len(g.get("links", [])),
            "communities": len(communities),
            "labels_loaded": LABELS_JSON.exists(),
        }
    except Exception as e:
        return {"error": str(e), "nodes": 0, "edges": 0, "communities": 0}


def _load_labels() -> dict:
    """Load community labels."""
    if LABELS_JSON.exists():
        with open(LABELS_JSON) as f:
            return json.load(f)
    return {}


def _list_obsidian_notes(pattern: str | None = None) -> list[dict]:
    """List obsidian vault notes, optionally filtered.

    Includes freshly written notes/ files the nightly reindex hasn't folded into
    the regenerated vault yet (deduped by stem), so a note is enumerable by any
    agent the instant create_note returns — consistent with search visibility."""
    notes = []
    seen_names: set[str] = set()
    for md_file in sorted(OBSIDIAN_VAULT.glob("*.md")):
        if md_file.name.startswith("_COMMUNITY_"):
            continue
        name = md_file.stem
        if pattern and pattern.lower() not in name.lower():
            continue
        stat = md_file.stat()
        seen_names.add(name.lower())
        notes.append({
            "name": name,
            "path": str(md_file),
            "size_kb": round(stat.st_size / 1024, 1),
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        })

    # Fresh notes/ not yet reflected in the regenerated vault (pre-reindex).
    if NOTES_DIR.exists():
        for note_file in sorted(NOTES_DIR.rglob("*.md")):
            name = note_file.stem
            if name.lower() in seen_names:
                continue
            if pattern and pattern.lower() not in name.lower():
                continue
            seen_names.add(name.lower())
            stat = note_file.stat()
            notes.append({
                "name": name,
                "path": str(note_file),
                "size_kb": round(stat.st_size / 1024, 1),
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
    return notes


# Vault nodes are relationship stubs (frontmatter + wikilinks). The prose lives
# in the source file named by the `source_file:` frontmatter key. These helpers
# bridge a node back to that canonical content so reads/searches see the body,
# not just the connections. Source of truth stays the original file — nothing is
# duplicated into the vault (which refresh_graph regenerates nightly).
_SOURCE_FILE_RE = re.compile(r'^source_file:\s*["\']?(.+?)["\']?\s*$', re.MULTILINE)


def _node_source_path(md_file: Path) -> Path | None:
    """Resolve a vault node's `source_file:` frontmatter to a real file under the KB.

    Returns None if there is no source_file, it can't be resolved, or it would
    escape KNOWLEDGE_BASE (path-traversal guard)."""
    try:
        head = md_file.read_text(encoding="utf-8")[:800]
    except Exception:
        return None
    m = _SOURCE_FILE_RE.search(head)
    if not m:
        return None
    rel = m.group(1).strip().strip('"\'')
    if not rel:
        return None
    cand = (KNOWLEDGE_BASE / rel).resolve()
    try:
        cand.relative_to(KNOWLEDGE_BASE)  # containment check
    except ValueError:
        return None
    return cand if cand.exists() and cand.is_file() else None


def _connections_block(stub: str) -> str:
    """Extract just the `## Connections` section (+ tags) from a vault stub."""
    out, capturing = [], False
    for l in stub.split("\n"):
        s = l.strip()
        if s.startswith("## Connections"):
            capturing = True
        if capturing:
            if s.startswith("## ") and "Connections" not in s:
                break
            out.append(l)
    return "\n".join(out).strip()


def _contained_file(root: Path, name: str) -> Path | None:
    """Allow relative Markdown paths, including sessions, inside the requested layer."""
    candidate = Path(name)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    root = root.resolve()
    path = (root / name).resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


def _read_obsidian_note(name: str) -> str:
    """Read a note by name, always preferring real content over the vault stub.

    Priority: (1) curated notes/ (editorial layer — authoritative), (2) a vault
    node with its `source_file:` content spliced in, (3) the vault stub alone."""
    # 1) Curated source in notes/ (highest priority — the editorial layer)
    if NOTES_DIR.exists():
        candidate = _contained_file(NOTES_DIR, name if name.endswith(".md") else f"{name}.md")
        if candidate:
            return f"[source: notes/{candidate.name}]\n\n" + candidate.read_text(encoding="utf-8")
        for f in NOTES_DIR.rglob("*.md"):
            if name.lower() in f.stem.lower() and _contained_file(NOTES_DIR, str(f.relative_to(NOTES_DIR))):
                return f"[source: notes/{f.relative_to(NOTES_DIR)}]\n\n" + f.read_text(encoding="utf-8")

    # 2) Vault node — locate the stub, then splice in canonical source_file content
    md_file = _contained_file(OBSIDIAN_VAULT, name if name.endswith(".md") else f"{name}.md")
    if md_file is None:
        for f in OBSIDIAN_VAULT.glob("*.md"):
            if name.lower() in f.stem.lower() and (md_file := _contained_file(OBSIDIAN_VAULT, f.name)):
                break
    if md_file is not None:
        stub = md_file.read_text(encoding="utf-8")
        src = _node_source_path(md_file)
        if src:
            body = src.read_text(encoding="utf-8")
            conns = _connections_block(stub)
            rel = src.relative_to(KNOWLEDGE_BASE)
            tail = f"\n\n---\n### Graph connections (vault node: {md_file.stem})\n\n{conns}" if conns else ""
            return f"[source: {rel}]\n\n{body}{tail}"
        return f"[source: vault stub]\n\n{stub}"

    return f"Note '{name}' not found in notes/ nor vault."


def _search_obsidian(query: str) -> list[dict]:
    """Full-text search across vault nodes AND their resolved source content.

    Each source file is searched once (deduped by path) so `_N` chunk/reference
    nodes that share a source don't spam duplicate hits.

    Freshly written notes/ files that the nightly reindex hasn't folded into the
    regenerated vault yet are scanned directly (see the second loop). That makes a
    note discoverable by ANY agent the instant create_note returns — without
    waiting for the Ciclo de Sueño — so notes/ behaves like memory/ and charlas/,
    which are already raw-scanned for discovery."""
    q = query.lower()
    results = []
    seen_sources: set[str] = set()
    for md_file in sorted(OBSIDIAN_VAULT.glob("*.md")):
        if md_file.name.startswith("_COMMUNITY_"):
            continue
        try:
            stub = md_file.read_text(encoding="utf-8")
        except Exception:
            continue
        text = stub
        src_label = None
        src = _node_source_path(md_file)
        if src:
            key = str(src)
            if key not in seen_sources:  # first node to carry this source wins
                seen_sources.add(key)
                try:
                    text = stub + "\n" + src.read_text(encoding="utf-8")
                    src_label = str(src.relative_to(KNOWLEDGE_BASE))
                except Exception:
                    pass
        if q in text.lower():
            matches = [l.strip() for l in text.split("\n") if q in l.lower()]
            results.append({
                "name": md_file.stem,
                "source": src_label,
                "match_count": len(matches),
                "snippets": matches[:5],
            })

    # Pre-reindex visibility: scan notes/ (editorial source of truth) directly.
    # A note already reflected by a vault stub was captured above via its
    # source_file and is in seen_sources, so we skip it — no duplicate hits.
    # A note the nightly reindex hasn't seen yet has no stub, so it only surfaces
    # here. Worst case on a dedup miss is a harmless duplicate hit, never a miss.
    if NOTES_DIR.exists():
        for note_file in sorted(NOTES_DIR.rglob("*.md")):
            key = str(note_file.resolve())
            if key in seen_sources:
                continue
            seen_sources.add(key)
            try:
                text = note_file.read_text(encoding="utf-8")
            except Exception:
                continue
            if q in text.lower():
                matches = [l.strip() for l in text.split("\n") if q in l.lower()]
                results.append({
                    "name": note_file.stem,
                    "source": str(note_file.relative_to(KNOWLEDGE_BASE)),
                    "match_count": len(matches),
                    "snippets": matches[:5],
                })

    return sorted(results, key=lambda r: r["match_count"], reverse=True)


def _read_memory_file(name: str | None = None) -> str:
    """Read memory/*.md files. Includes sessions/ subdirectory."""
    if name:
        # Try direct match first, then rglob for subdirs (e.g. sessions/YYYY-MM-DD.md)
        candidate = _contained_file(MEMORY_DIR, name if name.endswith(".md") else f"{name}.md")
        if candidate:
            return candidate.read_text(encoding="utf-8")
        for f in MEMORY_DIR.rglob("*.md"):
            if f.name == name or f.name == f"{name}.md" or f.stem == name:
                candidate = _contained_file(MEMORY_DIR, str(f.relative_to(MEMORY_DIR)))
                if candidate:
                    return candidate.read_text(encoding="utf-8")
        return f"Memory file '{name}' not found."
    # List all — include subdirs, show relative path
    if not MEMORY_DIR.exists():
        return "No memory files."
    files = sorted(MEMORY_DIR.rglob("*.md"))
    return "\n".join(
        f"- {f.relative_to(MEMORY_DIR)} ({f.stat().st_size} bytes)" for f in files
    ) or "No memory files."


def _read_charlas(name: str | None = None) -> str:
    """Read charlas/*.md files."""
    if name:
        f = _contained_file(CHARLAS_DIR, name if name.endswith(".md") else f"{name}.md")
        if f:
            return f.read_text(encoding="utf-8")
        return f"Charlas file '{name}' not found."
    files = sorted(CHARLAS_DIR.glob("*.md")) if CHARLAS_DIR.exists() else []
    return "\n".join(f"- {f.name} ({f.stat().st_size} bytes)" for f in files) or "No charlas files."


def _program_md() -> str:
    """Read the memory program.md (autoresearch style)."""
    f = MEMORY_DIR / "program.md"
    if f.exists():
        return f.read_text(encoding="utf-8")
    return "No program.md found. Run memory setup first."


# ─── Write helpers ───────────────────────────────────────────────────────

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\- áéíóúñÁÉÍÓÚÑüÜ]")


def _iso_now() -> str:
    """Timezone-aware ISO 8601 timestamp with local offset (e.g. 2026-07-16T11:21:02-03:00)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _append_changelog(tool: str, target: str, bytes_written: int = 0, summary: str = "", extra: dict | None = None) -> None:
    """Non-blocking append of a write event to the timeline. Failures never break the caller."""
    entry = {
        "timestamp": _iso_now(),
        "tool": tool,
        "target": target,
        "bytes": int(bytes_written or 0),
        "summary": (summary or "")[:240],
    }
    if extra:
        entry.update(extra)
    try:
        CHANGELOG.parent.mkdir(parents=True, exist_ok=True)
        with open(CHANGELOG, "a", encoding="utf-8") as fp:
            fp.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _write_index_state(status: str, duration_sec: float, trigger: str = "manual", error: str = "") -> None:
    state = {
        "last_run": _iso_now(),
        "status": status,
        "trigger": trigger,
        "duration_sec": round(float(duration_sec), 2),
        "graph_stats": _load_graph_stats(),
    }
    if error:
        state["error"] = error[:500]
    INDEX_STATE.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=INDEX_STATE.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(state, stream, indent=2, ensure_ascii=False)
            stream.close()
            temp.replace(INDEX_STATE)
        finally:
            temp.unlink(missing_ok=True)


def _safe_filename(name: str) -> str:
    """Sanitize a filename: strip path components and disallow control chars."""
    name = os.path.basename(name or "").strip()
    name = _SAFE_NAME_RE.sub("", name)
    return name


def _resolve_under(root: Path, filename: str, default_ext: str = ".md") -> Path | None:
    """Resolve `filename` inside `root`, refusing traversal outside the root."""
    if not filename:
        return None
    safe = _safe_filename(filename)
    if not safe:
        return None
    if not safe.endswith(default_ext):
        safe = safe + default_ext
    candidate = (root / safe).resolve()
    root_r = root.resolve()
    if root_r != candidate and root_r not in candidate.parents:
        return None
    return candidate


def _append_markdown(path: Path, content: str, title: str | None) -> str:
    """Append markdown content, adding a header block. Never overwrites."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = _iso_now()
    if path.exists() and path.stat().st_size > 0:
        header = f"\n\n---\n\n## {title} — {ts}\n\n" if title else f"\n\n---\n\n_{ts}_\n\n"
    else:
        first = title or path.stem
        header = f"# {first}\n\n_Created: {ts}_\n\n"
    with open(path, "a", encoding="utf-8") as fp:
        fp.write(header + content.rstrip() + "\n")
    return f"Appended {len(content)} chars to {path.relative_to(KNOWLEDGE_BASE)} (total: {path.stat().st_size} bytes)"


# ─── MCP Server ──────────────────────────────────────────────────────────

from mcp.server.fastmcp import FastMCP

_SERVER_INSTRUCTIONS = """Memory Unified Server — durable read/write over a knowledge system
(graphify graph + Obsidian vault + memory/*.md + charlas/*.md + notes/*.md).

THE STANDARD: all writes follow `memory/STANDARD.md` (read it once via read_memory("STANDARD")).
Core principle — Cristóbal NEVER starts from scratch; he builds on the same base.
So: ALWAYS `unified_search` before creating, and EXTEND what exists instead of
duplicating. Preserve the WHY, not just the WHAT. Connect everything with
[[wikilinks]] + provenance so any agent can trace what was done and why. Never
silently overwrite a conflicting fact — leave it for the nightly Ciclo de Sueño
to raise with Cristóbal.

LAYER MODEL (dónde vive cada cosa — mantén el orden):
  · notes/    → la ÚNICA nota canónica por entidad/concepto durable (person, company,
                project, rock, process…). Editable, fuente de verdad. create_note.
  · memory/   → hechos/decisiones/aprendizajes fechados (YYYY-MM-DD.md). append_memory.
  · charlas/  → material para charlas. add_charla.
  · minionvault-active/, markdown/, raw/, transcripts/, prompts/ → ARCHIVO congelado
                (se indexa, solo lectura, historia; NO se escribe nada nuevo ahí).
  · minionvault-active/_cold/ → entidades ya promovidas a notes/: trackeadas en git pero
                FUERA del grafo (.graphifyignore). Nunca cuenta como colisión con notes/.
  · graphify-out/ → DERIVADO (grafo + vault). Nunca editar a mano; refresh_graph lo regenera.
REGLA DE ORO: una entidad = una nota canónica en notes/. Para variantes de nombre usa
`aliases`, NO notas nuevas. Para promover una entidad congelada a notes/, ver STANDARD.md
§1 (create_note → git mv original a _cold/ → refresh_graph).

Every write is logged with a TZ-aware timestamp in `memory/changelog.jsonl` — the
timeline() tool reads that to answer historical questions. The graph auto-reindexes
each night (Ciclo de Sueño, Chile time); index_status() reports the last run.

READ FIRST — before answering anything that needs prior knowledge:
  1. Always start with `unified_search(query)`. It covers graph + vault + memory + charlas at once.
  2. Drill down only if insufficient: `query_knowledge_graph`, `explain_node`, `find_path`,
     `search_obsidian_vault`, `read_note`, `read_memory`, `read_charlas`, `get_program`.

WRITE WHEN durable information appears (NOT every turn — be selective):
  - Fact / decision / learning worth remembering across sessions →
      `append_memory(content, title)`  (defaults to today's YYYY-MM-DD.md).
  - NEW named entity or concept worth indexing in the graph → (only after
      `unified_search` confirms it doesn't already exist — else extend that one)
      `create_note(name, content, type=…, tags=…, source=…, related=…)` then `refresh_graph()`.
      Pass `type` (STANDARD §3.1) and `source`/`related` so the note is traceable.
  - Material for talks/presentations →
      `add_charla(content, title)`.
  - End of a substantive session →
      `save_session(summary, client, tags, project)`. Include the decision, rationale,
      next step and note references. Use the same project name in
      `resume_session(project)` when continuing from another client.
  - If the query required 3+ turns to answer correctly →
      `record_mcs(question, turns, precision='low', sources, notes)` for the autoresearch loop.

OBSERVE / AUDIT:
  - `timeline(from_date, to_date, tool_filter, limit)` — chronological view of every write.
    Answers: "what happened on YYYY-MM-DD?", "when did we last touch topic X?".
  - `search_timeline(query, from_date, to_date, limit)` — full-text over changelog
    (matches inside tool/target/summary). Use when you know a keyword but not a date.
  - `summarize_day(date, save=False)` — heuristic day summary grouped by tool.
    Set save=True to persist to notes/day-YYYY-MM-DD.md so it enters the graph.
  - `index_status()` — last graph reindex report (timestamp, duration, status, trigger).
    Call this BEFORE a manual refresh_graph to avoid duplicate work right after the cron.
  - `memory_health()` — audit conformance to STANDARD.md (orphan notes, missing
    frontmatter, broken wikilinks, layer collisions, stale index). Read-only.

CORRECT / DELETE:
  - `delete_note(target, reason)` — soft-delete inside memory/, charlas/, or notes/.
    Files move to `.trash/` (reversible). Never edits the changelog history — the
    delete event is a new entry. Confirm intent with the user before calling.

HOW GRAPHIFY REPRESENTS THE DATA (avoids false "duplicate" alarms):
  - Each source document becomes ONE `Name.md` node (its canonical representation).
    Internal headings and every `[[wikilink]]` mention become chunk/reference nodes
    with a `_N` suffix (e.g. `Cristóbal Jofré_1.md`). These are NOT duplicates —
    they encode structure and cross-references. Treat all `_N` variants as ONE entity;
    use `explain_node("Name")` or `unified_search` to merge views.
  - `read_note` and `search_obsidian_vault` now splice in the node's `source_file:`
    content automatically — you get the real body, not just the wikilink stub.
  - The `notes/` folder is the CURATED / EDITORIAL layer; when a canonical note
    exists there it OVERRIDES older auto-generated content. The "Memoria Maestra "
    note (in notes/) is the top-level golden rule for the personal profile.

RULES:
  - Do NOT call `refresh_graph()` on every turn — it takes 30-120s.
  - File names are basename-only; path traversal is blocked. Never pass absolute paths or `..`.
  - `create_note` refuses to overwrite by default. Ask before setting `overwrite=true`.
  - `graphify-out/obsidian/` is regenerated by `refresh_graph`; never write to it directly.
  - When a user teaches you something new, PREFER writing it down over just remembering it in the conversation.

FILOSOFÍA: this system runs an autoresearch loop (see `get_program()`). Its metric is
MCS = relevant-info / turns-needed. Every write helps future MCS; every low-MCS turn should
be logged with `record_mcs` so the strategy layer can improve."""

mcp = FastMCP(
    name=os.environ.get("MEMORY_MCP_NAME", "Memory Unified Server"),
    instructions=_SERVER_INSTRUCTIONS,
    host=os.environ.get("MEMORY_MCP_HOST", "127.0.0.1"),
    port=int(os.environ.get("MEMORY_MCP_PORT", "8765")),
    streamable_http_path=os.environ.get("MEMORY_MCP_PATH", "/mcp"),
)

@mcp.tool()
def query_knowledge_graph(question: str, mode: str = "bfs", depth: int = 3, token_budget: int = 2000) -> str:
    """Query the knowledge graph (graphify). Returns relevant nodes and edges.
    
    Args:
        question: Natural language question or keywords
        mode: 'bfs' for broad context, 'dfs' to trace a specific path
        depth: Traversal depth (1-6)
        token_budget: Max output tokens
    """
    args = ["query", question, f"--{mode}", f"--budget", str(token_budget),
            "--graph", str(GRAPH_JSON)]
    return _run_graphify(args)


@mcp.tool()
def explain_node(label: str) -> str:
    """Get full details of a specific node and its direct connections.
    
    Args:
        label: Node label or ID to look up (e.g. 'Monitor One', 'Agrosuper')
    """
    return _run_graphify(["explain", label, "--graph", str(GRAPH_JSON)])


@mcp.tool()
def find_path(source: str, target: str, max_hops: int = 8) -> str:
    """Find the shortest path between two concepts in the knowledge graph.
    
    Args:
        source: Starting concept (e.g. 'Monitor One')
        target: Target concept (e.g. 'Agrosuper')
        max_hops: Maximum hops to consider
    """
    return _run_graphify(["path", source, target, "--graph", str(GRAPH_JSON)])


@mcp.tool()
def get_community(community_id: int) -> str:
    """Get all nodes in a specific community by its numeric ID.
    
    Args:
        community_id: Community ID (0-indexed by size). Use memory_stats() to see labels.
    """
    args = ["--graph", str(GRAPH_JSON)]
    # Use graphify explain on the community
    labels = _load_labels()
    cid_str = str(community_id)
    if cid_str in labels:
        return f"Community {community_id}: {labels[cid_str]}\n\n" + _run_graphify(
            ["query", f"Show all nodes in community {community_id}", "--bfs",
             "--graph", str(GRAPH_JSON), "--budget", "3000"])
    return _run_graphify(
        ["query", f"Show all nodes in community {community_id}", "--bfs",
         "--graph", str(GRAPH_JSON), "--budget", "3000"])


@mcp.tool()
def memory_stats() -> str:
    """Get unified memory statistics: graph, vault, memory files, charlas."""
    graph = _load_graph_stats()
    labels = _load_labels()
    notes = _list_obsidian_notes()
    mem_files = sorted(MEMORY_DIR.glob("*.md")) if MEMORY_DIR.exists() else []
    charlas_files = sorted(CHARLAS_DIR.glob("*.md")) if CHARLAS_DIR.exists() else []
    
    lines = [
        "# Memory System Stats",
        "",
        "## Knowledge Graph",
        f"- Nodes: {graph.get('nodes', '?')}",
        f"- Edges: {graph.get('edges', '?')}",
        f"- Communities: {graph.get('communities', '?')}",
        f"- Labels: {'✅ ' + str(len(labels)) if labels else '❌ none'}",
    ]
    if labels:
        lines.append("- Community labels:")
        for cid, name in sorted(labels.items(), key=lambda x: int(x[0])):
            lines.append(f"  - [{cid}] {name}")
    
    lines += [
        "",
        "## Obsidian Vault",
        f"- Notes: {len(notes)}",
        f"- Vault path: {OBSIDIAN_VAULT}",
        "",
        "## Memory Files",
    ]
    for f in mem_files:
        lines.append(f"- {f.name}")
    if not mem_files:
        lines.append("- (none)")
    
    lines += ["", "## Charlas", ""]
    for f in charlas_files:
        lines.append(f"- {f.name}")
    if not charlas_files:
        lines.append("- (none)")
    
    lines += ["", "## Program", f"- {MEMORY_DIR / 'program.md'} {'✅' if (MEMORY_DIR / 'program.md').exists() else '❌'}"]

    # User-created notes (source docs for the graph)
    user_notes = sorted(NOTES_DIR.glob("*.md")) if NOTES_DIR.exists() else []
    lines += ["", "## User Notes (notes/)"]
    for f in user_notes:
        lines.append(f"- {f.name}")
    if not user_notes:
        lines.append("- (none)")

    # Session checkpoints
    session_files = sorted(SESSIONS_DIR.glob("*.md")) if SESSIONS_DIR.exists() else []
    lines += ["", f"## Session checkpoints ({len(session_files)})"]
    for f in session_files[-5:]:
        lines.append(f"- {f.name}")

    # MCS log
    mcs_count = 0
    if MCS_LOG.exists():
        try:
            mcs_count = sum(1 for _ in open(MCS_LOG, encoding="utf-8"))
        except Exception:
            pass
    lines += ["", f"## MCS log", f"- Samples: {mcs_count}"]

    return "\n".join(lines)


@mcp.tool()
def search_obsidian_vault(query: str) -> str:
    """Full-text search across all Obsidian vault notes.
    
    Args:
        query: Search term (case-insensitive)
    """
    results = _search_obsidian(query)
    if not results:
        return f"No results for '{query}' in vault."
    
    lines = [f"# Search results for '{query}' ({len(results)} matches)", ""]
    for r in results[:10]:
        src = f" — source: `{r['source']}`" if r.get("source") else ""
        lines.append(f"## {r['name']} ({r['match_count']} matches){src}")
        for s in r['snippets'][:3]:
            lines.append(f"  - {s[:200]}")
        lines.append("")
    return "\n".join(lines)


@mcp.tool()
def read_note(name: str) -> str:
    """Read a specific Obsidian vault note by name.
    
    Args:
        name: Note name (case-insensitive partial match, e.g. 'Monitor One')
    """
    return _read_obsidian_note(name)


@mcp.tool()
def list_notes(filter: str = "") -> str:
    """List all notes in the Obsidian vault, optionally filtered.
    
    Args:
        filter: Optional filter string (case-insensitive)
    """
    notes = _list_obsidian_notes(filter if filter else None)
    lines = [f"# Vault Notes ({len(notes)} total)", ""]
    for n in notes:
        lines.append(f"- {n['name']} ({n['size_kb']} KB)")
    return "\n".join(lines)


@mcp.tool()
def list_notes_meta(filter: str = "") -> str:
    """JSON con el frontmatter (domain/sensitivity/type/status) de cada nota en notes/.

    Para el read-back del Memory Command Center (colorear por dominio, dashboards).
    Solo lectura. Devuelve un array JSON de {name, domain, sensitivity, type, status}.
    """
    import json as _json
    out = []
    if NOTES_DIR.exists():
        for f in sorted(NOTES_DIR.rglob("*.md")):
            if filter and filter.lower() not in f.stem.lower():
                continue
            fm: dict = {}
            try:
                text = f.read_text(encoding="utf-8")
                if text.startswith("---"):
                    end = text.find("\n---", 3)
                    if end != -1:
                        for line in text[3:end].split("\n"):
                            mm = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", line.strip())
                            if mm:
                                fm[mm.group(1).lower()] = mm.group(2).strip()
            except Exception:
                pass
            def _fmlist(key):  # parse an inline YAML list "[a, b]" or wikilinks → [names]
                raw = fm.get(key, "")
                raw = raw.strip().lstrip("[").rstrip("]")
                items = []
                for part in raw.split(","):
                    p = part.strip().strip("'\"").strip()
                    p = re.sub(r"^\[\[|\]\]$", "", p).strip()  # [[Wikilink]] → Wikilink
                    if p:
                        items.append(p)
                return items

            att = []
            raw_att = fm.get("attachments", "")
            if raw_att.strip().startswith("["):
                try:
                    att = _json.loads(raw_att)
                except Exception:
                    att = []
            out.append({
                "name": f.stem,
                "domain": (fm.get("domain") or "").lower() or "unclassified",
                "sensitivity": (fm.get("sensitivity") or "").lower(),
                "type": (fm.get("type") or "").lower(),
                "status": (fm.get("status") or "").lower(),
                "related": _fmlist("related"),
                "aliases": _fmlist("aliases"),
                "attachments": att,
            })
    return _json.dumps(out, ensure_ascii=False)


@mcp.tool()
def read_memory(name: str = "") -> str:
    """Read a memory file or list all memory files.
    
    Args:
        name: Optional filename (e.g. '2026-07-16.md'). Empty = list all.
    """
    return _read_memory_file(name if name else None)


@mcp.tool()
def read_charlas(name: str = "") -> str:
    """Read a charlas file or list all charlas files.
    
    Args:
        name: Optional filename (e.g. 'ideas-fundacionales.md'). Empty = list all.
    """
    return _read_charlas(name if name else None)


@mcp.tool()
def get_program() -> str:
    """Read the memory program.md — the 'source code' for the memory optimization loop."""
    return _program_md()


@mcp.tool()
def unified_search(query: str) -> str:
    """Search ALL memory sources simultaneously: graph + vault + memory files + charlas.
    
    Args:
        query: Search term (case-insensitive)
    """
    results = []
    
    # 1. Graphify
    g_result = _run_graphify(["query", query, "--bfs", "--budget", "1000", "--graph", str(GRAPH_JSON)])
    if g_result and "Error" not in g_result:
        results.append(f"## Knowledge Graph\n{g_result[:800]}")
    
    # 2. Obsidian vault
    vault = _search_obsidian(query)
    if vault:
        v_lines = ["## Obsidian Vault", ""]
        for r in vault[:5]:
            v_lines.append(f"- **{r['name']}** ({r['match_count']} matches)")
        results.append("\n".join(v_lines))
    
    # 3. Memory files (recursive: includes sessions/ and any other subdir)
    if MEMORY_DIR.exists():
        mem_matches = []
        for f in MEMORY_DIR.rglob("*.md"):
            try:
                content = f.read_text(encoding="utf-8")
            except Exception:
                continue
            if query.lower() in content.lower():
                mem_matches.append(f"- {f.relative_to(MEMORY_DIR)}")
        if mem_matches:
            results.append("## Memory Files\n" + "\n".join(mem_matches[:8]))
    
    # 4. Charlas
    if CHARLAS_DIR.exists():
        charla_matches = []
        for f in CHARLAS_DIR.glob("*.md"):
            content = f.read_text(encoding="utf-8")
            if query.lower() in content.lower():
                charla_matches.append(f"- {f.name}")
        if charla_matches:
            results.append("## Charlas\n" + "\n".join(charla_matches[:5]))
    
    if not results:
        return f"No results for '{query}' across any memory source."
    
    return f"# Unified Search: '{query}'\n\n" + "\n\n".join(results)


# ─── Write tools (persist things the LLM should not forget) ─────────────

@mcp.tool()
def append_memory(content: str, file: str = "", title: str = "") -> str:
    """Append content to a memory file. Creates the file if new. Never overwrites.

    Use for durable facts, decisions, learnings, or turn-by-turn notes that
    should survive across sessions and clients.

    Args:
        content: Markdown content to append (required, non-empty).
        file: Filename inside memory/. Defaults to today's YYYY-MM-DD.md.
              Path traversal is blocked; only basenames are accepted.
        title: Optional section header for the appended block.
    """
    if not content or not content.strip():
        return "Error: content is empty"
    if not file:
        file = f"{datetime.now().date().isoformat()}.md"
    path = _resolve_under(MEMORY_DIR, file)
    if path is None:
        return f"Error: invalid filename '{file}'"
    result = _append_markdown(path, content, title or None)
    _append_changelog(
        "append_memory",
        str(path.relative_to(KNOWLEDGE_BASE)),
        bytes_written=len(content),
        summary=title or content[:120],
    )
    return result


@mcp.tool()
def add_charla(content: str, file: str = "", title: str = "") -> str:
    """Append an idea or section to a charlas/ file. Creates it if new.

    Use for talk-ready material: framings, one-liners, story beats, references.

    Args:
        content: Markdown content to append (required).
        file: Filename inside charlas/. Defaults to 'ideas-fundacionales.md'.
        title: Optional section header for the appended block.
    """
    if not content or not content.strip():
        return "Error: content is empty"
    if not file:
        file = "ideas-fundacionales.md"
    path = _resolve_under(CHARLAS_DIR, file)
    if path is None:
        return f"Error: invalid filename '{file}'"
    result = _append_markdown(path, content, title or None)
    _append_changelog(
        "add_charla",
        str(path.relative_to(KNOWLEDGE_BASE)),
        bytes_written=len(content),
        summary=title or content[:120],
    )
    return result


# Note standard — see memory/STANDARD.md §3. Valid `type` values for notes/.
VALID_NOTE_TYPES = {
    # entities
    "person", "company", "client", "project", "concept",
    # EOS
    "rock", "issue", "todo", "scorecard", "milestone", "l10", "process", "kpi",
    # temporal / records
    "event", "meeting", "session", "dream",
    # attachments (Memory Command Center) — a stored file, node in the graph
    "document",
}


# ─── Domain / sensitivity registry (Memory Command Center backbone) ──────
#
# Domains are DATA, not code: the registry lives in memory/domains.yml so it can be
# extended without touching the server. The loader is defensive — if the file or
# pyyaml is missing it falls back to the built-in default, so the server never
# fails to start over metadata config. See notes/Memory Command Center.md.

_DEFAULT_DOMAINS = {
    "laboral":  {"label": "Laboral",  "default_sensitivity": "interno", "parent": None, "color": "#4C9AFF"},
    "familiar": {"label": "Familiar", "default_sensitivity": "privado", "parent": None, "color": "#B692F6"},
    "personal": {"label": "Personal", "default_sensitivity": "privado", "parent": None, "color": "#E3B341"},
    "sistema":  {"label": "Sistema",  "default_sensitivity": "interno", "parent": None, "color": "#8899A6"},
}
_DEFAULT_SENSITIVITY = ["publico", "interno", "privado", "restringido"]

# Sentinel domain for un-classified memories (not in the registry). Treated as the
# most conservative sensitivity until reviewed in the Review Inbox.
UNCLASSIFIED = "unclassified"


def _load_domain_registry() -> dict:
    """Read memory/domains.yml → {'domains': {...}, 'sensitivity_levels': [...]}.
    Defensive: falls back to built-in defaults if the file/parser is unavailable."""
    domains = dict(_DEFAULT_DOMAINS)
    levels = list(_DEFAULT_SENSITIVITY)
    try:
        import yaml  # lazy — never block startup on this
        if DOMAINS_YML.exists():
            data = yaml.safe_load(DOMAINS_YML.read_text(encoding="utf-8")) or {}
            if isinstance(data.get("domains"), dict) and data["domains"]:
                domains = data["domains"]
            if isinstance(data.get("sensitivity_levels"), list) and data["sensitivity_levels"]:
                levels = [str(x).strip().lower() for x in data["sensitivity_levels"]]
    except Exception:
        pass  # keep defaults — metadata config must never break the server
    return {"domains": domains, "sensitivity_levels": levels}


def _valid_domains() -> set:
    """Registry domains + the `unclassified` sentinel."""
    return set(_load_domain_registry()["domains"].keys()) | {UNCLASSIFIED}


def _sensitivity_levels() -> list:
    return _load_domain_registry()["sensitivity_levels"]


def _default_sensitivity_for(domain: str) -> str:
    """Fail-safe default: registry value for the domain, else 'privado' (never public)."""
    reg = _load_domain_registry()
    entry = reg["domains"].get((domain or "").strip().lower())
    if entry and entry.get("default_sensitivity"):
        return str(entry["default_sensitivity"]).strip().lower()
    return "privado"


def _yaml_list(value: str) -> str:
    """Turn a comma/semicolon-separated string into an inline YAML list `[a, b]`."""
    items = [x.strip() for x in re.split(r"[;,]", value or "") if x.strip()]
    return "[" + ", ".join(items) + "]"


def _build_note_frontmatter(name: str, type_: str, status: str,
                            tags: str, aliases: str, source: str, related: str,
                            domain: str = "", sensitivity: str = "") -> str:
    """Synthesize STANDARD-compliant YAML frontmatter. Never rejects — coerces
    empties to sensible defaults so a note always ends up traceable.

    Memory Command Center backbone: `domain` defaults to `unclassified` (→ Review
    Inbox) and `sensitivity` defaults fail-safe from the domain (never public)."""
    t = (type_ or "concept").strip().lower()  # default: concept (never blank)
    st = (status or "active").strip().lower()
    dom = (domain or UNCLASSIFIED).strip().lower()
    sens = (sensitivity or _default_sensitivity_for(dom)).strip().lower()
    lines = [
        "---",
        f"type: {t}",
        f"status: {st}",
        f"date: {datetime.now().date().isoformat()}",
        f"domain: {dom}",
        f"sensitivity: {sens}",
        f"aliases: {_yaml_list(aliases)}",
        f"tags: {_yaml_list(tags)}",
        f"source: {(source or 'manual').strip()}",
        f"related: {_yaml_list(related)}",
        "---",
    ]
    return "\n".join(lines)


@mcp.tool()
def create_note(name: str, content: str, type: str = "", status: str = "active",
                tags: str = "", aliases: str = "", source: str = "",
                related: str = "", domain: str = "", sensitivity: str = "",
                overwrite: bool = False) -> str:
    """Create a STANDARD-compliant source note in knowledge-base/notes/.

    Follows memory/STANDARD.md: emits YAML frontmatter for traceability, so any
    agent can later trace WHAT was recorded and WHY. ALWAYS `unified_search` first
    and extend an existing note instead of duplicating (Cristóbal builds on the
    base, never from scratch). Prefer [[Wikilinks]] in the body to connect it.

    If `content` already begins with a `---` YAML block, it is written verbatim
    (the caller supplied its own frontmatter). Otherwise frontmatter is synthesized
    from the args below and prepended. Never rejects on metadata — it normalizes.

    Args:
        name: Note name without .md (e.g. 'Monitor One', 'Rock Q3 SLA Tracking').
        content: Markdown body. Wikilinks encouraged: [[Other Note]].
        type: One of STANDARD §3.1 (person/company/client/project/concept, EOS:
              rock/issue/todo/scorecard/milestone/l10/process/kpi, event/meeting/
              session/dream). Defaults to 'concept' if blank.
        status: active | archived | draft. Default 'active'.
        tags: Comma-separated topical tags (e.g. 'comercial, agrosuper').
        aliases: Comma-separated alternate names (improves graph matching).
        source: Provenance — where it came from (chat:claude-code, a frozen-layer
                path, 'manual', 'sleep-cycle'). Default 'manual'.
        related: Comma-separated related entities (also reflect as [[wikilinks]]).
        domain: Memory Command Center domain (partición dura). One of memory/domains.yml
                (laboral/familiar/personal/sistema…). Blank → 'unclassified' (→ Review Inbox).
        sensitivity: publico|interno|privado|restringido. Blank → fail-safe default from
                the domain (never public).
        overwrite: If True, replace an existing note. Default False.
    """
    if not name or not name.strip():
        return "Error: name is empty"
    if not content or not content.strip():
        return "Error: content is empty"
    path = _resolve_under(NOTES_DIR, name)
    if path is None:
        return f"Error: invalid note name '{name}'"
    if path.exists() and not overwrite:
        return (f"Error: note '{path.name}' already exists. `unified_search` and extend it, "
                "or pass overwrite=true / pick another name.")
    path.parent.mkdir(parents=True, exist_ok=True)

    body_in = content.strip()
    if body_in.startswith("---"):
        # Caller supplied its own frontmatter — respect it verbatim.
        body = body_in + "\n"
    else:
        fm = _build_note_frontmatter(name, type, status, tags, aliases, source,
                                     related, domain, sensitivity)
        body = f"{fm}\n\n# {path.stem}\n\n> Fuente de verdad para esta entidad.\n\n{body_in}\n"
    path.write_text(body, encoding="utf-8")

    # Soft advisory (never blocks the write) so drift is visible immediately.
    notes_advice = []
    t = (type or "").strip().lower()
    if t and t not in VALID_NOTE_TYPES:
        notes_advice.append(f"⚠️ type '{t}' is not in the STANDARD enum (§3.1)")
    if "[[" not in body and not (related or "").strip():
        notes_advice.append("⚠️ no [[wikilinks]] nor related — this note is an orphan (not traceable)")
    dom = (domain or "").strip().lower()
    if dom and dom not in _valid_domains():
        notes_advice.append(f"⚠️ domain '{dom}' is not in memory/domains.yml — add it there or fix the value")
    sens = (sensitivity or "").strip().lower()
    if sens and sens not in _sensitivity_levels():
        notes_advice.append(f"⚠️ sensitivity '{sens}' is not a valid level {_sensitivity_levels()}")

    _append_changelog(
        "create_note",
        f"notes/{path.name}",
        bytes_written=path.stat().st_size,
        summary=content[:120],
        extra={"overwrote": overwrite, "type": t or "concept"},
    )
    msg = (f"Note created: notes/{path.name} ({path.stat().st_size} bytes). "
           "Call refresh_graph() to index it.")
    if notes_advice:
        msg += "\n" + "\n".join(notes_advice)
    return msg


# ─── H3: reclasificación de notas existentes (Memory Command Center) ───────
#
# Editan el frontmatter de la nota FUENTE en notes/ (capa canónica), preservando
# el cuerpo y el resto de campos. Si la nota no tiene frontmatter (legacy), lo
# sintetiza. Validan domain/sensitivity contra el registro. Loguean al changelog.
# El cambio se refleja en el grafo tras refresh_graph()/reindex nocturno.

def _find_source_note(name: str) -> Path | None:
    """Ubica la nota fuente en notes/: exacta, luego stem case-insensitive, luego substring."""
    if not name or not name.strip():
        return None
    p = _resolve_under(NOTES_DIR, name)
    if p and p.exists():
        return p
    if not NOTES_DIR.exists():
        return None
    nl = name.lower()
    if nl.endswith(".md"):
        nl = nl[:-3]
    files = list(NOTES_DIR.rglob("*.md"))
    for f in files:
        if f.stem.lower() == nl:
            return f
    for f in files:
        if nl in f.stem.lower():
            return f
    return None


def _apply_frontmatter_updates(text: str, updates: dict) -> tuple[str, bool]:
    """Aplica {campo: valor} al bloque de frontmatter YAML, preservando el resto.
    Si no hay frontmatter, lo sintetiza. Devuelve (nuevo_texto, se_creó_frontmatter)."""
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        close = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if close is not None:
            fm = lines[1:close]
            body = lines[close + 1:]
            present = {}
            for i, l in enumerate(fm):
                mm = re.match(r"^([A-Za-z0-9_]+):", l)
                if mm:
                    present[mm.group(1)] = i
            for k, v in updates.items():
                newline = f"{k}: {v}"
                if k in present:
                    fm[present[k]] = newline
                else:
                    fm.append(newline)
            return "\n".join(["---"] + fm + ["---"] + body), False
    # Sin frontmatter (legacy) → sintetizar uno mínimo STANDARD-compliant.
    dom = updates.get("domain", UNCLASSIFIED)
    sens = updates.get("sensitivity", _default_sensitivity_for(dom))
    base = {
        "type": updates.get("type", "concept"), "status": updates.get("status", "active"),
        "date": datetime.now().date().isoformat(), "domain": dom, "sensitivity": sens,
    }
    for k, v in updates.items():
        base[k] = v
    fm = ["---"] + [f"{k}: {v}" for k, v in base.items()] + ["---", ""]
    return "\n".join(fm) + "\n" + text, True


def _update_note_impl(name: str, updates: dict) -> str:
    path = _find_source_note(name)
    if path is None:
        return f"Error: note '{name}' not found under notes/. `list_notes` to see names."
    if not updates:
        return "Nothing to update (all fields empty)."
    text = path.read_text(encoding="utf-8")
    new_text, synthesized = _apply_frontmatter_updates(text, updates)
    path.write_text(new_text, encoding="utf-8")
    _append_changelog(
        "update_note", f"notes/{path.name}",
        bytes_written=path.stat().st_size,
        summary=f"reclasificado: {', '.join(f'{k}={v}' for k, v in updates.items())}",
        extra={"fields": list(updates.keys()), "synthesized_frontmatter": synthesized},
    )
    tail = " (se creó frontmatter)" if synthesized else ""
    return (f"Updated notes/{path.name}: "
            + ", ".join(f"{k}={v}" for k, v in updates.items())
            + f".{tail} Call refresh_graph() to reindex.")


@mcp.tool()
def update_note(name: str, domain: str = "", sensitivity: str = "", status: str = "",
                type: str = "", tags: str = "", aliases: str = "", source: str = "",
                related: str = "") -> str:
    """Update the frontmatter of an existing source note in notes/ (reclassify/edit).

    Only non-empty args are applied; the note body and other fields are preserved.
    Validates domain against memory/domains.yml and sensitivity against the scale.
    Use this to fix a memory that is mis-aligned (wrong domain/sensitivity/status).

    Args:
        name: Note name (exact or partial, e.g. 'Agrosuper').
        domain: laboral|familiar|personal|sistema|unclassified (o los de domains.yml).
        sensitivity: publico|interno|privado|restringido.
        status: active|archived|draft.
        type: STANDARD §3.1 type (advisory).
        tags/aliases/related: comma-separated; replace the field.
        source: provenance string.
    """
    updates: dict = {}
    if domain.strip():
        d = domain.strip().lower()
        if d not in _valid_domains():
            return f"Error: domain '{d}' not valid. Options: {sorted(_valid_domains())}"
        updates["domain"] = d
    if sensitivity.strip():
        s = sensitivity.strip().lower()
        if s not in _sensitivity_levels():
            return f"Error: sensitivity '{s}' not valid. Options: {_sensitivity_levels()}"
        updates["sensitivity"] = s
    if status.strip():
        updates["status"] = status.strip().lower()
    if type.strip():
        updates["type"] = type.strip().lower()
    if tags.strip():
        updates["tags"] = _yaml_list(tags)
    if aliases.strip():
        updates["aliases"] = _yaml_list(aliases)
    if source.strip():
        updates["source"] = source.strip()
    if related.strip():
        updates["related"] = _yaml_list(related)
    return _update_note_impl(name, updates)


@mcp.tool()
def set_domain(name: str, domain: str) -> str:
    """Set the `domain` of a note (partición dura). Validates against memory/domains.yml.

    Args:
        name: Note name (exact or partial).
        domain: laboral|familiar|personal|sistema|unclassified (o los de domains.yml).
    """
    d = (domain or "").strip().lower()
    if d not in _valid_domains():
        return f"Error: domain '{d}' not valid. Options: {sorted(_valid_domains())}"
    return _update_note_impl(name, {"domain": d})


@mcp.tool()
def set_sensitivity(name: str, sensitivity: str) -> str:
    """Set the `sensitivity` of a note. Validates against the sensitivity scale.

    Args:
        name: Note name (exact or partial).
        sensitivity: publico|interno|privado|restringido.
    """
    s = (sensitivity or "").strip().lower()
    if s not in _sensitivity_levels():
        return f"Error: sensitivity '{s}' not valid. Options: {_sensitivity_levels()}"
    return _update_note_impl(name, {"sensitivity": s})


def _serialize_relations(rels: list) -> list:
    """Lista de dicts → líneas YAML inline-flow para el bloque `relations:`."""
    out = ["relations:"]
    for r in rels:
        parts = []
        for k in ("type", "target", "confidence", "source", "why"):
            v = r.get(k)
            if v in (None, ""):
                continue
            if isinstance(v, str):
                v = '"' + v.replace('"', "'").replace("\n", " ")[:220] + '"'
            parts.append(f"{k}: {v}")
        out.append("  - {" + ", ".join(parts) + "}")
    return out


def _set_fm_block(text: str, field: str, block_lines: list) -> str:
    """Reemplaza (o inserta) un campo-bloque multilínea en el frontmatter YAML,
    preservando el resto del frontmatter y el cuerpo."""
    lines = text.split("\n")
    if not (lines and lines[0].strip() == "---"):
        return "\n".join(["---"] + block_lines + ["---", ""]) + "\n" + text
    close = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if close is None:
        return text
    fm, body = lines[1:close], lines[close + 1:]
    out_fm, i = [], 0
    while i < len(fm):
        if re.match(rf"^{re.escape(field)}:", fm[i]):
            i += 1
            while i < len(fm) and re.match(r"^\s+\S", fm[i]):  # continuaciones indentadas
                i += 1
            continue
        out_fm.append(fm[i])
        i += 1
    return "\n".join(["---"] + out_fm + block_lines + ["---"] + body)


@mcp.tool()
def set_relations(note: str, relations: str) -> str:
    """Escribe/reemplaza el bloque `relations:` (relaciones TIPADAS y DIRIGIDAS) en el
    frontmatter de la nota FUENTE en notes/. Cada relación SALE de esta nota hacia el
    `target`, con un `type` de memory/ontology.yml (o uno nuevo emergente). Preserva el
    cuerpo y el resto del frontmatter. Es la contraparte estructurada de `related`.

    Args:
        note: nombre de la nota fuente (exacta o parcial).
        relations: JSON list de objetos {type, target, confidence?, source?, why?}.
    """
    import json as _json
    path = _find_source_note(note)
    if path is None:
        return f"Error: note '{note}' not found under notes/. `list_notes` to see names."
    try:
        rels = _json.loads(relations)
        assert isinstance(rels, list)
    except Exception as e:  # noqa: BLE001
        return f"Error: `relations` debe ser una JSON list. {e}"
    clean = [r for r in rels if isinstance(r, dict) and r.get("type") and r.get("target")]
    if not clean:
        return "Nothing to write (no valid relations: cada una necesita type + target)."
    text = path.read_text(encoding="utf-8")
    new_text = _set_fm_block(text, "relations", _serialize_relations(clean))
    path.write_text(new_text, encoding="utf-8")
    _append_changelog(
        "set_relations", f"notes/{path.name}", bytes_written=path.stat().st_size,
        summary=f"{len(clean)} relaciones tipadas escritas",
        extra={"count": len(clean), "types": sorted({r['type'] for r in clean})},
    )
    return f"Wrote {len(clean)} typed relations to notes/{path.name}. Call refresh_graph() to reindex."


@mcp.tool()
def get_relations(note: str) -> str:
    """Devuelve las relaciones tipadas del frontmatter de la nota como JSON list
    (cada una: {type, target, confidence?, source?, why?}). '[]' si no hay."""
    import json as _json
    path = _find_source_note(note)
    if path is None:
        return "[]"
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return "[]"
    end = text.find("\n---", 3)
    block = text[3:end] if end != -1 else ""
    try:
        import yaml
        fm = yaml.safe_load(block) or {}
        rels = fm.get("relations") or []
    except Exception:  # noqa: BLE001
        rels = []
    return _json.dumps(rels if isinstance(rels, list) else [], ensure_ascii=False)


def _read_fm_field(text: str, field: str) -> str:
    """Lee el valor crudo de un campo del frontmatter (o '' si no hay)."""
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    block = text[3:end] if end != -1 else ""
    m = re.search(rf"^{field}:\s*(.*)$", block, re.MULTILINE)
    return m.group(1).strip() if m else ""


@mcp.tool()
def attach_file(note: str, name: str, ref: str, mime: str = "",
                size: str = "0", sensitivity: str = "") -> str:
    """Registra el ENLACE de un adjunto en el frontmatter de una nota (Memory Command
    Center H4). Los BYTES viven en el object store (MinIO, gestionado por el BFF);
    esto guarda solo la metadata: name/ref/mime/size/sensitivity en `attachments`.

    Args:
        note: Nota destino (exacta o parcial).
        name: Nombre de archivo (ej. 'Contrato.pdf').
        ref:  Referencia inmutable en el object store (ej. 'sha256:abc…').
        mime: Tipo MIME. size: bytes. sensitivity: publico|interno|privado|restringido.
    """
    import json as _json
    path = _find_source_note(note)
    if path is None:
        return f"Error: note '{note}' not found under notes/"
    text = path.read_text(encoding="utf-8")
    raw = _read_fm_field(text, "attachments")
    try:
        cur = _json.loads(raw) if raw.strip().startswith("[") else []
    except Exception:
        cur = []
    try:
        sz = int(size)
    except Exception:
        sz = 0
    cur.append({"name": name, "ref": ref, "mime": mime or "application/octet-stream",
                "size": sz, "sens": (sensitivity or "interno").strip().lower()})
    new_text, _ = _apply_frontmatter_updates(text, {"attachments": _json.dumps(cur, ensure_ascii=False)})
    path.write_text(new_text, encoding="utf-8")
    _append_changelog("attach_file", f"notes/{path.name}", bytes_written=sz,
                      summary=f"adjunto {name} ({ref})", extra={"ref": ref, "mime": mime})
    return f"Attached {name} to notes/{path.name} (ref {ref})."


@mcp.tool()
def save_session(summary: str, client: str = "", tags: str = "", project: str = "") -> str:
    """Persist an end-of-session summary. Great for the last turn of a chat.

    Args:
        summary: What happened (decisions, code changes, learnings, next steps).
        client: LLM client name — e.g. 'claude-desktop', 'claude-code', 'chatgpt',
                'lmstudio', 'openclaw', 'hermes'. Free-form; used only for filename.
        tags: Comma-separated tags — e.g. 'mcp,fix,deployment'.
        project: Optional project name for exact lookup with resume_session.
    """
    if not summary or not summary.strip():
        return "Error: summary is empty"
    now = datetime.now()
    date = now.date().isoformat()
    time = now.strftime("%H%M%S")
    client_slug = _safe_filename(client) or "unknown"
    stem = f"{date}-{time}-{client_slug}"
    project = project.strip()
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]
    frontmatter = [
        "---",
        f"date: {date}",
        f"time: {time}",
        f"client: {client_slug}",
        f"tags: {json.dumps(tag_list, ensure_ascii=False)}",
        *([f"project: {json.dumps(project, ensure_ascii=False)}"] if project else []),
        "---",
        "",
        f"# Session {date} {time} ({client_slug})",
        "",
    ]
    body = "\n".join(frontmatter) + summary.strip() + "\n"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=SESSIONS_DIR, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(body)
            stream.close()
            sequence = 1
            while True:
                fname = f"{stem}.md" if sequence == 1 else f"{stem}-{sequence}.md"
                try:
                    os.link(temp, SESSIONS_DIR / fname)
                    break
                except FileExistsError:
                    sequence += 1
        finally:
            temp.unlink(missing_ok=True)
    _append_changelog(
        "save_session",
        f"memory/sessions/{fname}",
        bytes_written=len(body.encode("utf-8")),
        summary=summary[:180],
        extra={"client": client_slug, "tags": tag_list, "project": project},
    )
    return f"Session saved: memory/sessions/{fname}"


@mcp.tool()
def resume_session(project: str) -> str:
    """Read the latest saved checkpoint for an exact project in this knowledge base."""
    project = project.strip().casefold()
    if not project:
        return "Error: project is required"
    sessions = []
    for entry in SESSIONS_DIR.glob("*.md"):
        path = _contained_file(SESSIONS_DIR, entry.name)
        if path:
            try:
                sessions.append((entry.name[:17], path.stat().st_mtime_ns, entry.name, path))
            except FileNotFoundError:
                continue
    for _, _, name, path in sorted(sessions, reverse=True):
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        if not text.startswith("---\n"):
            continue
        frontmatter, separator, _ = text[4:].partition("\n---\n")
        if not separator:
            continue
        for line in frontmatter.splitlines():
            if line.startswith("project: "):
                try:
                    stored = json.loads(line.removeprefix("project: "))
                except ValueError:
                    break
                if isinstance(stored, str) and stored.casefold() == project:
                    return f"[source: memory/sessions/{name}]\n\n{text}"
                break
    return "No saved checkpoint for this project."


@mcp.tool()
def refresh_graph(export_vault: bool = True, trigger: str = "manual") -> str:
    """Rebuild the knowledge graph so new/updated sources are indexed. Takes 30-120s.

    Uses a file lock (/tmp/memory_mcp_index.lock) to prevent concurrent runs
    (e.g. a live LLM call while the 3am cron is running).

    Args:
        export_vault: Also regenerate the Obsidian vault view. Default True.
        trigger: Free-form label for state/changelog ('manual', 'cron:nightly', 'agent:hermes').
    """
    INDEX_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with INDEX_LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "Refused: index already running. Try again in a moment."
        return _refresh_locked(export_vault, trigger)


def _refresh_locked(export_vault: bool, trigger: str) -> str:
    start = time.time()
    try:
        steps = []
        r1 = _run_graphify(["update", ".", "--force"], timeout=240, check=True)
        steps.append("update:\n" + (r1[-500:] if len(r1) > 500 else r1))
        r2 = _run_graphify(
            ["cluster-only", ".", "--graph", str(GRAPH_JSON)], timeout=180, check=True
        )
        steps.append("cluster-only:\n" + (r2[-500:] if len(r2) > 500 else r2))
        if export_vault:
            r3 = _run_graphify(
                [
                    "export", "obsidian",
                    "--graph", str(GRAPH_JSON),
                    "--labels", str(LABELS_JSON),
                    "--dir", str(OBSIDIAN_VAULT),
                ],
                timeout=180, check=True,
            )
            steps.append("export obsidian:\n" + (r3[-500:] if len(r3) > 500 else r3))
        stats = _load_graph_stats()
        if "error" in stats:
            raise RuntimeError(f"graph.json unreadable: {stats['error']}")
        duration = time.time() - start
        _write_index_state("ok", duration, trigger=trigger)
        _append_changelog(
            "refresh_graph",
            "graphify-out/graph.json",
            bytes_written=GRAPH_JSON.stat().st_size if GRAPH_JSON.exists() else 0,
            summary=f"{stats.get('nodes','?')} nodes, {stats.get('edges','?')} edges, {duration:.1f}s",
            extra={"trigger": trigger, "duration_sec": round(duration, 2)},
        )
        return "\n\n".join(steps) + f"\n\nGraph rebuilt in {duration:.1f}s. Stats: {stats}"
    except Exception as e:
        duration = time.time() - start
        _write_index_state("error", duration, trigger=trigger, error=str(e))
        _append_changelog(
            "refresh_graph",
            "graphify-out/graph.json",
            summary=f"ERROR: {e}",
            extra={"trigger": trigger, "status": "error"},
        )
        raise


@mcp.tool()
def record_mcs(question: str, turns: int, precision: str, sources: str = "", notes: str = "") -> str:
    """Log a Memory Coherence Score sample for the autoresearch loop (program.md).

    Args:
        question: The question that required memory to answer.
        turns: How many turns it took to answer correctly.
        precision: One of 'high' | 'medium' | 'low' | 'wrong'.
        sources: Comma-separated sources used (e.g. 'graphify,vault,memory').
        notes: Optional observation about what worked or failed.
    """
    if not question or not question.strip():
        return "Error: question is empty"
    precision = precision.strip().lower()
    if precision not in {"high", "medium", "low", "wrong"}:
        return "Error: precision must be one of high|medium|low|wrong"
    entry = {
        "timestamp": _iso_now(),
        "question": question.strip(),
        "turns": int(turns),
        "precision": precision,
        "sources": [s.strip() for s in sources.split(",") if s.strip()],
        "notes": notes.strip(),
    }
    MCS_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(MCS_LOG, "a", encoding="utf-8") as fp:
        fp.write(json.dumps(entry, ensure_ascii=False) + "\n")
    _append_changelog(
        "record_mcs",
        "memory/mcs-log.jsonl",
        summary=f"turns={turns} precision={precision}",
        extra={"turns": int(turns), "precision": precision},
    )
    return f"MCS logged: turns={turns} precision={precision} sources={entry['sources']}"


@mcp.tool()
def timeline(from_date: str = "", to_date: str = "", tool_filter: str = "", limit: int = 50) -> str:
    """Show a chronological timeline of memory writes and reindex operations.

    Reads memory/changelog.jsonl. Every write tool + refresh_graph adds an entry.
    Newest first. Use this to answer "what happened on YYYY-MM-DD?" or "when did we
    last touch topic X?".

    Args:
        from_date: ISO date filter, inclusive (e.g. '2026-07-01'). Empty = no lower bound.
        to_date:   ISO date filter, inclusive (e.g. '2026-07-16'). Empty = no upper bound.
        tool_filter: Comma-separated tool names to include (e.g. 'append_memory,save_session').
                     Empty = all tools.
        limit: Max entries to return (newest first). Default 50, max 500.
    """
    if not CHANGELOG.exists():
        return "No changelog yet. Timeline starts as soon as any write tool is called."
    filters = {t.strip() for t in tool_filter.split(",") if t.strip()}
    limit = max(1, min(int(limit or 50), 500))
    entries: list[dict] = []
    try:
        with open(CHANGELOG, encoding="utf-8") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = e.get("timestamp", "")
                date_part = ts[:10]
                if from_date and date_part < from_date:
                    continue
                if to_date and date_part > to_date:
                    continue
                if filters and e.get("tool") not in filters:
                    continue
                entries.append(e)
    except Exception as e:
        return f"Error reading changelog: {e}"

    entries.reverse()
    entries = entries[:limit]
    if not entries:
        return "No timeline entries match the filters."

    lines = [
        f"# Timeline ({len(entries)} entries, newest first)",
        "",
        f"_from={from_date or 'anytime'}  to={to_date or 'now'}  tools={tool_filter or 'all'}  limit={limit}_",
        "",
    ]
    for e in entries:
        ts = e.get("timestamp", "?")
        tool_name = e.get("tool", "?")
        target = e.get("target", "?")
        summary = e.get("summary", "")
        bytes_written = e.get("bytes", 0)
        extra = ""
        if e.get("client"):
            extra += f" client={e['client']}"
        if e.get("trigger"):
            extra += f" trigger={e['trigger']}"
        if e.get("precision"):
            extra += f" precision={e['precision']}"
        lines.append(f"- **{ts}** `{tool_name}` → {target} ({bytes_written}b){extra}")
        if summary:
            lines.append(f"  > {summary}")
    return "\n".join(lines)


@mcp.tool()
def search_timeline(query: str, from_date: str = "", to_date: str = "", limit: int = 30) -> str:
    """Full-text search across changelog entries. Combines temporal view with content search.

    Use this for questions like "when did we last talk about X?" or "show all my
    write events mentioning 'deployment'". Searches inside `summary`, `target`, and `tool` fields.

    Args:
        query: Substring to look for (case-insensitive). Required.
        from_date: ISO date lower bound, inclusive (e.g. '2026-07-01').
        to_date:   ISO date upper bound, inclusive.
        limit: Max entries to return, newest first. Default 30, max 200.
    """
    if not query or not query.strip():
        return "Error: query is empty"
    if not CHANGELOG.exists():
        return "No changelog yet."
    q = query.strip().lower()
    limit = max(1, min(int(limit or 30), 200))
    hits: list[dict] = []
    try:
        with open(CHANGELOG, encoding="utf-8") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                date_part = e.get("timestamp", "")[:10]
                if from_date and date_part < from_date:
                    continue
                if to_date and date_part > to_date:
                    continue
                haystack = " ".join(str(e.get(k, "")) for k in ("tool", "target", "summary")).lower()
                if q in haystack:
                    hits.append(e)
    except Exception as e:
        return f"Error reading changelog: {e}"

    hits.reverse()
    hits = hits[:limit]
    if not hits:
        return f"No timeline entries matched '{query}'."
    lines = [f"# Timeline search for '{query}' ({len(hits)} hits)", ""]
    for e in hits:
        ts = e.get("timestamp", "?")
        lines.append(f"- **{ts}** `{e.get('tool','?')}` → {e.get('target','?')}")
        if e.get("summary"):
            lines.append(f"  > {e['summary']}")
    return "\n".join(lines)


@mcp.tool()
def delete_note(target: str, reason: str = "") -> str:
    """Soft-delete a file from memory/, charlas/, or notes/. Moves it to .trash/ (reversible).

    The changelog records the deletion (with the file's final bytes) so the timeline
    reflects it. Nothing is permanently erased — recover manually from
    ~/knowledge-base/.trash/ if needed.

    Args:
        target: Relative path from knowledge-base/. Examples:
            'memory/2026-07-10.md', 'notes/Some Concept.md', 'charlas/notes.md',
            'memory/sessions/2026-07-16-112102-claude-code.md'.
        reason: Optional explanation kept in the changelog.
    """
    if not target or not target.strip():
        return "Error: target is empty"
    # Only allow deletion inside the three write roots (plus sessions subdir)
    candidate = (KNOWLEDGE_BASE / target).resolve()
    allowed_roots = [MEMORY_DIR.resolve(), CHARLAS_DIR.resolve(), NOTES_DIR.resolve()]
    if not any(root == candidate or root in candidate.parents for root in allowed_roots):
        return f"Error: '{target}' is outside memory/, charlas/, notes/. Deletion refused."
    if not candidate.exists():
        return f"Error: '{target}' does not exist."
    if not candidate.is_file():
        return f"Error: '{target}' is not a file (directories not deletable)."

    # Move to .trash preserving the relative structure and timestamping
    rel = candidate.relative_to(KNOWLEDGE_BASE)
    ts = datetime.now().strftime("%Y%m%dT%H%M%S")
    trash_target = TRASH_DIR / f"{ts}_{rel.as_posix().replace('/', '__')}"
    trash_target.parent.mkdir(parents=True, exist_ok=True)
    size = candidate.stat().st_size
    shutil.move(str(candidate), str(trash_target))

    _append_changelog(
        "delete_note",
        str(rel),
        bytes_written=-size,
        summary=(reason or "")[:200] or f"soft-deleted → {trash_target.relative_to(KNOWLEDGE_BASE)}",
        extra={"trash_path": str(trash_target.relative_to(KNOWLEDGE_BASE)), "reason": reason},
    )
    return f"Soft-deleted {rel} → .trash/{trash_target.name} ({size} bytes recoverable)."


@mcp.tool()
def summarize_day(date: str = "", save: bool = False) -> str:
    """Heuristic summary of a day's activity from the changelog. Groups by tool.

    Useful for reviewing "what did I capture yesterday?" or building an audit trail.
    Optionally saves as `notes/day-YYYY-MM-DD.md` (source-of-truth for the graph).

    Args:
        date: ISO date (YYYY-MM-DD). Empty = today.
        save: If True, writes a summary note to notes/day-<date>.md and calls the
              changelog. Does NOT auto-refresh_graph — do that yourself if you want
              it indexed today (or wait for the nightly cron).
    """
    if not date:
        date = datetime.now().date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        return f"Error: date must be YYYY-MM-DD, got '{date}'"
    if not CHANGELOG.exists():
        return f"No changelog yet — nothing to summarize for {date}."

    entries: list[dict] = []
    try:
        with open(CHANGELOG, encoding="utf-8") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("timestamp", "")[:10] == date:
                    entries.append(e)
    except Exception as e:
        return f"Error reading changelog: {e}"

    if not entries:
        return f"No changelog entries for {date}."

    # Group by tool
    by_tool: dict[str, list[dict]] = {}
    total_bytes = 0
    for e in entries:
        by_tool.setdefault(e.get("tool", "?"), []).append(e)
        total_bytes += int(e.get("bytes", 0) or 0)

    lines = [
        f"# Day summary — {date}",
        "",
        f"_Generated: {_iso_now()}_",
        "",
        f"**Total events:** {len(entries)}  |  **Bytes touched:** {total_bytes}  |  **Distinct tools:** {len(by_tool)}",
        "",
    ]
    order = sorted(by_tool.keys(), key=lambda k: (-len(by_tool[k]), k))
    for tool_name in order:
        items = by_tool[tool_name]
        lines += [f"## {tool_name} ({len(items)})", ""]
        for e in items:
            ts = e.get("timestamp", "?")[11:19]  # HH:MM:SS
            target = e.get("target", "?")
            summary = e.get("summary", "")
            snippet = f"  > {summary}" if summary else ""
            lines.append(f"- `{ts}` {target}")
            if snippet:
                lines.append(snippet)
        lines.append("")

    body = "\n".join(lines).rstrip() + "\n"

    if save:
        note_name = f"day-{date}"
        path = _resolve_under(NOTES_DIR, note_name)
        if path is None:
            return "Error: could not resolve save path"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        _append_changelog(
            "summarize_day",
            f"notes/{path.name}",
            bytes_written=path.stat().st_size,
            summary=f"day summary for {date} ({len(entries)} events)",
        )
        return body + f"\n\n_Saved to notes/{path.name}. Run refresh_graph() to index._"

    return body


@mcp.tool()
def index_status() -> str:
    """Report the last graph reindex: when it ran, how long it took, whether it succeeded, and current graph stats.

    Reads memory/.index_state.json (written by refresh_graph and by nightly_reindex.sh).
    Useful for health checks and for deciding whether to trigger a manual refresh.
    """
    if not INDEX_STATE.exists():
        return (
            "No index state recorded yet. The graph exists (built externally) but no "
            "refresh_graph() has been observed by this server. Run it once to seed state, "
            "or wait for the nightly cron."
        )
    try:
        return INDEX_STATE.read_text(encoding="utf-8")
    except Exception as e:
        return f"Error reading index state: {e}"


# Frozen (read-only) layers — see memory/STANDARD.md §1. No new writes here.
FROZEN_LAYERS = ["minionvault-active", "markdown", "raw", "transcripts", "prompts"]
_TYPE_RE = re.compile(r"^type:\s*([A-Za-z0-9_-]+)", re.MULTILINE)
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)")


def _audit_memory() -> dict:
    """Core audit against memory/STANDARD.md (read-only). Returns a structured
    result so both the memory_health tool AND the nightly health snapshot use ONE
    implementation — no drift between what the tool reports and what the cron
    records. Callers format the report or serialize the counts as needed."""
    findings: dict[str, list[str]] = {
        "sin_frontmatter": [], "type_invalido": [], "huerfanos": [],
        "wikilinks_rotos": [], "colisiones_capa": [], "escritura_en_congelada": [],
    }

    import unicodedata

    def _norm(s: str) -> str:
        """Casefold + strip accents + collapse whitespace so [[Cristobal Jofre]]
        matches 'Cristóbal Jofre' and single/double spaces don't create false breaks."""
        s = unicodedata.normalize("NFKD", (s or "").strip())
        s = "".join(c for c in s if not unicodedata.combining(c)).lower()
        return re.sub(r"\s+", " ", s)

    note_files = sorted(NOTES_DIR.glob("*.md")) if NOTES_DIR.exists() else []
    note_stems = {f.stem.lower() for f in note_files}
    known: set[str] = {_norm(f.stem) for f in note_files}
    # Frontmatter aliases also resolve wikilinks — e.g. [[Tecnoandina SpA]] points
    # at notes/Tecnoandina.md via its `aliases`. Without this every alias reference
    # is reported as a false broken link.
    _alias_re = re.compile(r"^aliases:\s*\[([^\]]*)\]", re.MULTILINE)
    for f in note_files:
        try:
            am = _alias_re.search(f.read_text(encoding="utf-8")[:600])
        except Exception:
            continue
        if am:
            for a in am.group(1).split(","):
                a = _norm(a)
                if a:
                    known.add(a)
    if OBSIDIAN_VAULT.exists():
        for vf in OBSIDIAN_VAULT.glob("*.md"):
            n = _norm(vf.stem)
            known.add(n)
            mm = re.match(r"(.+)_\d+$", n)   # graphify _N reference-node suffix
            if mm:
                known.add(mm.group(1))

    # 1-3. Per-note conformance
    for f in note_files:
        try:
            text = f.read_text(encoding="utf-8")
        except Exception:
            continue
        head = text[:600]
        if not text.lstrip().startswith("---"):
            findings["sin_frontmatter"].append(f.name)
        else:
            m = _TYPE_RE.search(head)
            if not m or m.group(1).lower() not in VALID_NOTE_TYPES:
                findings["type_invalido"].append(f"{f.name} (type={m.group(1) if m else '—'})")
        links = _WIKILINK_RE.findall(text)
        if not links and "related:" not in head:
            findings["huerfanos"].append(f.name)
        for target in links:
            t = _norm(target)
            if t and t not in known:
                findings["wikilinks_rotos"].append(target.strip())

    # 4. Name collisions active(notes) vs frozen layers.
    # _cold/ is the cold archive of entities already promoted to notes/ — it is
    # excluded from the graph via .graphifyignore, so a notes/ note + a _cold/
    # file is NOT a collision (it's the intended end state). Skip it.
    frozen_stems: dict[str, str] = {}
    for layer in FROZEN_LAYERS:
        d = KNOWLEDGE_BASE / layer
        if d.exists():
            for f in d.rglob("*.md"):
                if "_cold" in f.parts:
                    continue
                frozen_stems.setdefault(f.stem.lower(), f"{layer}/…/{f.name}")
    for stem in note_stems:
        if stem in frozen_stems:
            findings["colisiones_capa"].append(f"notes/{stem} ⟷ {frozen_stems[stem]}")

    # 5. Recent writes into frozen layers (policy violation, last 26h)
    cutoff = time.time() - 26 * 3600
    for layer in FROZEN_LAYERS:
        d = KNOWLEDGE_BASE / layer
        if d.exists():
            for f in d.rglob("*.md"):
                if "_cold" in f.parts:  # promotions land here via git mv — not a policy violation
                    continue
                try:
                    if f.stat().st_mtime > cutoff:
                        findings["escritura_en_congelada"].append(str(f.relative_to(KNOWLEDGE_BASE)))
                except Exception:
                    pass

    # 6. Index freshness
    idx_line = "índice: estado desconocido"
    try:
        if INDEX_STATE.exists():
            st = json.loads(INDEX_STATE.read_text(encoding="utf-8"))
            last = (st.get("last_run") or "")[:10]
            today = datetime.now().date().isoformat()
            fresh = "✅ hoy" if last == today else f"⚠️ último: {last} (no es hoy)"
            idx_line = f"índice: {fresh} · {st.get('status','?')} · {st.get('graph_stats', {})}"
    except Exception:
        pass

    # Aggregate undefined-entity references by target → prioritized worklist
    # (most-referenced first: what most deserves its own canonical note).
    from collections import Counter
    _wl = Counter(findings["wikilinks_rotos"])
    findings["wikilinks_rotos"] = [f"[[{tgt}]] — {n}×" for tgt, n in _wl.most_common()]

    # Legacy notes without frontmatter are grandfathered (§3): informational, not
    # actionable — we do NOT auto-migrate stored content. Excluded from the total.
    grandfathered = findings.pop("sin_frontmatter")
    total = sum(len(v) for v in findings.values())
    return {
        "notes_count": len(note_files),
        "findings": findings,
        "grandfathered": grandfathered,
        "total": total,
        "index_line": idx_line,
        "counts": {k: len(v) for k, v in findings.items()},
    }


@mcp.tool()
def memory_health() -> str:
    """Audit the memory system against memory/STANDARD.md (read-only, no changes).

    Same checks the nightly Ciclo de Sueño runs, available on demand: notes/ missing
    frontmatter or a valid `type`, orphan notes (no [[wikilinks]]/related), broken
    wikilinks, name collisions between active and frozen layers, recent writes into
    frozen layers, and graph-index freshness. Reports findings; fixes nothing."""
    r = _audit_memory()
    findings, total, grandfathered = r["findings"], r["total"], r["grandfathered"]
    lines = [
        "# Memory Health — conformidad con STANDARD.md",
        "",
        f"Notas en notes/: {r['notes_count']} · hallazgos accionables: {total} · "
        f"legacy sin frontmatter (grandfathered): {len(grandfathered)}",
        r["index_line"],
        "",
    ]
    labels = {
        "type_invalido": "type inválido / fuera del enum §3.1",
        "huerfanos": "Notas huérfanas (sin [[wikilinks]] ni related)",
        "wikilinks_rotos": "Wikilinks a entidades no definidas (referenciadas sin nota propia)",
        "colisiones_capa": "Colisiones de nombre activa⟷congelada",
        "escritura_en_congelada": "Escrituras recientes en capa congelada (viola política)",
    }
    if total == 0:
        lines.append("✅ Sin hallazgos accionables — la memoria está conforme al estándar.")
    for key, label in labels.items():
        items = findings[key]
        if items:
            lines.append(f"## {label} ({len(items)})")
            lines += [f"- {x}" for x in items[:20]]
            if len(items) > 20:
                lines.append(f"- … +{len(items) - 20} más")
            lines.append("")
    return "\n".join(lines)


# ─── Main ────────────────────────────────────────────────────────────────

def main():
    import argparse
    default_port = int(os.environ.get("MEMORY_MCP_PORT", "8765"))
    default_host = os.environ.get("MEMORY_MCP_HOST", "127.0.0.1")
    parser = argparse.ArgumentParser(description="Unified Memory MCP Server")
    parser.add_argument("--port", type=int, default=default_port,
                        help=f"HTTP port (default: {default_port}, env MEMORY_MCP_PORT)")
    parser.add_argument("--host", default=default_host,
                        help=f"Bind address (default: {default_host}, env MEMORY_MCP_HOST)")
    parser.add_argument("--transport", default="streamable-http",
                        choices=["streamable-http", "stdio"],
                        help="Transport mode (default: streamable-http for multi-client)")
    parser.add_argument("--audit", action="store_true",
                        help="Run the memory_health audit, print a one-line JSON summary, "
                             "and exit. Used by the nightly health snapshot — no server starts.")
    args = parser.parse_args()

    if args.audit:
        r = _audit_memory()
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        print(json.dumps({
            "timestamp": now,
            "notes": r["notes_count"],
            "actionable": r["total"],
            "grandfathered": len(r["grandfathered"]),
            "counts": r["counts"],
        }, ensure_ascii=False))
        return

    # Update port/host before running (CLI args override env)
    mcp.settings.host = args.host
    mcp.settings.port = args.port

    print(f"🧠 Memory MCP Server starting on {args.host}:{args.port}", file=sys.stderr)
    print(f"   Knowledge base: {KNOWLEDGE_BASE}", file=sys.stderr)
    print(f"   Graph: {_load_graph_stats()}", file=sys.stderr)
    print(f"   Vault: {len(_list_obsidian_notes())} notes", file=sys.stderr)

    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
