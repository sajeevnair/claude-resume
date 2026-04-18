# tests/test_integration.py
"""End-to-end integration test using scripts/fake-claude.sh inside a real tmux session.

Skipped automatically if tmux is not installed.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from claude_resume.discovery import cwd_to_slug
from claude_resume.notify import NoopNotifier
from claude_resume.state import load_state
from claude_resume.supervisor import run_supervisor


TMUX_AVAILABLE = shutil.which("tmux") is not None


@pytest.mark.skipif(not TMUX_AVAILABLE, reason="tmux not installed")
class TestFakeClaudeEndToEnd:
    def test_discovers_pane_with_fake_claude(self, tmp_path: Path):
        # Spin up a throwaway tmux session whose pane cwd is project_dir,
        # so scan_workbench's cwd_to_slug(pane.cwd) maps to the JSONL we stage.
        session = "cr-integration-test"
        subprocess.run(["tmux", "kill-session", "-t", session], check=False, capture_output=True)

        try:
            # Resolve paths to match what tmux reports back via pane_current_path
            # (macOS /var/folders → /private/var/folders symlink resolution).
            project_dir = (tmp_path / "fakeproj").resolve()
            project_dir.mkdir()
            projects_root = (tmp_path / ".claude" / "projects").resolve()
            projects_root.mkdir(parents=True)
            slug = cwd_to_slug(project_dir)

            subprocess.run(
                ["tmux", "new-session", "-d", "-s", session, "-c", str(project_dir)],
                check=True,
            )

            # `has_claude_child` deliberately matches only `claude` as a whole
            # command word (not `fake-claude.sh`, to avoid collisions with
            # `claude-mem` etc.). Symlink the fake into a dir as `claude`,
            # mirroring what users have on PATH in production.
            bin_dir = (tmp_path / "bin").resolve()
            bin_dir.mkdir()
            fake = Path(__file__).parent.parent / "scripts" / "fake-claude.sh"
            claude = bin_dir / "claude"
            claude.symlink_to(fake)

            # Launch fake-claude in the pane. It creates a JSONL with activity.
            subprocess.run(
                ["tmux", "send-keys", "-t", session, f"{claude} {projects_root}/{slug}", "Enter"],
                check=True,
            )
            # Wait for the JSONL to appear.
            deadline = time.time() + 5
            jsonl = None
            while time.time() < deadline:
                candidates = list((projects_root / slug).glob("*.jsonl"))
                if candidates:
                    jsonl = candidates[0]
                    break
                time.sleep(0.1)
            assert jsonl is not None, "fake-claude did not create JSONL in time"

            # Run one iteration of the supervisor loop to discover the pane.
            state_dir = tmp_path / "claude-resume"
            stop = threading.Event()

            def _stopper():
                time.sleep(1)
                stop.set()

            threading.Thread(target=_stopper, daemon=True).start()
            run_supervisor(
                state_dir=state_dir,
                workbench_session=session,
                projects_root=projects_root,
                scan_interval_seconds=0.3,
                notifier=NoopNotifier(),
                stop_event=stop,
            )

            state = load_state(state_dir / "state.json")
            # At least one pane should be tracked.
            assert len(state.tracked_panes) >= 1
        finally:
            subprocess.run(["tmux", "kill-session", "-t", session], check=False, capture_output=True)
