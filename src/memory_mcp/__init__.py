"""memory-mcp — a portable memory MCP server.

Version is read from the top-level VERSION file so bumps happen in one place.
"""
from pathlib import Path

try:
    __version__ = (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
except Exception:
    __version__ = "unknown"
