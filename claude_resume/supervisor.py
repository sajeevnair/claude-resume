"""Supervisor daemon: pane scanner + JSONL watcher + resume orchestration."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time as _time
from typing import Callable, Optional

from claude_resume.discovery import cwd_to_slug, has_claude_child, latest_jsonl_for_slug
from claude_resume.notify import Notifier
from claude_resume.state import load_state, save_state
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


def handle_limit_hit(
    *,
    state_path: Path,
    pane_id: str,
    reset_at: datetime,  # aware UTC
    notifier: Notifier,
    schedule_wake_fn: Callable[[datetime], bool],
    resume_fn: Callable[[str, str], None],
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    sleep_fn: Callable[[float], None] = _time.sleep,
    wake_buffer_seconds: int = 30,
) -> None:
    """Full hot-path handler for a single limit hit on a tracked pane.

    Steps:
      1. Look up tracked pane; record last_limit_hit_at + last_reset_at.
      2. Schedule wake for (reset - buffer), local time.
      3. Notify "limit_hit".
      4. Sleep until reset.
      5. Call resume_fn(pane_id, session_uuid).
      6. Record last_resumed_at, increment resume_count.
      7. Notify "resumed".

    All scheduling/sleep/resume are injected for testability.
    """
    state = load_state(state_path)
    pane = state.tracked_panes.get(pane_id)
    if pane is None:
        return  # pane was pruned between JSONL event and handling

    pane.last_limit_hit_at = now_fn().isoformat()
    pane.last_reset_at = reset_at.isoformat()
    save_state(state_path, state)

    wake_at = (reset_at - timedelta(seconds=wake_buffer_seconds)).astimezone()
    schedule_wake_fn(wake_at)

    notifier.notify(
        event="limit_hit",
        title="claude-resume",
        message=f"pane {pane_id} ({pane.cwd}): limit hit, resuming at {reset_at.astimezone().strftime('%-I:%M%p').lower()}",
    )

    remaining = (reset_at - now_fn()).total_seconds()
    if remaining > 0:
        sleep_fn(remaining)

    resume_fn(pane_id, pane.session_uuid)

    # Reload state (file may have changed during sleep)
    state = load_state(state_path)
    pane = state.tracked_panes.get(pane_id)
    if pane is not None:
        pane.last_resumed_at = now_fn().isoformat()
        pane.resume_count += 1
        save_state(state_path, state)

    notifier.notify(
        event="resumed",
        title="claude-resume",
        message=f"pane {pane_id}: resumed",
    )
