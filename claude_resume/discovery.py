"""Pure functions for mapping tmux panes to Claude Code session JSONLs.

No I/O here except reading well-known filesystem paths. All side-effect-free
so it can be unit-tested without mocking.
"""
from __future__ import annotations

import re
from pathlib import Path


_NON_ALNUM = re.compile(r"[^A-Za-z0-9]")


def cwd_to_slug(cwd: Path) -> str:
    """Convert an absolute filesystem path to Claude Code's project slug format.

    Claude Code stores session logs at ~/.claude/projects/<slug>/, where <slug>
    is the absolute path with every non-alphanumeric character replaced by a
    single dash (per-character, not run-collapsing). e.g.
      /Users/x/code/y       -> -Users-x-code-y
      /Users/x/.claude-mem  -> -Users-x--claude-mem   (double dash from `/.`)
    """
    if not cwd.is_absolute():
        raise ValueError(f"cwd must be absolute, got: {cwd}")
    s = str(cwd)
    return _NON_ALNUM.sub("-", s)


def latest_jsonl_for_slug(projects_root: Path, slug: str) -> Path | None:
    """Return the most recently modified *.jsonl under <projects_root>/<slug>/.

    Returns None if the directory doesn't exist or has no .jsonl files.
    """
    slug_dir = projects_root / slug
    if not slug_dir.is_dir():
        return None
    candidates = list(slug_dir.glob("*.jsonl"))
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)
