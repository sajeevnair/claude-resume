"""macOS wake scheduling via pmset.

pmset schedule wake "MM/DD/YYYY HH:MM:SS" requires sudo. v0.1.0 expects the
user to have a NOPASSWD sudoers entry for pmset. The probe function exists
but fallback to caffeinate is deferred to v0.2.0.
"""
from __future__ import annotations

import subprocess
from datetime import datetime


def format_pmset_datetime(dt: datetime) -> str:
    """Format a datetime as pmset expects: MM/DD/YYYY HH:MM:SS in local time."""
    return dt.strftime("%m/%d/%Y %H:%M:%S")


def can_pmset_without_password() -> bool:
    """Probe whether `sudo -n pmset -g` succeeds without prompting.

    The -n flag tells sudo to fail instead of prompting. If this returns True,
    schedule_wake() will work silently. If False, we log a warning; v0.2.0
    will add caffeinate fallback.
    """
    result = subprocess.run(
        ["sudo", "-n", "pmset", "-g"],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def schedule_wake(at: datetime) -> bool:
    """Schedule a one-shot Mac wake for the given local datetime.

    Returns True on success, False if pmset fails (e.g., no sudo access,
    date in the past, power-management denial).
    """
    result = subprocess.run(
        ["sudo", "-n", "pmset", "schedule", "wake", format_pmset_datetime(at)],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0
