from __future__ import annotations

import threading
from pathlib import Path

from claude_resume.state import State, TrackedPane, load_state, prune_panes, save_state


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


class TestPruneState:
    def _make_pane(self, pane_id: str) -> "TrackedPane":
        return TrackedPane(
            pane_id=pane_id,
            tmux_session="claude-work",
            tmux_window="claude-work:0",
            cwd="/Users/x/code/y",
            project_slug="-Users-x-code-y",
            session_uuid="uuid",
            jsonl_path="/tmp/x.jsonl",
            first_seen_at="2026-04-17T00:00:00-07:00",
        )

    def test_removes_panes_not_in_active_set(self):
        state = State(
            tracked_panes={
                "%1": self._make_pane("%1"),
                "%2": self._make_pane("%2"),
                "%3": self._make_pane("%3"),
            }
        )
        pruned = prune_panes(state, active_pane_ids={"%1", "%3"})
        assert set(pruned.tracked_panes.keys()) == {"%1", "%3"}

    def test_keeps_all_when_all_active(self):
        state = State(
            tracked_panes={
                "%1": self._make_pane("%1"),
                "%2": self._make_pane("%2"),
            }
        )
        pruned = prune_panes(state, active_pane_ids={"%1", "%2"})
        assert set(pruned.tracked_panes.keys()) == {"%1", "%2"}

    def test_empty_active_set_removes_all(self):
        state = State(tracked_panes={"%1": self._make_pane("%1")})
        pruned = prune_panes(state, active_pane_ids=set())
        assert pruned.tracked_panes == {}


class TestConcurrentSave:
    """Regression for the supervisor.log crash: when several panes share one
    account they hit the usage limit in the same second, so multiple
    `handle_limit_hit` threads call `save_state` concurrently. A fixed temp
    filename made them race on `tmp.replace(path)` — one thread renamed the
    shared temp away, the next got FileNotFoundError and its handler died
    before ever scheduling the wake/resume.
    """

    def _pane(self, pane_id: str) -> TrackedPane:
        return TrackedPane(
            pane_id=pane_id,
            tmux_session="claude-work",
            tmux_window="claude-work:0",
            cwd="/Users/x/code/y",
            project_slug="-Users-x-code-y",
            session_uuid="uuid",
            jsonl_path="/tmp/x.jsonl",
            first_seen_at="2026-04-17T00:00:00-07:00",
        )

    def test_concurrent_saves_do_not_race(self, tmp_state_dir: Path):
        state_path = tmp_state_dir / "state.json"
        n_threads, iterations = 8, 60
        barrier = threading.Barrier(n_threads)
        errors: list[BaseException] = []

        def worker(pane_id: str) -> None:
            state = State(tracked_panes={pane_id: self._pane(pane_id)})
            try:
                for _ in range(iterations):
                    barrier.wait()  # line all writers up on each write to force overlap
                    save_state(state_path, state)
            except BaseException as exc:  # noqa: BLE001 - capture race for assertion
                errors.append(exc)
                barrier.abort()  # release peers so the test can't hang

        threads = [
            threading.Thread(target=worker, args=(f"%{i}",)) for i in range(n_threads)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors, f"save_state raced under concurrency: {errors!r}"
        # And the surviving file is still valid, loadable JSON.
        assert len(load_state(state_path).tracked_panes) == 1
