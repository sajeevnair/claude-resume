"""Supervisor daemon: pane scanner + JSONL watcher + resume orchestration."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import time as _time
from typing import Callable, Optional

from claude_resume.discovery import cwd_to_slug, has_claude_child, latest_jsonl_for_slug
from claude_resume.tmux import Pane, list_panes


LIMIT_RE = re.compile(r"Claude AI usage limit reached\|(\d{10})")


def parse_reset_timestamp(ts: str) -> datetime:
    """Parse a 10-digit unix timestamp string into an aware UTC datetime."""
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def find_limit_reset_in_tail(jsonl_path: Path, *, tail_bytes: int = 16 * 1024) -> Optional[datetime]:
    """Scan the last tail_bytes of a JSONL for a limit-reached marker.

    Returns the reset datetime (UTC) if found, else None. Missing file -> None.
    """
    try:
        size = jsonl_path.stat().st_size
    except FileNotFoundError:
        return None
    with jsonl_path.open("rb") as f:
        if size > tail_bytes:
            f.seek(size - tail_bytes)
        data = f.read().decode("utf-8", errors="replace")
    matches = list(LIMIT_RE.finditer(data))
    if not matches:
        return None
    return parse_reset_timestamp(matches[-1].group(1))


@dataclass(frozen=True)
class DiscoveredPane:
    pane: Pane
    project_slug: str
    session_uuid: str
    jsonl_path: Path


def scan_workbench(session_name: str, projects_root: Path) -> list[DiscoveredPane]:
    """List tmux panes running claude and resolve each to its session JSONL.

    Skips panes without a claude child process or without a JSONL yet
    (claude may have just launched and not written anything).
    """
    discovered: list[DiscoveredPane] = []
    for pane in list_panes(session_name):
        if not has_claude_child(pane.pane_pid):
            continue
        slug = cwd_to_slug(Path(pane.cwd))
        jsonl = latest_jsonl_for_slug(projects_root, slug)
        if jsonl is None:
            continue
        discovered.append(
            DiscoveredPane(
                pane=pane,
                project_slug=slug,
                session_uuid=jsonl.stem,
                jsonl_path=jsonl,
            )
        )
    return discovered


def execute_resume(
    *,
    pane_id: str,
    session_uuid: str,
    send_keys_fn: Callable[..., None] = None,
    sleep_fn: Callable[[float], None] = _time.sleep,
) -> None:
    """Inject the resume sequence into a tmux pane.

    Sequence:
      1. C-c to flush the stuck TUI (no-op if it had already exited cleanly)
      2. 500ms pause to let the shell redraw its prompt
      3. `claude --resume <uuid>` + Enter

    send_keys_fn is injected for testability; defaults to tmux.send_keys at runtime.
    """
    if send_keys_fn is None:
        from claude_resume.tmux import send_keys as send_keys_fn  # type: ignore[misc]
    send_keys_fn(pane_id, "C-c", enter=False)
    sleep_fn(0.5)
    send_keys_fn(pane_id, f"claude --resume {session_uuid}", enter=True)
