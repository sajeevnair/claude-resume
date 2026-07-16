"""State persistence for claude-resume.

State is a JSON file at ~/.claude-resume/state.json, keyed by tmux pane_id.
Writes are atomic: write to .tmp, fsync, rename.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


STATE_VERSION = 2


@dataclass
class TrackedPane:
    pane_id: str
    tmux_session: str
    tmux_window: str
    cwd: str
    project_slug: str
    session_uuid: str
    jsonl_path: str
    first_seen_at: str
    last_limit_hit_at: Optional[str] = None
    last_reset_at: Optional[str] = None
    last_resumed_at: Optional[str] = None
    resume_count: int = 0


@dataclass
class SupervisorHeartbeat:
    pid: int
    started_at: str
    last_heartbeat_at: str


@dataclass
class State:
    version: int = STATE_VERSION
    tracked_panes: dict[str, TrackedPane] = field(default_factory=dict)
    supervisor: Optional[SupervisorHeartbeat] = None


def load_state(path: Path) -> State:
    """Load state from path. Returns a fresh default State if path doesn't exist."""
    if not path.exists():
        return State()
    raw = json.loads(path.read_text())
    panes = {
        pid: TrackedPane(**p) for pid, p in raw.get("tracked_panes", {}).items()
    }
    supervisor_raw = raw.get("supervisor")
    supervisor = SupervisorHeartbeat(**supervisor_raw) if supervisor_raw else None
    return State(
        version=raw.get("version", STATE_VERSION),
        tracked_panes=panes,
        supervisor=supervisor,
    )


def save_state(path: Path, state: State) -> None:
    """Atomic save: write to a unique temp file, fsync, rename.

    The temp name is unique per call (not a fixed ``<path>.tmp``) because several
    ``handle_limit_hit`` threads can save concurrently when panes sharing one
    account hit the usage limit at once. A shared temp file let one thread's
    ``replace`` move the file out from under another, whose ``replace`` then died
    with FileNotFoundError — aborting the handler before it scheduled the resume.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": state.version,
        "tracked_panes": {pid: asdict(p) for pid, p in state.tracked_panes.items()},
        "supervisor": asdict(state.supervisor) if state.supervisor else None,
    }
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)  # atomic; each thread renames its own temp file
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def prune_panes(state: State, active_pane_ids: set[str]) -> State:
    """Return a copy of state with tracked_panes restricted to active_pane_ids."""
    kept = {
        pid: pane for pid, pane in state.tracked_panes.items() if pid in active_pane_ids
    }
    return State(
        version=state.version,
        tracked_panes=kept,
        supervisor=state.supervisor,
    )
