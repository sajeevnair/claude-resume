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
