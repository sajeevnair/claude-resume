"""Supervisor daemon: pane scanner + JSONL watcher + resume orchestration."""
from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time as _time
from typing import Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from claude_resume.discovery import cwd_to_slug, has_claude_child, latest_jsonl_for_slug
from claude_resume.notify import Notifier, OsaScriptNotifier
from claude_resume.state import SupervisorHeartbeat, TrackedPane, load_state, prune_panes, save_state
from claude_resume.tmux import Pane, list_panes
from claude_resume.wake import schedule_wake


log = logging.getLogger("claude_resume.supervisor")


LIMIT_RE = re.compile(r"Claude AI usage limit reached\|(\d{10})")

# New-format marker text: "resets 2pm (America/Vancouver)" or "resets 2:30pm (<tz>)".
_RESET_RE = re.compile(
    r"resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*\(([^)]+)\)",
    re.IGNORECASE,
)


def parse_reset_timestamp(ts: str) -> datetime:
    """Parse a 10-digit unix timestamp string into an aware UTC datetime."""
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def parse_reset_text(text: str, *, reference_time: datetime) -> Optional[datetime]:
    """Extract a 'resets <H>[:MM]<am|pm> (<IANA tz>)' marker from text.

    Returns the next occurrence of that local time in the given timezone,
    strictly after reference_time, as an aware UTC datetime. Returns None if
    no marker is found or the timezone is unknown.
    """
    m = _RESET_RE.search(text)
    if not m:
        return None
    hour12 = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) else 0
    meridiem = m.group(3).lower()
    tzname = m.group(4).strip()
    try:
        tz = ZoneInfo(tzname)
    except ZoneInfoNotFoundError:
        return None
    hour24 = (hour12 % 12) + (12 if meridiem == "pm" else 0)
    ref_local = reference_time.astimezone(tz)
    target_local = ref_local.replace(hour=hour24, minute=minute, second=0, microsecond=0)
    if target_local <= ref_local:
        target_local += timedelta(days=1)
    return target_local.astimezone(timezone.utc)


def _parse_entry_timestamp(ts: Optional[object]) -> Optional[datetime]:
    """Parse a JSONL entry's 'timestamp' field (e.g., '2026-04-19T19:30:00.000Z')."""
    if not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def find_limit_reset_in_tail(
    jsonl_path: Path,
    *,
    tail_bytes: int = 64 * 1024,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> Optional[datetime]:
    """Scan the tail of a JSONL for a rate-limit marker.

    Detection order (last match in the tail wins within each format):
      1. New format (Claude Code v2.1+): structured JSONL entry with
         top-level ``"error": "rate_limit"`` and a ``message.content[].text``
         like ``"You're out of extra usage · resets 2pm (America/Vancouver)"``.
         The entry's own ``timestamp`` is used as the reference for
         next-occurrence rollover when present, falling back to ``now_fn()``.
      2. Legacy format: ``"Claude AI usage limit reached|<10-digit unix ts>"``.

    Returns an aware UTC datetime, or None. Missing file -> None.
    """
    try:
        size = jsonl_path.stat().st_size
    except FileNotFoundError:
        return None
    with jsonl_path.open("rb") as f:
        if size > tail_bytes:
            f.seek(size - tail_bytes)
        data = f.read().decode("utf-8", errors="replace")

    # Pass 1: new-format structured entries. Iterate forward so the last match wins.
    # Pre-filter with a cheap substring check (works for both compact JSONL from
    # claude-code and pretty-printed json.dumps output in tests) before the
    # stricter JSON parse + error-code check.
    latest: Optional[datetime] = None
    for line in data.splitlines():
        if "rate_limit" not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("error") != "rate_limit":
            continue
        text = ""
        message = obj.get("message")
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, list):
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "text":
                        text = c.get("text", "")
                        break
        ref = _parse_entry_timestamp(obj.get("timestamp")) or now_fn()
        reset = parse_reset_text(text, reference_time=ref)
        if reset is not None:
            latest = reset
    if latest is not None:
        return latest

    # Pass 2: legacy regex fallback.
    matches = list(LIMIT_RE.finditer(data))
    if matches:
        return parse_reset_timestamp(matches[-1].group(1))
    return None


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
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    wake_buffer_seconds: int = 30,
) -> None:
    """Detection-only handler for a single limit hit on a tracked pane.

    Steps:
      1. Look up tracked pane; record last_limit_hit_at + last_reset_at.
      2. Schedule an OS wake for (reset - buffer), local time.
      3. Notify "limit_hit".

    The resume itself is NOT done here. It is driven by ``resume_due_panes`` on
    the main supervisor loop once ``reset_at`` passes. Persisting the reset time
    and resuming from the loop (rather than sleeping in this thread until reset)
    is what makes resumption durable: a supervisor restart during the — often
    hours-long — wait no longer loses the pending resume. The scheduled ``pmset``
    wake ensures the Mac is awake for the loop to act at reset time.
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


def resume_due_panes(
    *,
    state_path: Path,
    notifier: Notifier,
    resume_fn: Optional[Callable[[str, str], None]] = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> int:
    """Resume any tracked pane whose usage-limit reset has passed but that has not
    been resumed for that reset yet.

    This is the durable counterpart to the old in-thread sleep. The reset time is
    persisted on the pane (``last_reset_at``); every supervisor tick — including
    the first tick after a restart — re-evaluates it here. A pane is *due* when:

      * ``last_reset_at`` is set and now >= that reset, and
      * it has not been resumed for that reset — ``last_resumed_at`` is None or
        strictly older than ``last_reset_at`` (a later reset than the last resume
        means a fresh limit hit that still needs servicing).

    ``resume_fn`` is injected for tests; in production it drives ``execute_resume``.
    Returns the number of panes resumed this call.
    """
    if resume_fn is None:
        resume_fn = lambda pid, uuid: execute_resume(pane_id=pid, session_uuid=uuid)
    state = load_state(state_path)
    now = now_fn()
    resumed = 0
    for pane_id, pane in state.tracked_panes.items():
        if pane.last_reset_at is None:
            continue
        reset_at = datetime.fromisoformat(pane.last_reset_at)
        if now < reset_at:
            continue  # not due yet
        if (
            pane.last_resumed_at is not None
            and datetime.fromisoformat(pane.last_resumed_at) >= reset_at
        ):
            continue  # already resumed for this reset
        log.info("reset passed for pane %s (reset %s) — resuming", pane_id, reset_at)
        resume_fn(pane_id, pane.session_uuid)
        pane.last_resumed_at = now.isoformat()
        pane.resume_count += 1
        save_state(state_path, state)
        notifier.notify(
            event="resumed",
            title="claude-resume",
            message=f"pane {pane_id}: resumed",
        )
        resumed += 1
    return resumed


def _spawn_limit_hit_handler(
    *,
    state_path: Path,
    notifier: Notifier,
    pane_id: str,
    reset_at: datetime,
) -> None:
    """Start the handle_limit_hit worker thread with production dependencies wired in."""
    t = threading.Thread(
        target=handle_limit_hit,
        kwargs=dict(
            state_path=state_path,
            pane_id=pane_id,
            reset_at=reset_at,
            notifier=notifier,
            schedule_wake_fn=schedule_wake,
        ),
        daemon=True,
    )
    t.start()


def scan_tracked_jsonls_for_limits(
    *,
    state_path: Path,
    notifier: Notifier,
    dispatch_fn: Optional[Callable[[str, datetime], None]] = None,
) -> int:
    """Scan each tracked pane's JSONL and dispatch handle_limit_hit for any unseen marker.

    This is a polling counterpart to ``_LimitHitHandler.on_modified``: watchdog's
    FSEvents-based modified notifications can be missed across sleep/wake or long
    idle periods on macOS, so the main supervisor loop calls this every tick to
    guarantee detection within ``scan_interval_seconds``.

    Deduplication is the same as the event handler: a pane whose ``last_reset_at``
    already equals the discovered ``reset_at.isoformat()`` is skipped.

    ``dispatch_fn`` is injected for tests. In production it starts a worker thread
    running ``handle_limit_hit``; in tests it records the call.

    Returns the number of panes dispatched this call.
    """
    state = load_state(state_path)
    dispatched = 0
    for pane_id, pane in state.tracked_panes.items():
        jsonl = Path(pane.jsonl_path)
        if not jsonl.exists():
            continue
        reset_at = find_limit_reset_in_tail(jsonl)
        if reset_at is None:
            continue
        if pane.last_reset_at == reset_at.isoformat():
            continue
        log.info("periodic scan: limit hit on pane %s, reset at %s", pane_id, reset_at)
        if dispatch_fn is None:
            _spawn_limit_hit_handler(
                state_path=state_path,
                notifier=notifier,
                pane_id=pane_id,
                reset_at=reset_at,
            )
        else:
            dispatch_fn(pane_id, reset_at)
        dispatched += 1
    return dispatched


class _LimitHitHandler(FileSystemEventHandler):
    def __init__(self, state_path: Path, notifier: Notifier):
        self._state_path = state_path
        self._notifier = notifier

    def on_modified(self, event):
        if event.is_directory:
            return
        path = Path(event.src_path)
        state = load_state(self._state_path)
        # Find which tracked pane owns this JSONL.
        matched: Optional[TrackedPane] = None
        for pane in state.tracked_panes.values():
            if Path(pane.jsonl_path) == path:
                matched = pane
                break
        if matched is None:
            return
        reset_at = find_limit_reset_in_tail(path)
        if reset_at is None:
            return
        # Avoid handling the same marker twice (marker is the tail's last match;
        # we re-fire only if last_reset_at differs from what we see now).
        if matched.last_reset_at == reset_at.isoformat():
            return
        log.info("limit hit on pane %s, reset at %s", matched.pane_id, reset_at)
        _spawn_limit_hit_handler(
            state_path=self._state_path,
            notifier=self._notifier,
            pane_id=matched.pane_id,
            reset_at=reset_at,
        )


def _acquire_lock(pid_path: Path):
    """Acquire an exclusive flock on pid_path. Raises RuntimeError if another supervisor holds it."""
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(pid_path, "w")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise RuntimeError(f"supervisor already running (lock held on {pid_path})")
    fh.write(str(os.getpid()))
    fh.flush()
    return fh  # caller keeps this open for process lifetime


def run_supervisor(
    *,
    state_dir: Path,
    workbench_session: str,
    projects_root: Path,
    scan_interval_seconds: float = 5.0,
    notifier: Optional[Notifier] = None,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """Main daemon loop. Blocks until stop_event is set (for tests) or SIGINT."""
    state_path = state_dir / "state.json"
    pid_path = state_dir / "supervisor.pid"
    notifier = notifier or OsaScriptNotifier()
    stop_event = stop_event or threading.Event()

    lock_fh = _acquire_lock(pid_path)  # held open for process lifetime to keep flock
    log.info("supervisor started (pid=%s)", os.getpid())

    # Record supervisor heartbeat in state
    now_iso = datetime.now().astimezone().isoformat()
    state = load_state(state_path)
    state.supervisor = SupervisorHeartbeat(
        pid=os.getpid(), started_at=now_iso, last_heartbeat_at=now_iso
    )
    save_state(state_path, state)

    # watchdog observer on ~/.claude/projects
    handler = _LimitHitHandler(state_path=state_path, notifier=notifier)
    observer = Observer()
    observer.schedule(handler, str(projects_root), recursive=True)
    observer.start()

    try:
        while not stop_event.wait(scan_interval_seconds):
            # Pane scan
            discovered = scan_workbench(workbench_session, projects_root)
            state = load_state(state_path)
            active_ids = {d.pane.pane_id for d in discovered}
            state = prune_panes(state, active_ids)
            for d in discovered:
                existing = state.tracked_panes.get(d.pane.pane_id)
                first_seen = existing.first_seen_at if existing else datetime.now().astimezone().isoformat()
                state.tracked_panes[d.pane.pane_id] = TrackedPane(
                    pane_id=d.pane.pane_id,
                    tmux_session=workbench_session,
                    tmux_window=workbench_session,  # simplified for v0.1; refine later
                    cwd=d.pane.cwd,
                    project_slug=d.project_slug,
                    session_uuid=d.session_uuid,
                    jsonl_path=str(d.jsonl_path),
                    first_seen_at=first_seen,
                    last_limit_hit_at=existing.last_limit_hit_at if existing else None,
                    last_reset_at=existing.last_reset_at if existing else None,
                    last_resumed_at=existing.last_resumed_at if existing else None,
                    resume_count=existing.resume_count if existing else 0,
                )
            if state.supervisor:
                state.supervisor.last_heartbeat_at = datetime.now().astimezone().isoformat()
            save_state(state_path, state)

            # Periodic rescan of tracked JSONLs. Watchdog's on_modified is the
            # primary detector, but FSEvents can miss modifications across sleep
            # or long idle periods; this poll guarantees detection within one
            # scan_interval.
            scan_tracked_jsonls_for_limits(state_path=state_path, notifier=notifier)

            # Durable resume: act on any pane whose persisted reset has passed.
            # Runs every tick — including the first tick after a restart — so a
            # limit recorded by a prior process is still resumed. This replaces
            # the old sleep-in-a-thread model that lost pending resumes on restart.
            resume_due_panes(state_path=state_path, notifier=notifier)
    finally:
        observer.stop()
        observer.join(timeout=2)
        log.info("supervisor shutting down")
