from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from claude_resume.discovery import cwd_to_slug
from claude_resume.notify import NoopNotifier
from claude_resume.supervisor import (
    LIMIT_RE,
    execute_resume,
    find_limit_reset_in_tail,
    handle_limit_hit,
    parse_reset_text,
    parse_reset_timestamp,
    resume_due_panes,
    run_supervisor,
    scan_tracked_jsonls_for_limits,
    scan_workbench,
)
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


def _tracked_pane(session_uuid: str, jsonl_path: str, **overrides):
    from claude_resume.state import TrackedPane

    base = dict(
        pane_id="%42",
        tmux_session="claude-work",
        tmux_window="claude-work:0",
        cwd="/Users/x/code/y",
        project_slug="-Users-x-code-y",
        session_uuid=session_uuid,
        jsonl_path=jsonl_path,
        first_seen_at="2026-04-17T08:00:00-07:00",
    )
    base.update(overrides)
    return TrackedPane(**base)


class TestHandleLimitHit:
    """handle_limit_hit is detection-only now: it persists the reset time and
    schedules the OS wake, but does NOT sleep or resume. Resumption is driven by
    resume_due_panes on the main loop, so it survives a supervisor restart.
    """

    def test_records_reset_and_schedules_wake_without_resuming(
        self, tmp_path: Path, session_uuid: str
    ):
        from claude_resume.state import State, load_state, save_state

        state_path = tmp_path / "state.json"
        pane = _tracked_pane(session_uuid, str(tmp_path / "fake.jsonl"))
        save_state(state_path, State(tracked_panes={"%42": pane}))

        reset_at = datetime(2026, 4, 16, 1, 0, 0, tzinfo=timezone.utc)
        schedule_calls: list[datetime] = []

        handle_limit_hit(
            state_path=state_path,
            pane_id="%42",
            reset_at=reset_at,
            notifier=NoopNotifier(),
            schedule_wake_fn=lambda at: (schedule_calls.append(at), True)[1],
            now_fn=lambda: reset_at,
            wake_buffer_seconds=30,
        )

        assert len(schedule_calls) == 1  # OS wake scheduled
        reloaded = load_state(state_path)
        p = reloaded.tracked_panes["%42"]
        assert p.last_reset_at == reset_at.isoformat()  # reset persisted for durability
        assert p.last_limit_hit_at is not None
        # No resume happens in this function.
        assert p.resume_count == 0
        assert p.last_resumed_at is None


class TestResumeDuePanes:
    """resume_due_panes resumes any pane whose persisted reset has passed and that
    hasn't been resumed for that reset yet — the durable replacement for the old
    in-thread sleep. Because it reads state from disk, it resumes correctly even
    when the limit was recorded by a *previous* supervisor process (restart).
    """

    def test_resumes_from_persisted_state_after_restart(
        self, tmp_path: Path, session_uuid: str
    ):
        from claude_resume.state import State, load_state, save_state

        state_path = tmp_path / "state.json"
        reset_at = datetime(2026, 4, 20, 8, 0, 0, tzinfo=timezone.utc)
        # As if a prior process recorded the limit hit, then died during the wait.
        pane = _tracked_pane(
            session_uuid, str(tmp_path / "x.jsonl"),
            last_limit_hit_at="2026-04-20T02:00:00+00:00",
            last_reset_at=reset_at.isoformat(),
        )
        save_state(state_path, State(tracked_panes={"%42": pane}))

        resume_calls: list[tuple[str, str]] = []
        n = resume_due_panes(
            state_path=state_path,
            notifier=NoopNotifier(),
            resume_fn=lambda pid, uuid: resume_calls.append((pid, uuid)),
            now_fn=lambda: reset_at + timedelta(minutes=1),  # reset has passed
        )

        assert n == 1
        assert resume_calls == [("%42", session_uuid)]
        p = load_state(state_path).tracked_panes["%42"]
        assert p.resume_count == 1
        assert p.last_resumed_at is not None

    def test_does_not_resume_before_reset(self, tmp_path: Path, session_uuid: str):
        from claude_resume.state import State, save_state

        state_path = tmp_path / "state.json"
        reset_at = datetime(2026, 4, 20, 8, 0, 0, tzinfo=timezone.utc)
        pane = _tracked_pane(
            session_uuid, str(tmp_path / "x.jsonl"), last_reset_at=reset_at.isoformat()
        )
        save_state(state_path, State(tracked_panes={"%42": pane}))

        resume_calls: list[tuple[str, str]] = []
        n = resume_due_panes(
            state_path=state_path,
            notifier=NoopNotifier(),
            resume_fn=lambda pid, uuid: resume_calls.append((pid, uuid)),
            now_fn=lambda: reset_at - timedelta(minutes=1),  # not due yet
        )
        assert n == 0
        assert resume_calls == []

    def test_does_not_double_resume_same_reset(self, tmp_path: Path, session_uuid: str):
        from claude_resume.state import State, save_state

        state_path = tmp_path / "state.json"
        reset_at = datetime(2026, 4, 20, 8, 0, 0, tzinfo=timezone.utc)
        # Already resumed for this reset.
        pane = _tracked_pane(
            session_uuid, str(tmp_path / "x.jsonl"),
            last_reset_at=reset_at.isoformat(),
            last_resumed_at=(reset_at + timedelta(seconds=5)).isoformat(),
            resume_count=1,
        )
        save_state(state_path, State(tracked_panes={"%42": pane}))

        resume_calls: list[tuple[str, str]] = []
        n = resume_due_panes(
            state_path=state_path,
            notifier=NoopNotifier(),
            resume_fn=lambda pid, uuid: resume_calls.append((pid, uuid)),
            now_fn=lambda: reset_at + timedelta(hours=1),
        )
        assert n == 0
        assert resume_calls == []

    def test_resumes_again_after_a_new_later_reset(self, tmp_path: Path, session_uuid: str):
        from claude_resume.state import State, save_state

        state_path = tmp_path / "state.json"
        first_reset = datetime(2026, 4, 20, 8, 0, 0, tzinfo=timezone.utc)
        second_reset = datetime(2026, 4, 20, 19, 0, 0, tzinfo=timezone.utc)
        # Resumed for the first reset; a second, later limit hit was then recorded.
        pane = _tracked_pane(
            session_uuid, str(tmp_path / "x.jsonl"),
            last_reset_at=second_reset.isoformat(),
            last_resumed_at=(first_reset + timedelta(seconds=5)).isoformat(),
            resume_count=1,
        )
        save_state(state_path, State(tracked_panes={"%42": pane}))

        resume_calls: list[tuple[str, str]] = []
        n = resume_due_panes(
            state_path=state_path,
            notifier=NoopNotifier(),
            resume_fn=lambda pid, uuid: resume_calls.append((pid, uuid)),
            now_fn=lambda: second_reset + timedelta(minutes=1),
        )
        assert n == 1
        assert resume_calls == [("%42", session_uuid)]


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


# ---------------------------------------------------------------------------
# New-format rate-limit marker tests (Claude Code v2.1.x)
#
# Claude Code changed the rate-limit marker from a legacy
#   "Claude AI usage limit reached|<unix_ts>"
# string into a structured synthetic assistant message with top-level
#   "error": "rate_limit"
# and natural-language reset text like
#   "You're out of extra usage · resets 2pm (America/Vancouver)".
#
# The old regex never matches the new format, which caused the supervisor to
# silently miss every limit hit on Apr 19 2026. These tests pin the new
# behavior against real-world JSONL fixtures harvested from ~/.claude/projects.
# ---------------------------------------------------------------------------

import json


class TestParseResetText:
    """parse_reset_text('resets 2pm (America/Vancouver)', reference_time=...) -> next UTC datetime."""

    def test_returns_none_for_text_without_marker(self):
        now = datetime(2026, 4, 19, 19, 0, 0, tzinfo=timezone.utc)
        assert parse_reset_text("just a normal message", reference_time=now) is None

    def test_parses_2pm_vancouver_when_reference_is_before_target_today(self):
        # 2026-04-19 12:30 PDT (America/Vancouver, UTC-7) = 19:30 UTC
        # Expected reset: 2026-04-19 14:00 PDT = 21:00 UTC
        ref = datetime(2026, 4, 19, 19, 30, 0, tzinfo=timezone.utc)
        dt = parse_reset_text("resets 2pm (America/Vancouver)", reference_time=ref)
        assert dt == datetime(2026, 4, 19, 21, 0, 0, tzinfo=timezone.utc)

    def test_parses_2pm_vancouver_when_reference_is_after_target_rolls_to_tomorrow(self):
        # 2026-04-19 15:30 PDT = 22:30 UTC -> next 2pm Vancouver is tomorrow
        # Expected reset: 2026-04-20 14:00 PDT = 21:00 UTC
        ref = datetime(2026, 4, 19, 22, 30, 0, tzinfo=timezone.utc)
        dt = parse_reset_text("resets 2pm (America/Vancouver)", reference_time=ref)
        assert dt == datetime(2026, 4, 20, 21, 0, 0, tzinfo=timezone.utc)

    def test_parses_3am_next_morning(self):
        # Reference: 2026-04-15 06:00 UTC (= 23:00 on 04-14 Vancouver PDT).
        # Next 3am Vancouver from 23:00 is the upcoming morning (2026-04-15 03:00 PDT = 10:00 UTC).
        ref = datetime(2026, 4, 15, 6, 0, 0, tzinfo=timezone.utc)
        dt = parse_reset_text("resets 3am (America/Vancouver)", reference_time=ref)
        assert dt == datetime(2026, 4, 15, 10, 0, 0, tzinfo=timezone.utc)

    def test_parses_12pm_as_noon(self):
        # 2026-04-19 08:00 PDT = 15:00 UTC; next noon PDT = 19:00 UTC.
        ref = datetime(2026, 4, 19, 15, 0, 0, tzinfo=timezone.utc)
        dt = parse_reset_text("resets 12pm (America/Vancouver)", reference_time=ref)
        assert dt == datetime(2026, 4, 19, 19, 0, 0, tzinfo=timezone.utc)

    def test_parses_12am_as_midnight(self):
        # 2026-04-19 20:00 PDT = 03:00 UTC on 04-20; next midnight PDT is 00:00 04-20 PDT = 07:00 UTC 04-20.
        ref = datetime(2026, 4, 19, 22, 0, 0, tzinfo=timezone.utc)  # 15:00 PDT
        dt = parse_reset_text("resets 12am (America/Vancouver)", reference_time=ref)
        assert dt == datetime(2026, 4, 20, 7, 0, 0, tzinfo=timezone.utc)

    def test_parses_explicit_minutes(self):
        # "resets 2:30pm (America/Vancouver)" -> 14:30 PDT = 21:30 UTC.
        ref = datetime(2026, 4, 19, 19, 0, 0, tzinfo=timezone.utc)
        dt = parse_reset_text("resets 2:30pm (America/Vancouver)", reference_time=ref)
        assert dt == datetime(2026, 4, 19, 21, 30, 0, tzinfo=timezone.utc)

    def test_extracts_marker_from_longer_prose(self):
        # Real-world text surrounds the marker with descriptive prose.
        ref = datetime(2026, 4, 19, 19, 0, 0, tzinfo=timezone.utc)
        dt = parse_reset_text(
            "You're out of extra usage · resets 2pm (America/Vancouver)",
            reference_time=ref,
        )
        assert dt == datetime(2026, 4, 19, 21, 0, 0, tzinfo=timezone.utc)


class TestFindLimitResetInTailNewFormat:
    """find_limit_reset_in_tail also detects the new JSONL-structured format."""

    def _write_rate_limit_entry(self, path: Path, *, text: str, ts_iso: str) -> None:
        entry = {
            "parentUuid": "aaa",
            "type": "assistant",
            "uuid": "bbb",
            "timestamp": ts_iso,
            "message": {
                "model": "<synthetic>",
                "role": "assistant",
                "content": [{"type": "text", "text": text}],
                "stop_reason": "stop_sequence",
            },
            "error": "rate_limit",
            "isApiErrorMessage": True,
            "apiErrorStatus": 429,
        }
        path.write_text(json.dumps(entry) + "\n")

    def test_detects_new_format_rate_limit_entry(self, tmp_path: Path):
        p = tmp_path / "session.jsonl"
        # Reference the marker timestamp (12:30 PDT) for next-occurrence rollover.
        self._write_rate_limit_entry(
            p,
            text="You're out of extra usage · resets 2pm (America/Vancouver)",
            ts_iso="2026-04-19T19:30:00.000Z",
        )
        dt = find_limit_reset_in_tail(
            p, now_fn=lambda: datetime(2026, 4, 19, 19, 30, 0, tzinfo=timezone.utc)
        )
        assert dt == datetime(2026, 4, 19, 21, 0, 0, tzinfo=timezone.utc)

    def test_ignores_non_rate_limit_errors(self, tmp_path: Path):
        p = tmp_path / "session.jsonl"
        entry = {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "something broke"}]},
            "error": "some_other_error",
            "isApiErrorMessage": True,
        }
        p.write_text(json.dumps(entry) + "\n")
        assert find_limit_reset_in_tail(
            p, now_fn=lambda: datetime(2026, 4, 19, 19, 30, 0, tzinfo=timezone.utc)
        ) is None

    def test_picks_most_recent_when_multiple_rate_limit_entries(self, tmp_path: Path):
        # Two rate-limit entries; the later one (3pm) should win over the earlier (2pm).
        p = tmp_path / "session.jsonl"
        lines = []
        for text, ts in [
            ("You're out of extra usage · resets 2pm (America/Vancouver)",
             "2026-04-19T19:30:00.000Z"),
            ("You're out of extra usage · resets 3pm (America/Vancouver)",
             "2026-04-19T20:30:00.000Z"),
        ]:
            lines.append(json.dumps({
                "type": "assistant",
                "timestamp": ts,
                "message": {"content": [{"type": "text", "text": text}]},
                "error": "rate_limit",
            }))
        p.write_text("\n".join(lines) + "\n")
        dt = find_limit_reset_in_tail(
            p, now_fn=lambda: datetime(2026, 4, 19, 20, 30, 0, tzinfo=timezone.utc)
        )
        # 3pm PDT = 22:00 UTC
        assert dt == datetime(2026, 4, 19, 22, 0, 0, tzinfo=timezone.utc)

    def test_real_world_fixture_detects_rate_limit(self):
        """Reads the harvested real-world fixture containing multiple rate-limit variants.

        The fixture's last marker is '3am (America/Vancouver)' harvested from a
        live JSONL; with a fixed reference time just before that, we should get
        the upcoming 3am Vancouver.
        """
        fx = Path(__file__).parent / "fixtures" / "rate_limit_new_format.jsonl"
        # 2026-04-15 06:00 UTC = 23:00 PDT on 04-14 -> next 3am PDT = 2026-04-15 10:00 UTC.
        ref = datetime(2026, 4, 15, 6, 0, 0, tzinfo=timezone.utc)
        dt = find_limit_reset_in_tail(fx, now_fn=lambda: ref)
        assert dt == datetime(2026, 4, 15, 10, 0, 0, tzinfo=timezone.utc)

    def test_legacy_format_still_detected(self, tmp_path: Path):
        """Pre-2.1 sessions with the old 'Claude AI usage limit reached|<ts>' format still work."""
        p = tmp_path / "legacy.jsonl"
        p.write_text(
            '{"role":"user","content":"hi"}\n'
            '{"role":"system","error":"Claude AI usage limit reached|1776301200"}\n'
        )
        dt = find_limit_reset_in_tail(p)
        assert dt == datetime(2026, 4, 16, 1, 0, 0, tzinfo=timezone.utc)

    def test_finds_marker_beyond_legacy_16kb_window(self, tmp_path: Path):
        """Sessions with lots of chatter after the marker should still detect it.

        The old implementation scanned only the last 16 KB of the file, so a
        marker written early in a long session would scroll out of view.
        """
        p = tmp_path / "chatty.jsonl"
        marker = json.dumps({
            "type": "assistant",
            "timestamp": "2026-04-19T19:30:00.000Z",
            "message": {"content": [{"type": "text",
                                     "text": "You're out of extra usage · resets 2pm (America/Vancouver)"}]},
            "error": "rate_limit",
        })
        # Write marker first, then ~32 KB of normal activity after it.
        filler_line = json.dumps({"type": "user", "message": {"content": "x" * 200}}) + "\n"
        p.write_text(marker + "\n" + filler_line * 200)
        dt = find_limit_reset_in_tail(
            p, now_fn=lambda: datetime(2026, 4, 19, 19, 30, 0, tzinfo=timezone.utc)
        )
        assert dt == datetime(2026, 4, 19, 21, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Periodic JSONL scanning (for the overnight/sleep case where watchdog's
# on_modified does not fire reliably after a rate-limit marker is written).
# ---------------------------------------------------------------------------


class TestScanTrackedJsonlsForLimits:
    """scan_tracked_jsonls_for_limits dispatches handle_limit_hit for any tracked pane
    whose JSONL contains an unseen rate-limit marker.
    """

    def _write_rate_limit_jsonl(self, path: Path, *, text: str, ts_iso: str) -> None:
        entry = {
            "type": "assistant",
            "timestamp": ts_iso,
            "message": {"content": [{"type": "text", "text": text}]},
            "error": "rate_limit",
        }
        path.write_text(json.dumps(entry) + "\n")

    def _state_with_pane(self, state_path: Path, jsonl: Path, session_uuid: str, **overrides):
        from claude_resume.state import State, TrackedPane, save_state
        pane = TrackedPane(
            pane_id="%42",
            tmux_session="claude-work",
            tmux_window="claude-work",
            cwd="/Users/x/code/y",
            project_slug="-Users-x-code-y",
            session_uuid=session_uuid,
            jsonl_path=str(jsonl),
            first_seen_at="2026-04-19T12:00:00-07:00",
            **overrides,
        )
        save_state(state_path, State(tracked_panes={"%42": pane}))

    def test_dispatches_when_jsonl_has_unseen_marker(self, tmp_path: Path, session_uuid: str):
        jsonl = tmp_path / "session.jsonl"
        # Entry ts 12:30 PDT; "resets 2pm" -> 14:00 PDT = 21:00 UTC.
        self._write_rate_limit_jsonl(
            jsonl,
            text="You're out of extra usage · resets 2pm (America/Vancouver)",
            ts_iso="2026-04-19T19:30:00.000Z",
        )
        state_path = tmp_path / "state.json"
        self._state_with_pane(state_path, jsonl, session_uuid)

        dispatched: list[tuple[str, datetime]] = []
        scan_tracked_jsonls_for_limits(
            state_path=state_path,
            notifier=NoopNotifier(),
            dispatch_fn=lambda pid, ts: dispatched.append((pid, ts)),
        )
        assert dispatched == [
            ("%42", datetime(2026, 4, 19, 21, 0, 0, tzinfo=timezone.utc))
        ]

    def test_does_not_dispatch_when_last_reset_at_already_matches(
        self, tmp_path: Path, session_uuid: str
    ):
        jsonl = tmp_path / "session.jsonl"
        self._write_rate_limit_jsonl(
            jsonl,
            text="You're out of extra usage · resets 2pm (America/Vancouver)",
            ts_iso="2026-04-19T19:30:00.000Z",
        )
        state_path = tmp_path / "state.json"
        # Pane already recorded the same reset — scan should be a no-op.
        self._state_with_pane(
            state_path, jsonl, session_uuid,
            last_reset_at="2026-04-19T21:00:00+00:00",
        )

        dispatched: list[tuple[str, datetime]] = []
        scan_tracked_jsonls_for_limits(
            state_path=state_path,
            notifier=NoopNotifier(),
            dispatch_fn=lambda pid, ts: dispatched.append((pid, ts)),
        )
        assert dispatched == []

    def test_skips_pane_whose_jsonl_does_not_exist(
        self, tmp_path: Path, session_uuid: str
    ):
        state_path = tmp_path / "state.json"
        self._state_with_pane(state_path, tmp_path / "missing.jsonl", session_uuid)

        dispatched: list[tuple[str, datetime]] = []
        scan_tracked_jsonls_for_limits(
            state_path=state_path,
            notifier=NoopNotifier(),
            dispatch_fn=lambda pid, ts: dispatched.append((pid, ts)),
        )
        assert dispatched == []

    def test_no_dispatch_when_jsonl_has_no_marker(
        self, tmp_path: Path, session_uuid: str
    ):
        jsonl = tmp_path / "session.jsonl"
        jsonl.write_text('{"type":"user","message":{"content":"hi"}}\n')
        state_path = tmp_path / "state.json"
        self._state_with_pane(state_path, jsonl, session_uuid)

        dispatched: list[tuple[str, datetime]] = []
        scan_tracked_jsonls_for_limits(
            state_path=state_path,
            notifier=NoopNotifier(),
            dispatch_fn=lambda pid, ts: dispatched.append((pid, ts)),
        )
        assert dispatched == []

    def test_dispatches_across_multiple_panes(
        self, tmp_path: Path, session_uuid: str
    ):
        from claude_resume.state import State, TrackedPane, save_state
        j1 = tmp_path / "a.jsonl"
        j2 = tmp_path / "b.jsonl"
        self._write_rate_limit_jsonl(
            j1, text="resets 2pm (America/Vancouver)",
            ts_iso="2026-04-19T19:30:00.000Z",
        )
        self._write_rate_limit_jsonl(
            j2, text="resets 3pm (America/Vancouver)",
            ts_iso="2026-04-19T20:30:00.000Z",
        )
        state_path = tmp_path / "state.json"
        panes = {
            "%42": TrackedPane(
                pane_id="%42", tmux_session="claude-work", tmux_window="claude-work",
                cwd="/Users/x/code/a", project_slug="-Users-x-code-a",
                session_uuid=session_uuid, jsonl_path=str(j1),
                first_seen_at="2026-04-19T12:00:00-07:00",
            ),
            "%43": TrackedPane(
                pane_id="%43", tmux_session="claude-work", tmux_window="claude-work",
                cwd="/Users/x/code/b", project_slug="-Users-x-code-b",
                session_uuid=session_uuid, jsonl_path=str(j2),
                first_seen_at="2026-04-19T12:00:00-07:00",
            ),
        }
        save_state(state_path, State(tracked_panes=panes))

        dispatched: list[tuple[str, datetime]] = []
        scan_tracked_jsonls_for_limits(
            state_path=state_path,
            notifier=NoopNotifier(),
            dispatch_fn=lambda pid, ts: dispatched.append((pid, ts)),
        )
        assert sorted(dispatched) == sorted([
            ("%42", datetime(2026, 4, 19, 21, 0, 0, tzinfo=timezone.utc)),
            ("%43", datetime(2026, 4, 19, 22, 0, 0, tzinfo=timezone.utc)),
        ])


class TestRunSupervisorPeriodicScan:
    """Main loop must invoke scan_tracked_jsonls_for_limits each tick so a marker
    written while the handler's watchdog was idle or asleep still gets processed.
    """

    def test_main_loop_invokes_periodic_scan(self, tmp_path: Path, session_uuid: str):
        cwd = tmp_path / "proj"
        cwd.mkdir()
        projects_root = tmp_path / "projects"
        projects_root.mkdir()
        slug = cwd_to_slug(cwd)
        slug_dir = projects_root / slug
        slug_dir.mkdir()
        jsonl = slug_dir / f"{session_uuid}.jsonl"
        jsonl.write_text("{}\n")

        state_dir = tmp_path / "claude-resume"
        stop = threading.Event()

        def _list_panes(name):
            stop.set()
            return [Pane(pane_id="%42", pane_pid=99100, cwd=str(cwd))]

        scan_calls: list[dict] = []

        def _fake_scan(**kwargs):
            scan_calls.append(kwargs)
            return 0

        with patch("claude_resume.supervisor.list_panes", side_effect=_list_panes), \
             patch("claude_resume.supervisor.has_claude_child", return_value=True), \
             patch("claude_resume.supervisor.Observer"), \
             patch("claude_resume.supervisor.scan_tracked_jsonls_for_limits",
                   side_effect=_fake_scan):
            run_supervisor(
                state_dir=state_dir,
                workbench_session="claude-work",
                projects_root=projects_root,
                scan_interval_seconds=0.05,
                notifier=NoopNotifier(),
                stop_event=stop,
            )

        assert len(scan_calls) >= 1
        # Each call should have gotten a state_path keyword pointing at our state file.
        assert scan_calls[0]["state_path"] == state_dir / "state.json"

    def test_main_loop_invokes_resume_due_panes(self, tmp_path: Path, session_uuid: str):
        """The durable resume check must run every tick (and thus on the first tick
        after a restart), so a reset recorded by a prior process gets resumed."""
        cwd = tmp_path / "proj"
        cwd.mkdir()
        projects_root = tmp_path / "projects"
        projects_root.mkdir()
        slug = cwd_to_slug(cwd)
        slug_dir = projects_root / slug
        slug_dir.mkdir()
        (slug_dir / f"{session_uuid}.jsonl").write_text("{}\n")

        state_dir = tmp_path / "claude-resume"
        stop = threading.Event()

        def _list_panes(name):
            stop.set()
            return [Pane(pane_id="%42", pane_pid=99100, cwd=str(cwd))]

        resume_calls: list[dict] = []

        with patch("claude_resume.supervisor.list_panes", side_effect=_list_panes), \
             patch("claude_resume.supervisor.has_claude_child", return_value=True), \
             patch("claude_resume.supervisor.Observer"), \
             patch("claude_resume.supervisor.resume_due_panes",
                   side_effect=lambda **kw: resume_calls.append(kw) or 0):
            run_supervisor(
                state_dir=state_dir,
                workbench_session="claude-work",
                projects_root=projects_root,
                scan_interval_seconds=0.05,
                notifier=NoopNotifier(),
                stop_event=stop,
            )

        assert len(resume_calls) >= 1
        assert resume_calls[0]["state_path"] == state_dir / "state.json"
