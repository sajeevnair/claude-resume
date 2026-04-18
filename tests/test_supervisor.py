from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from claude_resume.discovery import cwd_to_slug
from claude_resume.supervisor import LIMIT_RE, execute_resume, find_limit_reset_in_tail, parse_reset_timestamp, scan_workbench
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
