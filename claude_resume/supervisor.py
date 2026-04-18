"""Supervisor daemon: pane scanner + JSONL watcher + resume orchestration."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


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
