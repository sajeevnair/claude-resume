from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from claude_resume.discovery import cwd_to_slug
from claude_resume.notify import NoopNotifier
from claude_resume.supervisor import LIMIT_RE, execute_resume, find_limit_reset_in_tail, handle_limit_hit, parse_reset_timestamp, run_supervisor, scan_workbench
from claude_resume.tmux import Pane


class TestLimitRegex:
    def test_matches_json_envelope(self):
        line = '{"role":"system","error":"Claude AI usage limit reached|1776301200"}'
        m = LIMIT_RE.search(line)
        assert m is not None
        assert m.group(1) == "1776301200"

    def test_matches_plain_marker(self):
        line = "Claude AI usage limit reached|1776301200"
        m = LIMIT_RE.search(line)
        assert m is not None
        assert m.group(1) == "1776301200"

    def test_no_match_on_normal_activity(self):
        line = '{"role":"assistant","content":"hello"}'
        assert LIMIT_RE.search(line) is None

    def test_requires_10_digit_timestamp(self):
        line = "Claude AI usage limit reached|123456789"
        assert LIMIT_RE.search(line) is None
        line = "Claude AI usage limit reached|1776301200"
        assert LIMIT_RE.search(line) is not None


class TestParseResetTimestamp:
    def test_parses_unix_timestamp_to_utc(self):
        dt = parse_reset_timestamp("1776301200")
        assert dt == datetime(2026, 4, 16, 1, 0, 0, tzinfo=timezone.utc)


class TestFindLimitResetInTail:
    def test_returns_none_for_normal_jsonl(self, tmp_path: Path):
        p = tmp_path / "normal.jsonl"
        p.write_text('{"role":"user","content":"hi"}\n')
        assert find_limit_reset_in_tail(p) is None

    def test_finds_reset_ts_in_last_line(self, tmp_path: Path):
        p = tmp_path / "hit.jsonl"
        p.write_text(
            '{"role":"user","content":"keep going"}\n'
            '{"role":"system","error":"Claude AI usage limit reached|1776301200"}\n'
        )
        dt = find_limit_reset_in_tail(p)
        assert dt == datetime(2026, 4, 16, 1, 0, 0, tzinfo=timezone.utc)

    def test_handles_missing_file(self, tmp_path: Path):
        assert find_limit_reset_in_tail(tmp_path / "missing.jsonl") is None


class TestScanWorkbench:
    def test_finds_pane_with_claude_and_maps_jsonl(self, tmp_path: Path, session_uuid: str):
        # Set up: one tmux pane whose cwd maps to a project dir with a fresh JSONL.
        cwd = tmp_path / "Users" / "x" / "code" / "y"
        cwd.mkdir(parents=True)
        projects_root = tmp_path / ".claude" / "projects"
        # Use the real slug function so the test is platform-independent;
        # hand-rolled `/`→`-` breaks on macOS where tmp_path contains `_`.
        slug = cwd_to_slug(cwd)
        slug_dir = projects_root / slug
        slug_dir.mkdir(parents=True)
        jsonl = slug_dir / f"{session_uuid}.jsonl"
        jsonl.write_text("{}\n")

        fake_panes = [Pane(pane_id="%42", pane_pid=99100, cwd=str(cwd))]

        with patch("claude_resume.supervisor.list_panes", return_value=fake_panes), \
             patch("claude_resume.supervisor.has_claude_child", return_value=True):
            discovered = scan_workbench(
                session_name="claude-work",
                projects_root=projects_root,
            )
        assert len(discovered) == 1
        d = discovered[0]
        assert d.pane.pane_id == "%42"
        assert d.jsonl_path == jsonl
        assert d.session_uuid == session_uuid

    def test_ignores_pane_without_claude(self, tmp_path: Path):
        fake_panes = [Pane(pane_id="%42", pane_pid=99100, cwd="/tmp")]
        with patch("claude_resume.supervisor.list_panes", return_value=fake_panes), \
             patch("claude_resume.supervisor.has_claude_child", return_value=False):
            assert scan_workbench("claude-work", tmp_path) == []

    def test_skips_pane_when_no_jsonl_exists_yet(self, tmp_path: Path):
        cwd = tmp_path / "Users" / "x"
        cwd.mkdir(parents=True)
        fake_panes = [Pane(pane_id="%42", pane_pid=99100, cwd=str(cwd))]
        with patch("claude_resume.supervisor.list_panes", return_value=fake_panes), \
             patch("claude_resume.supervisor.has_claude_child", return_value=True):
            # projects root exists but has no slug dir yet
            projects_root = tmp_path / ".claude" / "projects"
            projects_root.mkdir(parents=True)
            assert scan_workbench("claude-work", projects_root) == []


class TestExecuteResume:
    def test_sends_ctrl_c_then_resume_command(self):
        mock_tmux_send = MagicMock()
        execute_resume(
            pane_id="%42",
            session_uuid="abc-123",
            send_keys_fn=mock_tmux_send,
            sleep_fn=lambda s: None,
        )
        assert mock_tmux_send.call_count == 2
        # First call: C-c
        assert mock_tmux_send.call_args_list[0] == call("%42", "C-c", enter=False)
        # Second call: claude --resume <uuid>
        assert mock_tmux_send.call_args_list[1] == call(
            "%42", "claude --resume abc-123", enter=True
        )

    def test_sleeps_between_ctrl_c_and_command(self):
        recorded: list[float] = []
        execute_resume(
            pane_id="%42",
            session_uuid="abc-123",
            send_keys_fn=lambda *a, **k: None,
            sleep_fn=recorded.append,
        )
        # One sleep of 0.5s between keystrokes
        assert recorded == [0.5]


class TestHandleLimitHit:
    def test_notifies_schedules_wake_sleeps_resumes_updates_state(
        self, tmp_path: Path, session_uuid: str
    ):
        # Build a state with one tracked pane.
        from claude_resume.state import State, TrackedPane, save_state

        state_path = tmp_path / "state.json"
        pane = TrackedPane(
            pane_id="%42",
            tmux_session="claude-work",
            tmux_window="claude-work:0",
            cwd="/Users/x/code/y",
            project_slug="-Users-x-code-y",
            session_uuid=session_uuid,
            jsonl_path=str(tmp_path / "fake.jsonl"),
            first_seen_at="2026-04-17T08:00:00-07:00",
        )
        state = State(tracked_panes={"%42": pane})
        save_state(state_path, state)

        notifier = NoopNotifier()
        reset_at = datetime(2026, 4, 16, 1, 0, 0, tzinfo=timezone.utc)
        schedule_calls: list[datetime] = []
        resume_calls: list[tuple[str, str]] = []
        sleep_calls: list[float] = []

        handle_limit_hit(
            state_path=state_path,
            pane_id="%42",
            reset_at=reset_at,
            notifier=notifier,
            schedule_wake_fn=lambda at: (schedule_calls.append(at), True)[1],
            resume_fn=lambda pid, uuid: resume_calls.append((pid, uuid)),
            now_fn=lambda: reset_at,  # already past reset — skip real sleep
            sleep_fn=sleep_calls.append,
            wake_buffer_seconds=30,
        )

        # schedule_wake called with reset - 30s (as local datetime)
        assert len(schedule_calls) == 1
        # resume_fn called with pane+uuid
        assert resume_calls == [("%42", session_uuid)]
        # now == reset, so remaining <= 0 — no sleep should have been invoked
        assert sleep_calls == []
        # State updated
        from claude_resume.state import load_state

        reloaded = load_state(state_path)
        assert reloaded.tracked_panes["%42"].resume_count == 1
        assert reloaded.tracked_panes["%42"].last_resumed_at is not None
        assert reloaded.tracked_panes["%42"].last_limit_hit_at is not None


class TestRunSupervisorSmoke:
    def test_single_scan_iteration_and_shutdown(self, tmp_path: Path, session_uuid: str, monkeypatch):
        # Stage a workbench with one pane running claude in a project that has a JSONL.
        cwd = tmp_path / "proj"
        cwd.mkdir()
        projects_root = tmp_path / "projects"
        projects_root.mkdir()
        # Use the real slug function; hand-rolled `/`→`-` breaks on macOS
        # where tmp_path contains `_`.
        slug = cwd_to_slug(cwd)
        slug_dir = projects_root / slug
        slug_dir.mkdir()
        jsonl = slug_dir / f"{session_uuid}.jsonl"
        jsonl.write_text("{}\n")

        state_dir = tmp_path / "claude-resume"
        stop = threading.Event()
        # Stop the loop after first scan completes.
        def _list_panes(name):
            stop.set()
            return [Pane(pane_id="%42", pane_pid=99100, cwd=str(cwd))]

        with patch("claude_resume.supervisor.list_panes", side_effect=_list_panes), \
             patch("claude_resume.supervisor.has_claude_child", return_value=True), \
             patch("claude_resume.supervisor.Observer"):  # skip real filesystem observer
            run_supervisor(
                state_dir=state_dir,
                workbench_session="claude-work",
                projects_root=projects_root,
                scan_interval_seconds=0.05,
                notifier=NoopNotifier(),
                stop_event=stop,
            )

        # After the loop, state should have one tracked pane.
        from claude_resume.state import load_state
        reloaded = load_state(state_dir / "state.json")
        assert "%42" in reloaded.tracked_panes
        assert reloaded.tracked_panes["%42"].session_uuid == session_uuid
