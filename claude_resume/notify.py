"""Notification dispatchers. Pluggable so v0.3 can add Discord without changing callers."""
from __future__ import annotations

import subprocess
from typing import Protocol


class Notifier(Protocol):
    def notify(self, *, event: str, title: str, message: str) -> None:
        """Dispatch a notification. `event` is one of: limit_hit, resumed, error."""
        ...


class NoopNotifier:
    """No-op notifier for tests and CI."""

    def notify(self, *, event: str, title: str, message: str) -> None:
        return


def _escape_applescript(s: str) -> str:
    """Escape a string for embedding inside an AppleScript double-quoted literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


class OsaScriptNotifier:
    """macOS native banner notifications via `osascript`."""

    def notify(self, *, event: str, title: str, message: str) -> None:
        script = (
            f'display notification "{_escape_applescript(message)}" '
            f'with title "{_escape_applescript(title)}"'
        )
        subprocess.run(["osascript", "-e", script], check=False)
