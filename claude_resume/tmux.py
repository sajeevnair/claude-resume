"""Thin wrapper over tmux subprocess calls.

All calls go through run() which captures stdout+stderr. Errors are returned
as non-zero exit codes, not exceptions, so callers can treat "session doesn't
exist" as a normal empty-result case.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass


_LIST_PANES_FORMAT = "#{pane_id}\t#{pane_pid}\t#{pane_current_path}"


@dataclass(frozen=True)
class Pane:
    pane_id: str
    pane_pid: int
    cwd: str


def list_panes(session_name: str) -> list[Pane]:
    """List all panes in the given tmux session. Returns [] if session doesn't exist."""
    result = subprocess.run(
        ["tmux", "list-panes", "-s", "-t", session_name, "-F", _LIST_PANES_FORMAT],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return []
    panes: list[Pane] = []
    for line in result.stdout.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        try:
            pid = int(parts[1])
        except ValueError:
            continue
        panes.append(Pane(pane_id=parts[0], pane_pid=pid, cwd=parts[2]))
    return panes


def send_keys(pane_id: str, keys: str, *, enter: bool) -> None:
    """Send keystrokes to a tmux pane. If enter=True, append a literal Enter keypress."""
    argv = ["tmux", "send-keys", "-t", pane_id, keys]
    if enter:
        argv.append("Enter")
    subprocess.run(argv, check=False)


def has_session(name: str) -> bool:
    """True if a tmux session with the given name exists."""
    result = subprocess.run(
        ["tmux", "has-session", "-t", name],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def new_session(name: str) -> None:
    """Create a new detached tmux session with the given name."""
    subprocess.run(
        ["tmux", "new-session", "-d", "-s", name],
        check=False,
    )
