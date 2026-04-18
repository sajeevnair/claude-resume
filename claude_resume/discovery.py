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
