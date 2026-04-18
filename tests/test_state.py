from __future__ import annotations

from pathlib import Path

from claude_resume.state import State, TrackedPane, load_state, save_state


class TestStateRoundtrip:
    def test_empty_state_roundtrips(self, tmp_state_dir: Path):
        state_path = tmp_state_dir / "state.json"
        original = State(version=2, tracked_panes={}, supervisor=None)
        save_state(state_path, original)
        loaded = load_state(state_path)
        assert loaded == original

    def test_state_with_tracked_pane_roundtrips(self, tmp_state_dir: Path, session_uuid: str):
        state_path = tmp_state_dir / "state.json"
        pane = TrackedPane(
            pane_id="%42",
            tmux_session="claude-work",
            tmux_window="claude-work:1",
            cwd="/Users/x/code/y",
            project_slug="-Users-x-code-y",
            session_uuid=session_uuid,
            jsonl_path=f"/Users/x/.claude/projects/-Users-x-code-y/{session_uuid}.jsonl",
            first_seen_at="2026-04-17T08:30:00-07:00",
        )
        original = State(version=2, tracked_panes={"%42": pane}, supervisor=None)
        save_state(state_path, original)
        loaded = load_state(state_path)
        assert loaded == original
        assert loaded.tracked_panes["%42"].session_uuid == session_uuid

    def test_load_returns_default_when_file_missing(self, tmp_state_dir: Path):
        result = load_state(tmp_state_dir / "missing.json")
        assert result == State(version=2, tracked_panes={}, supervisor=None)
