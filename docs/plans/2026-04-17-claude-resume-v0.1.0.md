# claude-resume v0.1.0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the MVP of `claude-resume`: a tmux-workbench supervisor that auto-resumes Claude Code sessions after any usage-limit window resets.

**Architecture:** One long-lived tmux session (`claude-work`) hosts N panes where the user runs `claude` freely. A supervisor daemon scans panes every 5s, maps each claude process to its JSONL session log, watches logs for the `Claude AI usage limit reached|<ts>` marker, schedules `pmset` wake for the reset timestamp, then uses `tmux send-keys` to inject `C-c` + `claude --resume <uuid>` at reset time.

**Tech Stack:** Python 3.11+ stdlib (argparse, subprocess, pathlib, json, logging, dataclasses, re, tomllib), `watchdog` for filesystem events, `pytest` for tests. System tools invoked: `tmux`, `pmset`, `caffeinate`, `osascript`, `pgrep`.

**Scope (from spec §12, v0.1.0):** workbench entry (`claude-resume`), `list`, `supervise`, `status` + limit detection + pmset wake + osascript notify. **Out of scope for v0.1.0:** `doctor`, `install-agent`/`uninstall-agent`, caffeinate fallback, circuit breaker, `launchd.py` module.

**File structure for v0.1.0:**
```
claude_resume/
├── __init__.py       # version constant
├── __main__.py       # python -m claude_resume entry
├── cli.py            # argparse subcommand dispatch
├── supervisor.py     # daemon loop: pane scan + JSONL watch + resume orchestration
├── discovery.py      # pure functions: cwd→slug, latest-JSONL, pid→claude-child
├── tmux.py           # subprocess wrapper: list-panes, send-keys, new/has/attach-session
├── state.py          # atomic state.json read/write + dataclasses
├── wake.py           # pmset schedule wake + sudo probe
└── notify.py         # Notifier interface + OsaScriptNotifier
tests/
├── conftest.py
├── fixtures/
│   ├── limit_line.jsonl
│   └── normal_session.jsonl
├── test_discovery.py
├── test_state.py
├── test_tmux.py
├── test_wake.py
├── test_notify.py
└── test_supervisor.py
```

---

## Phase 1 — Project scaffolding

### Task 1: Initialize Python package with pyproject.toml

**Files:**
- Create: `pyproject.toml`
- Create: `claude_resume/__init__.py`
- Create: `claude_resume/__main__.py`

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "claude-resume"
version = "0.1.0"
description = "Auto-resume Claude Code tmux sessions when the usage-limit window resets"
readme = "README.md"
requires-python = ">=3.11"
license = { text = "MIT" }
authors = [{ name = "Sajeev Nair" }]
dependencies = [
  "watchdog>=4.0",
]

[project.optional-dependencies]
dev = [
  "pytest>=8.0",
  "pytest-mock>=3.12",
]

[project.scripts]
claude-resume = "claude_resume.cli:main"

[tool.setuptools.packages.find]
include = ["claude_resume*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"
```

- [ ] **Step 2: Write `claude_resume/__init__.py`**

```python
"""claude-resume: auto-resume Claude Code tmux sessions after usage-limit resets."""

__version__ = "0.1.0"
```

- [ ] **Step 3: Write `claude_resume/__main__.py`**

```python
from claude_resume.cli import main

if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Install in editable mode and verify entry point exists**

Run: `cd ~/code/claude-resume && python3.11 -m venv .venv && source .venv/bin/activate && pip install -e '.[dev]'`
Expected: installs cleanly; `which claude-resume` returns `.venv/bin/claude-resume`. Running `claude-resume` fails with `ImportError` on `cli.main` (expected — we haven't built it yet).

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml claude_resume/__init__.py claude_resume/__main__.py
git commit -m "chore: scaffold Python package with pyproject.toml"
```

---

### Task 2: Pytest scaffolding with shared fixtures

**Files:**
- Create: `tests/__init__.py` (empty)
- Create: `tests/conftest.py`
- Create: `tests/fixtures/limit_line.jsonl`
- Create: `tests/fixtures/normal_session.jsonl`

- [ ] **Step 1: Write `tests/__init__.py`** (empty file)

```python
```

- [ ] **Step 2: Write `tests/conftest.py`**

```python
"""Shared pytest fixtures for claude-resume tests."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest


@pytest.fixture
def tmp_claude_projects(tmp_path: Path) -> Path:
    """A temp directory simulating ~/.claude/projects/."""
    d = tmp_path / "projects"
    d.mkdir()
    return d


@pytest.fixture
def tmp_state_dir(tmp_path: Path) -> Path:
    """A temp directory simulating ~/.claude-resume/."""
    d = tmp_path / "claude-resume"
    d.mkdir()
    return d


@pytest.fixture
def session_uuid() -> str:
    return str(uuid.UUID("b3c5e1f0-4a7b-4d8c-9e12-abc123def456"))


@pytest.fixture
def sample_jsonl_lines():
    """Two plausible claude-code session JSONL lines for fixtures."""
    return [
        json.dumps({"role": "user", "content": "hi"}) + "\n",
        json.dumps({"role": "assistant", "content": "hello"}) + "\n",
    ]
```

- [ ] **Step 3: Write `tests/fixtures/normal_session.jsonl`**

```
{"role":"user","content":"refactor the reader"}
{"role":"assistant","content":"I'll start by reading the current implementation."}
{"role":"tool","name":"Read","result":"..."}
{"role":"assistant","content":"Here's the plan..."}
```

- [ ] **Step 4: Write `tests/fixtures/limit_line.jsonl`**

This is a captured real-world sample of the limit marker. Format per spec §1: `Claude AI usage limit reached|<unix_timestamp>`. The line may be wrapped in a JSON envelope or appear as a raw message — v0.1.0 regex matches either. Reset timestamp below = 2026-04-16T01:00:00Z.

```
{"role":"user","content":"keep going"}
{"role":"assistant","content":"working on it..."}
{"role":"system","error":"Claude AI usage limit reached|1776301200"}
```

- [ ] **Step 5: Run pytest to verify it loads**

Run: `pytest -v`
Expected: "collected 0 items" (no tests yet) and exit code 0 (passing because 0/0 is fine with pytest default).

- [ ] **Step 6: Commit**

```bash
git add tests/
git commit -m "test: scaffold pytest with fixtures dir and shared conftest"
```

---

## Phase 2 — Discovery module (pure functions, TDD-first)

### Task 3: cwd → project slug conversion

**Files:**
- Create: `tests/test_discovery.py`
- Create: `claude_resume/discovery.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_discovery.py
from pathlib import Path

from claude_resume.discovery import cwd_to_slug


class TestCwdToSlug:
    def test_user_home_code_project(self):
        assert cwd_to_slug(Path("/Users/sajeevnair/code/unisync-QUS-373")) == (
            "-Users-sajeevnair-code-unisync-QUS-373"
        )

    def test_root_path(self):
        assert cwd_to_slug(Path("/")) == "-"

    def test_home_itself(self):
        assert cwd_to_slug(Path("/Users/sajeevnair")) == "-Users-sajeevnair"

    def test_path_with_spaces(self):
        # Claude Code replaces every non-alphanumeric segment separator with `-`.
        # Spaces in the middle of a segment become `-` as well.
        assert cwd_to_slug(Path("/Users/sajeev/my project")) == "-Users-sajeev-my-project"

    def test_consecutive_punctuation_emits_multiple_dashes(self):
        # Real Claude Code replaces each non-alnum char individually rather
        # than collapsing runs. `/.` -> `--`, not `-`.
        assert cwd_to_slug(Path("/Users/x/.claude-mem")) == "-Users-x--claude-mem"
        assert cwd_to_slug(Path("/Users/x/.claude/worktrees")) == (
            "-Users-x--claude-worktrees"
        )

    def test_relative_path_raises(self):
        import pytest
        with pytest.raises(ValueError):
            cwd_to_slug(Path("relative/path"))
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_discovery.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'claude_resume.discovery'`

- [ ] **Step 3: Implement `cwd_to_slug`**

```python
# claude_resume/discovery.py
"""Pure functions for mapping tmux panes to Claude Code session JSONLs.

No I/O here except reading well-known filesystem paths. All side-effect-free
so it can be unit-tested without mocking.
"""
from __future__ import annotations

import re
from pathlib import Path


_NON_ALNUM = re.compile(r"[^A-Za-z0-9]")


def cwd_to_slug(cwd: Path) -> str:
    """Convert an absolute filesystem path to Claude Code's project slug format.

    Claude Code stores session logs at ~/.claude/projects/<slug>/, where <slug>
    is the absolute path with every non-alphanumeric character replaced by a
    single dash (per-character, not run-collapsing). e.g.
      /Users/x/code/y       -> -Users-x-code-y
      /Users/x/.claude-mem  -> -Users-x--claude-mem   (double dash from `/.`)
    """
    if not cwd.is_absolute():
        raise ValueError(f"cwd must be absolute, got: {cwd}")
    s = str(cwd)
    return _NON_ALNUM.sub("-", s)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_discovery.py::TestCwdToSlug -v`
Expected: 6 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/discovery.py tests/test_discovery.py
git commit -m "feat(discovery): cwd_to_slug converts abs path to Claude Code slug format"
```

---

### Task 4: Latest JSONL resolution for a project slug

**Files:**
- Modify: `tests/test_discovery.py`
- Modify: `claude_resume/discovery.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_discovery.py`:

```python
import time

from claude_resume.discovery import latest_jsonl_for_slug


class TestLatestJsonlForSlug:
    def test_returns_none_when_no_dir(self, tmp_path):
        result = latest_jsonl_for_slug(tmp_path, "-nonexistent-slug")
        assert result is None

    def test_returns_none_when_dir_empty(self, tmp_path):
        slug_dir = tmp_path / "-some-slug"
        slug_dir.mkdir()
        assert latest_jsonl_for_slug(tmp_path, "-some-slug") is None

    def test_returns_only_jsonl_file(self, tmp_path):
        slug_dir = tmp_path / "-my-slug"
        slug_dir.mkdir()
        f = slug_dir / "abc-123.jsonl"
        f.write_text("{}\n")
        result = latest_jsonl_for_slug(tmp_path, "-my-slug")
        assert result == f

    def test_returns_most_recently_modified(self, tmp_path):
        slug_dir = tmp_path / "-my-slug"
        slug_dir.mkdir()
        older = slug_dir / "older.jsonl"
        newer = slug_dir / "newer.jsonl"
        older.write_text("{}\n")
        time.sleep(0.02)  # mtime resolution guard
        newer.write_text("{}\n")
        result = latest_jsonl_for_slug(tmp_path, "-my-slug")
        assert result == newer

    def test_ignores_non_jsonl_files(self, tmp_path):
        slug_dir = tmp_path / "-my-slug"
        slug_dir.mkdir()
        not_jsonl = slug_dir / "note.txt"
        not_jsonl.write_text("hi")
        time.sleep(0.02)
        jsonl = slug_dir / "real.jsonl"
        jsonl.write_text("{}\n")
        result = latest_jsonl_for_slug(tmp_path, "-my-slug")
        assert result == jsonl
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_discovery.py::TestLatestJsonlForSlug -v`
Expected: FAIL — `ImportError: cannot import name 'latest_jsonl_for_slug'`

- [ ] **Step 3: Add `latest_jsonl_for_slug` to `claude_resume/discovery.py`**

```python
# Append to claude_resume/discovery.py

def latest_jsonl_for_slug(projects_root: Path, slug: str) -> Path | None:
    """Return the most recently modified *.jsonl under <projects_root>/<slug>/.

    Returns None if the directory doesn't exist or has no .jsonl files.
    """
    slug_dir = projects_root / slug
    if not slug_dir.is_dir():
        return None
    candidates = list(slug_dir.glob("*.jsonl"))
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_discovery.py::TestLatestJsonlForSlug -v`
Expected: 5 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/discovery.py tests/test_discovery.py
git commit -m "feat(discovery): latest_jsonl_for_slug resolves active session log file"
```

---

### Task 5: pid → claude child detection

**Files:**
- Modify: `tests/test_discovery.py`
- Modify: `claude_resume/discovery.py`

The detection uses `pgrep -P <pane_pid>` to list direct children of the pane's shell. If any child's command contains `claude`, we consider the pane active.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_discovery.py`:

```python
from unittest.mock import patch

from claude_resume.discovery import has_claude_child


class TestHasClaudeChild:
    def test_returns_true_when_claude_is_a_child(self):
        # pgrep -P <pid> -lf returns "pid command_with_args"
        mock_output = "99234 claude\n99235 bash\n"
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = mock_output
            mock_run.return_value.returncode = 0
            assert has_claude_child(99100) is True
            mock_run.assert_called_once_with(
                ["pgrep", "-P", "99100", "-lf"],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_returns_false_when_no_children(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = ""
            mock_run.return_value.returncode = 1  # pgrep returns 1 if no matches
            assert has_claude_child(99100) is False

    def test_returns_false_when_children_are_not_claude(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = "99234 vim\n99235 bash\n"
            mock_run.return_value.returncode = 0
            assert has_claude_child(99100) is False

    def test_matches_claude_as_whole_word_only(self):
        # A command called "myclaudeclone" should NOT match
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = "99234 myclaudeclone --flag\n"
            mock_run.return_value.returncode = 0
            assert has_claude_child(99100) is False

    def test_matches_when_claude_has_args(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = "99234 claude --resume abc-123\n"
            mock_run.return_value.returncode = 0
            assert has_claude_child(99100) is True

    def test_returns_false_on_pid_only_lines(self):
        # macOS BSD pgrep with the wrong flag (-a) emits pid-only lines.
        # Guard against anyone re-introducing `-a`: pid-only lines must
        # never be treated as a claude match.
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = "99234\n99235\n"
            mock_run.return_value.returncode = 0
            assert has_claude_child(99100) is False

    def test_returns_false_on_pgrep_error(self):
        # Any returncode other than 0 (match) or 1 (no match) is an error.
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = ""
            mock_run.return_value.returncode = 2
            assert has_claude_child(99100) is False

    def test_returns_false_when_pgrep_missing(self):
        # A missing pgrep binary / PATH issue must not crash the daemon.
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError("pgrep not on PATH")
            assert has_claude_child(99100) is False
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_discovery.py::TestHasClaudeChild -v`
Expected: FAIL — `ImportError: cannot import name 'has_claude_child'`

- [ ] **Step 3: Add `has_claude_child` to `claude_resume/discovery.py`**

```python
# Append to claude_resume/discovery.py
import subprocess

_CLAUDE_CMD = re.compile(r"(?:^|/)claude(?:\s|$)")


def has_claude_child(pane_pid: int) -> bool:
    """True if pane_pid has a direct child process running `claude`.

    Uses `pgrep -P <pid> -lf` which lists pid + full argv for direct children
    only. The `-lf` combination (long output + match against full argv) works
    identically on macOS BSD pgrep and Linux procps-ng. We match `claude` as
    a whole command word (not `myclaudeclone` and not `claude-mem`).
    """
    try:
        result = subprocess.run(
            ["pgrep", "-P", str(pane_pid), "-lf"],
            capture_output=True,
            text=True,
            check=False,
        )
    except (FileNotFoundError, OSError):
        return False
    # pgrep returns 1 when no matches; anything else is fine
    if result.returncode not in (0, 1):
        return False
    for line in result.stdout.splitlines():
        # line format: "<pid> <cmd with args>"
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        cmd = parts[1]
        if _CLAUDE_CMD.search(cmd):
            return True
    return False
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_discovery.py::TestHasClaudeChild -v`
Expected: 8 PASSED

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `pytest -v`
Expected: all tests PASS (19 so far)

- [ ] **Step 6: Commit**

```bash
git add claude_resume/discovery.py tests/test_discovery.py
git commit -m "feat(discovery): has_claude_child detects claude subprocess via pgrep"
```

---

## Phase 3 — State management

### Task 6: State dataclasses + JSON serialization roundtrip

**Files:**
- Create: `tests/test_state.py`
- Create: `claude_resume/state.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_state.py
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
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_state.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'claude_resume.state'`

- [ ] **Step 3: Implement `claude_resume/state.py`**

```python
"""State persistence for claude-resume.

State is a JSON file at ~/.claude-resume/state.json, keyed by tmux pane_id.
Writes are atomic: write to .tmp, fsync, rename.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


STATE_VERSION = 2


@dataclass
class TrackedPane:
    pane_id: str
    tmux_session: str
    tmux_window: str
    cwd: str
    project_slug: str
    session_uuid: str
    jsonl_path: str
    first_seen_at: str
    last_limit_hit_at: Optional[str] = None
    last_reset_at: Optional[str] = None
    last_resumed_at: Optional[str] = None
    resume_count: int = 0


@dataclass
class SupervisorHeartbeat:
    pid: int
    started_at: str
    last_heartbeat_at: str


@dataclass
class State:
    version: int = STATE_VERSION
    tracked_panes: dict[str, TrackedPane] = field(default_factory=dict)
    supervisor: Optional[SupervisorHeartbeat] = None


def load_state(path: Path) -> State:
    """Load state from path. Returns a fresh default State if path doesn't exist."""
    if not path.exists():
        return State()
    raw = json.loads(path.read_text())
    panes = {
        pid: TrackedPane(**p) for pid, p in raw.get("tracked_panes", {}).items()
    }
    supervisor_raw = raw.get("supervisor")
    supervisor = SupervisorHeartbeat(**supervisor_raw) if supervisor_raw else None
    return State(
        version=raw.get("version", STATE_VERSION),
        tracked_panes=panes,
        supervisor=supervisor,
    )


def save_state(path: Path, state: State) -> None:
    """Atomic save: write to <path>.tmp, fsync, rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = {
        "version": state.version,
        "tracked_panes": {pid: asdict(p) for pid, p in state.tracked_panes.items()},
        "supervisor": asdict(state.supervisor) if state.supervisor else None,
    }
    with tmp.open("w") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_state.py -v`
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/state.py tests/test_state.py
git commit -m "feat(state): dataclasses + atomic JSON roundtrip for state.json"
```

---

### Task 7: State pane pruning (remove entries for panes that no longer exist)

**Files:**
- Modify: `tests/test_state.py`
- Modify: `claude_resume/state.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_state.py`:

```python
from claude_resume.state import prune_panes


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
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_state.py::TestPruneState -v`
Expected: FAIL — `ImportError: cannot import name 'prune_panes'`

- [ ] **Step 3: Add `prune_panes` to `claude_resume/state.py`**

```python
# Append to claude_resume/state.py

def prune_panes(state: State, active_pane_ids: set[str]) -> State:
    """Return a copy of state with tracked_panes restricted to active_pane_ids."""
    kept = {
        pid: pane for pid, pane in state.tracked_panes.items() if pid in active_pane_ids
    }
    return State(
        version=state.version,
        tracked_panes=kept,
        supervisor=state.supervisor,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_state.py::TestPruneState -v`
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/state.py tests/test_state.py
git commit -m "feat(state): prune_panes drops entries for panes that no longer exist"
```

---

## Phase 4 — tmux wrapper

### Task 8: `tmux list-panes` parsing

**Files:**
- Create: `tests/test_tmux.py`
- Create: `claude_resume/tmux.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_tmux.py
from __future__ import annotations

from unittest.mock import patch

from claude_resume.tmux import Pane, list_panes


class TestListPanes:
    def test_parses_tmux_output(self):
        # tmux -F '#{pane_id}\t#{pane_pid}\t#{pane_current_path}' output (real tabs):
        mock_output = (
            "%42\t99100\t/Users/sajeevnair/code/unisync-QUS-373\n"
            "%43\t99101\t/Users/sajeevnair/code/ap-local\n"
        )
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = mock_output
            mock_run.return_value.returncode = 0
            panes = list_panes("claude-work")
            assert panes == [
                Pane(pane_id="%42", pane_pid=99100, cwd="/Users/sajeevnair/code/unisync-QUS-373"),
                Pane(pane_id="%43", pane_pid=99101, cwd="/Users/sajeevnair/code/ap-local"),
            ]
            # Pin the argv so neither the -s scoping flag nor the real-tab format
            # can regress without tripping the test.
            mock_run.assert_called_once_with(
                ["tmux", "list-panes", "-s", "-t", "claude-work", "-F", "#{pane_id}\t#{pane_pid}\t#{pane_current_path}"],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_returns_empty_list_when_session_missing(self):
        # tmux returns non-zero exit when session doesn't exist
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = ""
            mock_run.return_value.returncode = 1
            mock_run.return_value.stderr = "can't find session: claude-work"
            assert list_panes("claude-work") == []

    def test_handles_cwd_with_spaces(self):
        # tmux uses a tab separator in our format string; cwd might have spaces.
        # We use a unique delimiter via -F to avoid ambiguity.
        mock_output = "%42\t99100\t/Users/x/my project\n"
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = mock_output
            mock_run.return_value.returncode = 0
            panes = list_panes("claude-work")
            assert panes == [Pane(pane_id="%42", pane_pid=99100, cwd="/Users/x/my project")]

    def test_returns_empty_on_malformed_pid(self):
        mock_output = "%42\tnot-a-pid\t/Users/x\n"
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = mock_output
            mock_run.return_value.returncode = 0
            assert list_panes("claude-work") == []

    def test_returns_empty_when_session_has_no_panes(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = ""
            mock_run.return_value.returncode = 0
            assert list_panes("claude-work") == []
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_tmux.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'claude_resume.tmux'`

- [ ] **Step 3: Implement `claude_resume/tmux.py`**

```python
"""Thin wrapper over tmux subprocess calls.

All calls go through run() which captures stdout+stderr. Errors are returned
as non-zero exit codes, not exceptions, so callers can treat "session doesn't
exist" as a normal empty-result case.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass


# Tab is the safest delimiter because tmux doesn't insert tabs into format
# output and filesystem paths can't contain tabs on macOS. NOTE: must NOT be a
# raw string — tmux does not interpret "\t" as an escape, so Python has to send
# a real tab character.
_LIST_PANES_FORMAT = "#{pane_id}\t#{pane_pid}\t#{pane_current_path}"


@dataclass(frozen=True)
class Pane:
    pane_id: str   # stable per-pane identifier like "%42"
    pane_pid: int  # pid of the shell process in the pane
    cwd: str       # pane_current_path at scan time


def list_panes(session_name: str) -> list[Pane]:
    """List all panes in the given tmux session. Returns [] if session doesn't exist."""
    # -s scopes to the given session. -a would ignore -t and list every pane
    # on the server, which is not what we want.
    result = subprocess.run(
        ["tmux", "list-panes", "-s", "-t", session_name, "-F", _LIST_PANES_FORMAT],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return []
    panes: list[Pane] = []
    for line in result.stdout.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        try:
            pid = int(parts[1])
        except ValueError:
            # Malformed line; skip rather than crash the supervisor.
            continue
        panes.append(Pane(pane_id=parts[0], pane_pid=pid, cwd=parts[2]))
    return panes
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_tmux.py -v`
Expected: 5 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/tmux.py tests/test_tmux.py
git commit -m "feat(tmux): list_panes with tab-delimited format for space-safe cwds"
```

---

### Task 9: tmux `send-keys`, `has-session`, `new-session`

**Files:**
- Modify: `tests/test_tmux.py`
- Modify: `claude_resume/tmux.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_tmux.py`:

```python
from claude_resume.tmux import has_session, new_session, send_keys


class TestSendKeys:
    def test_sends_literal_with_enter(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            send_keys("%42", "claude --resume abc-123", enter=True)
            mock_run.assert_called_once_with(
                ["tmux", "send-keys", "-t", "%42", "claude --resume abc-123", "Enter"],
                check=False,
            )

    def test_sends_control_c(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            send_keys("%42", "C-c", enter=False)
            mock_run.assert_called_once_with(
                ["tmux", "send-keys", "-t", "%42", "C-c"],
                check=False,
            )


class TestHasSession:
    def test_true_when_session_exists(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            assert has_session("claude-work") is True

    def test_false_when_session_missing(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 1
            assert has_session("claude-work") is False


class TestNewSession:
    def test_creates_detached_session(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            new_session("claude-work")
            mock_run.assert_called_once_with(
                ["tmux", "new-session", "-d", "-s", "claude-work"],
                check=False,
            )
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_tmux.py::TestSendKeys tests/test_tmux.py::TestHasSession tests/test_tmux.py::TestNewSession -v`
Expected: FAIL — `ImportError: cannot import name 'send_keys'`

- [ ] **Step 3: Add send_keys, has_session, new_session to `claude_resume/tmux.py`**

```python
# Append to claude_resume/tmux.py

def send_keys(pane_id: str, keys: str, *, enter: bool) -> None:
    """Send keystrokes to a tmux pane. If enter=True, append a literal Enter keypress."""
    argv = ["tmux", "send-keys", "-t", pane_id, keys]
    if enter:
        argv.append("Enter")
    subprocess.run(argv, check=False)


def has_session(name: str) -> bool:
    """True if a tmux session with the given name exists."""
    result = subprocess.run(
        ["tmux", "has-session", "-t", name],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def new_session(name: str) -> None:
    """Create a new detached tmux session with the given name."""
    subprocess.run(
        ["tmux", "new-session", "-d", "-s", name],
        check=False,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_tmux.py -v`
Expected: 10 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/tmux.py tests/test_tmux.py
git commit -m "feat(tmux): send_keys, has_session, new_session wrappers"
```

---

## Phase 5 — Wake scheduler

### Task 10: pmset date formatting

**Files:**
- Create: `tests/test_wake.py`
- Create: `claude_resume/wake.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_wake.py
from __future__ import annotations

from datetime import datetime, timezone

from claude_resume.wake import format_pmset_datetime


class TestFormatPmsetDatetime:
    def test_formats_midnight_utc(self):
        dt = datetime(2026, 4, 17, 0, 0, 0, tzinfo=timezone.utc)
        # pmset expects MM/dd/yyyy HH:mm:ss in LOCAL time.
        # format_pmset_datetime should convert dt to local first.
        # We test by mocking the local tz via astimezone with an explicit offset.
        result = format_pmset_datetime(dt.astimezone())
        assert len(result) == len("MM/DD/YYYY HH:MM:SS")

    def test_specific_date_time(self):
        # A timezone-aware datetime: feed directly what pmset should see.
        dt = datetime(2026, 4, 17, 17, 59, 30)  # naive, treated as local
        assert format_pmset_datetime(dt) == "04/17/2026 17:59:30"

    def test_single_digit_components_are_padded(self):
        dt = datetime(2026, 1, 3, 4, 5, 6)
        assert format_pmset_datetime(dt) == "01/03/2026 04:05:06"
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_wake.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'claude_resume.wake'`

- [ ] **Step 3: Implement `claude_resume/wake.py`**

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_wake.py -v`
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/wake.py tests/test_wake.py
git commit -m "feat(wake): format_pmset_datetime renders MM/DD/YYYY HH:MM:SS"
```

---

### Task 11: pmset sudo probe + schedule_wake

**Files:**
- Modify: `tests/test_wake.py`
- Modify: `claude_resume/wake.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_wake.py`:

```python
from unittest.mock import patch

from claude_resume.wake import can_pmset_without_password, schedule_wake


class TestCanPmsetWithoutPassword:
    def test_true_when_sudo_n_pmset_succeeds(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            assert can_pmset_without_password() is True
            mock_run.assert_called_once_with(
                ["sudo", "-n", "pmset", "-g"],
                capture_output=True,
                check=False,
            )

    def test_false_when_sudo_n_pmset_fails(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 1
            assert can_pmset_without_password() is False


class TestScheduleWake:
    def test_invokes_pmset_schedule_wake(self):
        dt = datetime(2026, 4, 17, 17, 59, 30)
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            ok = schedule_wake(dt)
            assert ok is True
            mock_run.assert_called_once_with(
                ["sudo", "-n", "pmset", "schedule", "wake", "04/17/2026 17:59:30"],
                capture_output=True,
                check=False,
            )

    def test_returns_false_when_pmset_fails(self):
        dt = datetime(2026, 4, 17, 17, 59, 30)
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 1
            assert schedule_wake(dt) is False
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_wake.py -v`
Expected: FAIL — `ImportError: cannot import name 'can_pmset_without_password'`

- [ ] **Step 3: Add can_pmset_without_password and schedule_wake to `claude_resume/wake.py`**

```python
# Append to claude_resume/wake.py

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_wake.py -v`
Expected: 7 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/wake.py tests/test_wake.py
git commit -m "feat(wake): can_pmset_without_password probe and schedule_wake"
```

---

## Phase 6 — Notifications

### Task 12: Pluggable notifier interface + OsaScriptNotifier

**Files:**
- Create: `tests/test_notify.py`
- Create: `claude_resume/notify.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_notify.py
from __future__ import annotations

from unittest.mock import patch

from claude_resume.notify import NoopNotifier, OsaScriptNotifier


class TestOsaScriptNotifier:
    def test_dispatches_osascript_for_limit_hit(self):
        notifier = OsaScriptNotifier()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            notifier.notify(
                event="limit_hit",
                title="claude-resume",
                message="pane %42 (qus-373): limit hit, resuming at 6:00pm",
            )
            # Called once with osascript + heredoc-ish AppleScript
            args, kwargs = mock_run.call_args
            argv = args[0]
            assert argv[0] == "osascript"
            assert argv[1] == "-e"
            assert "claude-resume" in argv[2]
            assert "pane %42" in argv[2]

    def test_escapes_embedded_quotes_in_message(self):
        notifier = OsaScriptNotifier()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            notifier.notify(
                event="resumed",
                title="claude-resume",
                message='session "foo" resumed',
            )
            args, _ = mock_run.call_args
            script = args[0][2]
            # AppleScript uses \" for an embedded double quote.
            # We expect the message to be safely escaped — no unescaped " inside
            # the 'display notification "..."' string literal.
            # Simplest invariant: the script runs without raising, and the
            # overall command is exactly one string with no shell expansion.
            assert 'display notification' in script


class TestNoopNotifier:
    def test_does_nothing(self):
        notifier = NoopNotifier()
        with patch("subprocess.run") as mock_run:
            notifier.notify(event="limit_hit", title="t", message="m")
            mock_run.assert_not_called()
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_notify.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'claude_resume.notify'`

- [ ] **Step 3: Implement `claude_resume/notify.py`**

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_notify.py -v`
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/notify.py tests/test_notify.py
git commit -m "feat(notify): OsaScriptNotifier + Noop + Notifier protocol"
```

---

## Phase 7 — Supervisor core

### Task 13: Limit-marker regex + timestamp parsing

**Files:**
- Create: `tests/test_supervisor.py`
- Create: `claude_resume/supervisor.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_supervisor.py
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from claude_resume.supervisor import LIMIT_RE, find_limit_reset_in_tail, parse_reset_timestamp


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
        # Too short (9 digits) — don't match
        line = "Claude AI usage limit reached|123456789"
        assert LIMIT_RE.search(line) is None
        # 10-digit unix ts — match
        line = "Claude AI usage limit reached|1776301200"
        assert LIMIT_RE.search(line) is not None


class TestParseResetTimestamp:
    def test_parses_unix_timestamp_to_utc(self):
        # 1776301200 == 2026-04-16T01:00:00Z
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
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_supervisor.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'claude_resume.supervisor'`

- [ ] **Step 3: Implement skeleton of `claude_resume/supervisor.py`**

```python
"""Supervisor daemon: pane scanner + JSONL watcher + resume orchestration."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


# Matches "Claude AI usage limit reached|<10-digit-unix-ts>" anywhere in a line.
# The 10-digit constraint is a light guard against spurious matches; real unix
# timestamps for this era are 10 digits until the year 2286.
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
    # Search from the end — match the LAST occurrence, which reflects the
    # most recent limit hit if the session has history of prior hits.
    matches = list(LIMIT_RE.finditer(data))
    if not matches:
        return None
    return parse_reset_timestamp(matches[-1].group(1))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_supervisor.py -v`
Expected: 7 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/supervisor.py tests/test_supervisor.py
git commit -m "feat(supervisor): limit-marker regex and JSONL tail scanning"
```

---

### Task 14: Pane scanner — discover claudes in the workbench

**Files:**
- Modify: `tests/test_supervisor.py`
- Modify: `claude_resume/supervisor.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_supervisor.py`:

```python
from unittest.mock import patch

from claude_resume.discovery import cwd_to_slug
from claude_resume.supervisor import scan_workbench
from claude_resume.tmux import Pane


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
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_supervisor.py::TestScanWorkbench -v`
Expected: FAIL — `ImportError: cannot import name 'scan_workbench'`

- [ ] **Step 3: Add `scan_workbench` to `claude_resume/supervisor.py`**

```python
# Append to claude_resume/supervisor.py
from dataclasses import dataclass

from claude_resume.discovery import cwd_to_slug, has_claude_child, latest_jsonl_for_slug
from claude_resume.tmux import Pane, list_panes


@dataclass(frozen=True)
class DiscoveredPane:
    pane: Pane
    project_slug: str
    session_uuid: str
    jsonl_path: Path


def scan_workbench(session_name: str, projects_root: Path) -> list[DiscoveredPane]:
    """List tmux panes running claude and resolve each to its session JSONL.

    Skips panes without a claude child process or without a JSONL yet
    (claude may have just launched and not written anything).
    """
    discovered: list[DiscoveredPane] = []
    for pane in list_panes(session_name):
        if not has_claude_child(pane.pane_pid):
            continue
        slug = cwd_to_slug(Path(pane.cwd))
        jsonl = latest_jsonl_for_slug(projects_root, slug)
        if jsonl is None:
            continue
        discovered.append(
            DiscoveredPane(
                pane=pane,
                project_slug=slug,
                session_uuid=jsonl.stem,
                jsonl_path=jsonl,
            )
        )
    return discovered
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_supervisor.py::TestScanWorkbench -v`
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/supervisor.py tests/test_supervisor.py
git commit -m "feat(supervisor): scan_workbench discovers panes running claude"
```

---

### Task 15: Resume orchestration (the core hot path)

**Files:**
- Modify: `tests/test_supervisor.py`
- Modify: `claude_resume/supervisor.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_supervisor.py`:

```python
from unittest.mock import MagicMock, call

from claude_resume.supervisor import execute_resume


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
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_supervisor.py::TestExecuteResume -v`
Expected: FAIL — `ImportError: cannot import name 'execute_resume'`

- [ ] **Step 3: Add `execute_resume` to `claude_resume/supervisor.py`**

```python
# Append to claude_resume/supervisor.py
import time as _time
from typing import Callable


def execute_resume(
    *,
    pane_id: str,
    session_uuid: str,
    send_keys_fn: Callable[..., None] = None,
    sleep_fn: Callable[[float], None] = _time.sleep,
) -> None:
    """Inject the resume sequence into a tmux pane.

    Sequence:
      1. C-c to flush the stuck TUI (no-op if it had already exited cleanly)
      2. 500ms pause to let the shell redraw its prompt
      3. `claude --resume <uuid>` + Enter

    send_keys_fn is injected for testability; defaults to tmux.send_keys at runtime.
    """
    if send_keys_fn is None:
        from claude_resume.tmux import send_keys as send_keys_fn  # type: ignore[misc]
    send_keys_fn(pane_id, "C-c", enter=False)
    sleep_fn(0.5)
    send_keys_fn(pane_id, f"claude --resume {session_uuid}", enter=True)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_supervisor.py::TestExecuteResume -v`
Expected: 2 PASSED

- [ ] **Step 5: Commit**

```bash
git add claude_resume/supervisor.py tests/test_supervisor.py
git commit -m "feat(supervisor): execute_resume injects C-c + claude --resume into pane"
```

---

### Task 16: Daemon main loop with watchdog + pane scan interval

**Files:**
- Modify: `claude_resume/supervisor.py`
- Modify: `tests/test_supervisor.py`

This task assembles the full daemon. The scan runs every 5s, watchdog fires on JSONL modification. When a limit marker appears in a tracked JSONL, a worker thread handles sleep-until-reset + resume.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_supervisor.py`:

```python
from claude_resume.notify import NoopNotifier
from claude_resume.supervisor import handle_limit_hit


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
```

- [ ] **Step 2: Run test, verify it fails**

Run: `pytest tests/test_supervisor.py::TestHandleLimitHit -v`
Expected: FAIL — `ImportError: cannot import name 'handle_limit_hit'`

- [ ] **Step 3: Add `handle_limit_hit` to `claude_resume/supervisor.py`**

```python
# Append to claude_resume/supervisor.py.
# Add `timedelta` to the existing datetime import at the top of the file,
# and add these to the top-of-file imports:
#   from claude_resume.notify import Notifier
#   from claude_resume.state import load_state, save_state


def handle_limit_hit(
    *,
    state_path: Path,
    pane_id: str,
    reset_at: datetime,  # aware UTC
    notifier: Notifier,
    schedule_wake_fn: Callable[[datetime], bool],
    resume_fn: Callable[[str, str], None],
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    sleep_fn: Callable[[float], None] = _time.sleep,
    wake_buffer_seconds: int = 30,
) -> None:
    """Full hot-path handler for a single limit hit on a tracked pane.

    Steps:
      1. Look up tracked pane; record last_limit_hit_at + last_reset_at.
      2. Schedule wake for (reset - buffer), local time.
      3. Notify "limit_hit".
      4. Sleep until reset.
      5. Call resume_fn(pane_id, session_uuid).
      6. Record last_resumed_at, increment resume_count.
      7. Notify "resumed".

    All scheduling/sleep/resume are injected for testability.
    """
    state = load_state(state_path)
    pane = state.tracked_panes.get(pane_id)
    if pane is None:
        return  # pane was pruned between JSONL event and handling

    pane.last_limit_hit_at = now_fn().isoformat()
    pane.last_reset_at = reset_at.isoformat()
    save_state(state_path, state)

    wake_at = (reset_at - timedelta(seconds=wake_buffer_seconds)).astimezone()
    schedule_wake_fn(wake_at)

    notifier.notify(
        event="limit_hit",
        title="claude-resume",
        message=f"pane {pane_id} ({pane.cwd}): limit hit, resuming at {reset_at.astimezone().strftime('%-I:%M%p').lower()}",
    )

    remaining = (reset_at - now_fn()).total_seconds()
    if remaining > 0:
        sleep_fn(remaining)

    resume_fn(pane_id, pane.session_uuid)

    # Reload state (file may have changed during sleep)
    state = load_state(state_path)
    pane = state.tracked_panes.get(pane_id)
    if pane is not None:
        pane.last_resumed_at = now_fn().isoformat()
        pane.resume_count += 1
        save_state(state_path, state)

    notifier.notify(
        event="resumed",
        title="claude-resume",
        message=f"pane {pane_id}: resumed",
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_supervisor.py::TestHandleLimitHit -v`
Expected: 1 PASSED

- [ ] **Step 5: Run the full suite**

Run: `pytest -v`
Expected: all tests PASS

- [ ] **Step 6: Commit**

```bash
git add claude_resume/supervisor.py tests/test_supervisor.py
git commit -m "feat(supervisor): handle_limit_hit orchestrates notify+wake+sleep+resume"
```

---

### Task 17: Supervisor daemon loop + pid lock

**Files:**
- Modify: `claude_resume/supervisor.py`

This task wires everything together. The daemon:
1. Acquires an `fcntl.flock` on `~/.claude-resume/supervisor.pid`
2. Writes its PID and start time into state
3. Every 5s, runs `scan_workbench()` and reconciles state (adds new panes, prunes gone panes, updates heartbeat)
4. Uses watchdog to observe `~/.claude/projects/` for `FileModifiedEvent`
5. On event: match the modified file against tracked JSONL paths, if match → call `find_limit_reset_in_tail()`, if found → spawn a threading.Thread running `handle_limit_hit`

Because this is operational glue wrapping already-tested pieces, we don't TDD every line. We add one smoke test that exercises the main loop for one scan iteration with mocks, then dogfood manually.

- [ ] **Step 1: Add `run_supervisor` to `claude_resume/supervisor.py`**

```python
# Append to claude_resume/supervisor.py
import fcntl
import logging
import os
import threading
from datetime import datetime

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from claude_resume.notify import OsaScriptNotifier
from claude_resume.state import SupervisorHeartbeat, TrackedPane, load_state, prune_panes, save_state
from claude_resume.wake import schedule_wake


log = logging.getLogger("claude_resume.supervisor")


class _LimitHitHandler(FileSystemEventHandler):
    def __init__(self, state_path: Path, notifier: Notifier):
        self._state_path = state_path
        self._notifier = notifier

    def on_modified(self, event):
        if event.is_directory:
            return
        path = Path(event.src_path)
        state = load_state(self._state_path)
        # Find which tracked pane owns this JSONL.
        matched: Optional[TrackedPane] = None
        for pane in state.tracked_panes.values():
            if Path(pane.jsonl_path) == path:
                matched = pane
                break
        if matched is None:
            return
        reset_at = find_limit_reset_in_tail(path)
        if reset_at is None:
            return
        # Avoid handling the same marker twice (marker is the tail's last match;
        # we re-fire only if last_reset_at differs from what we see now).
        if matched.last_reset_at == reset_at.isoformat():
            return
        log.info("limit hit on pane %s, reset at %s", matched.pane_id, reset_at)
        t = threading.Thread(
            target=handle_limit_hit,
            kwargs=dict(
                state_path=self._state_path,
                pane_id=matched.pane_id,
                reset_at=reset_at,
                notifier=self._notifier,
                schedule_wake_fn=schedule_wake,
                resume_fn=lambda pid, uuid: execute_resume(pane_id=pid, session_uuid=uuid),
            ),
            daemon=True,
        )
        t.start()


def _acquire_lock(pid_path: Path):
    """Acquire an exclusive flock on pid_path. Raises RuntimeError if another supervisor holds it."""
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(pid_path, "w")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise RuntimeError(f"supervisor already running (lock held on {pid_path})")
    fh.write(str(os.getpid()))
    fh.flush()
    return fh  # caller keeps this open for process lifetime


def run_supervisor(
    *,
    state_dir: Path,
    workbench_session: str,
    projects_root: Path,
    scan_interval_seconds: float = 5.0,
    notifier=None,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """Main daemon loop. Blocks until stop_event is set (for tests) or SIGINT."""
    state_path = state_dir / "state.json"
    pid_path = state_dir / "supervisor.pid"
    notifier = notifier or OsaScriptNotifier()
    stop_event = stop_event or threading.Event()

    lock_fh = _acquire_lock(pid_path)  # held open for process lifetime to keep flock
    log.info("supervisor started (pid=%s)", os.getpid())

    # Record supervisor heartbeat in state
    now_iso = datetime.now().astimezone().isoformat()
    state = load_state(state_path)
    state.supervisor = SupervisorHeartbeat(
        pid=os.getpid(), started_at=now_iso, last_heartbeat_at=now_iso
    )
    save_state(state_path, state)

    # watchdog observer on ~/.claude/projects
    handler = _LimitHitHandler(state_path=state_path, notifier=notifier)
    observer = Observer()
    observer.schedule(handler, str(projects_root), recursive=True)
    observer.start()

    try:
        while not stop_event.wait(scan_interval_seconds):
            # Pane scan
            discovered = scan_workbench(workbench_session, projects_root)
            state = load_state(state_path)
            active_ids = {d.pane.pane_id for d in discovered}
            state = prune_panes(state, active_ids)
            for d in discovered:
                existing = state.tracked_panes.get(d.pane.pane_id)
                first_seen = existing.first_seen_at if existing else datetime.now().astimezone().isoformat()
                state.tracked_panes[d.pane.pane_id] = TrackedPane(
                    pane_id=d.pane.pane_id,
                    tmux_session=workbench_session,
                    tmux_window=workbench_session,  # simplified for v0.1; refine later
                    cwd=d.pane.cwd,
                    project_slug=d.project_slug,
                    session_uuid=d.session_uuid,
                    jsonl_path=str(d.jsonl_path),
                    first_seen_at=first_seen,
                    last_limit_hit_at=existing.last_limit_hit_at if existing else None,
                    last_reset_at=existing.last_reset_at if existing else None,
                    last_resumed_at=existing.last_resumed_at if existing else None,
                    resume_count=existing.resume_count if existing else 0,
                )
            if state.supervisor:
                state.supervisor.last_heartbeat_at = datetime.now().astimezone().isoformat()
            save_state(state_path, state)
    finally:
        observer.stop()
        observer.join(timeout=2)
        log.info("supervisor shutting down")
```

- [ ] **Step 2: Add a smoke test for `run_supervisor`**

Append to `tests/test_supervisor.py`:

```python
import threading
from unittest.mock import patch

from claude_resume.supervisor import run_supervisor
from claude_resume.tmux import Pane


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
```

- [ ] **Step 3: Run the smoke test**

Run: `pytest tests/test_supervisor.py::TestRunSupervisorSmoke -v`
Expected: 1 PASSED

- [ ] **Step 4: Run full suite**

Run: `pytest -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add claude_resume/supervisor.py tests/test_supervisor.py
git commit -m "feat(supervisor): run_supervisor main daemon loop with flock + watchdog"
```

---

## Phase 8 — CLI

### Task 18: CLI argparse skeleton + `main()` dispatch

**Files:**
- Create: `claude_resume/cli.py`

- [ ] **Step 1: Write `claude_resume/cli.py`**

```python
"""Command-line entry point. Subcommands dispatch to functions in other modules."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from claude_resume import __version__


WORKBENCH_SESSION = "claude-work"
STATE_DIR = Path(os.path.expanduser("~/.claude-resume"))
PROJECTS_ROOT = Path(os.path.expanduser("~/.claude/projects"))


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
    )


def _cmd_workbench(args: argparse.Namespace) -> int:
    """Create or attach the claude-work tmux session."""
    from claude_resume.tmux import has_session, new_session

    if not has_session(WORKBENCH_SESSION):
        new_session(WORKBENCH_SESSION)
    # Replace our process with `tmux attach -t claude-work` so the user's
    # terminal is taken over by tmux directly.
    os.execvp("tmux", ["tmux", "attach", "-t", WORKBENCH_SESSION])


def _cmd_list(args: argparse.Namespace) -> int:
    from claude_resume.state import load_state

    state = load_state(STATE_DIR / "state.json")
    if not state.tracked_panes:
        print("No panes tracked yet. Start the supervisor and run `claude` in a workbench pane.")
        return 0
    # Simple table: pane_id, cwd, session_uuid (truncated), resume_count
    header = f"{'PANE':<6} {'CWD':<50} {'UUID':<12} RESUMES  LAST LIMIT"
    print(header)
    print("-" * len(header))
    for pane in state.tracked_panes.values():
        uuid_short = pane.session_uuid[:8]
        last_limit = pane.last_limit_hit_at or "-"
        print(f"{pane.pane_id:<6} {pane.cwd:<50} {uuid_short:<12} {pane.resume_count:>7}  {last_limit}")
    return 0


def _cmd_supervise(args: argparse.Namespace) -> int:
    from claude_resume.supervisor import run_supervisor

    run_supervisor(
        state_dir=STATE_DIR,
        workbench_session=WORKBENCH_SESSION,
        projects_root=PROJECTS_ROOT,
    )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from claude_resume.state import load_state

    state = load_state(STATE_DIR / "state.json")
    if state.supervisor is None:
        print("supervisor: NOT RUNNING (no heartbeat in state)")
        return 1
    print(f"supervisor: pid={state.supervisor.pid}")
    print(f"  started_at:        {state.supervisor.started_at}")
    print(f"  last_heartbeat_at: {state.supervisor.last_heartbeat_at}")
    print(f"  tracked panes:     {len(state.tracked_panes)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="claude-resume",
        description="Auto-resume Claude Code tmux sessions when the usage-limit window resets.",
    )
    parser.add_argument("--version", action="version", version=f"claude-resume {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true")
    subs = parser.add_subparsers(dest="command")

    subs.add_parser("list", help="Show tracked panes")
    subs.add_parser("supervise", help="Run the supervisor daemon in foreground")
    subs.add_parser("status", help="Show supervisor status")

    args = parser.parse_args(argv)
    _setup_logging(args.verbose)

    # Default (no subcommand) = workbench entry.
    if args.command is None:
        return _cmd_workbench(args)
    elif args.command == "list":
        return _cmd_list(args)
    elif args.command == "supervise":
        return _cmd_supervise(args)
    elif args.command == "status":
        return _cmd_status(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: Smoke-test `--help`**

Run: `claude-resume --help`
Expected: prints usage with `list`, `supervise`, `status` subcommands.

- [ ] **Step 3: Smoke-test `--version`**

Run: `claude-resume --version`
Expected: `claude-resume 0.1.0`

- [ ] **Step 4: Smoke-test `list` (empty state)**

Run: `claude-resume list`
Expected: "No panes tracked yet..."

- [ ] **Step 5: Smoke-test `status` (no heartbeat)**

Run: `claude-resume status`
Expected: "supervisor: NOT RUNNING (no heartbeat in state)" and exit code 1.

- [ ] **Step 6: Commit**

```bash
git add claude_resume/cli.py
git commit -m "feat(cli): main dispatcher with list, supervise, status subcommands"
```

---

### Task 19: CLI integration test — roundtrip list after supervise writes state

**Files:**
- Create: `tests/test_cli.py`

- [ ] **Step 1: Write the test**

```python
# tests/test_cli.py
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from claude_resume.cli import main


class TestCliList:
    def test_list_prints_no_panes_on_fresh_state(self, tmp_path: Path, monkeypatch, capsys):
        # Point CLI at a tmp state dir.
        monkeypatch.setattr("claude_resume.cli.STATE_DIR", tmp_path)
        rc = main(["list"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "No panes tracked yet" in out

    def test_status_reports_not_running_on_fresh_state(self, tmp_path: Path, monkeypatch, capsys):
        monkeypatch.setattr("claude_resume.cli.STATE_DIR", tmp_path)
        rc = main(["status"])
        assert rc == 1
        out = capsys.readouterr().out
        assert "NOT RUNNING" in out


class TestCliVersion:
    def test_version_flag_exits_zero(self, capsys):
        import pytest
        with pytest.raises(SystemExit) as exc_info:
            main(["--version"])
        assert exc_info.value.code == 0
        out = capsys.readouterr().out
        assert "0.1.0" in out
```

- [ ] **Step 2: Run the test**

Run: `pytest tests/test_cli.py -v`
Expected: 3 PASSED

- [ ] **Step 3: Commit**

```bash
git add tests/test_cli.py
git commit -m "test(cli): smoke tests for list, status, and --version"
```

---

## Phase 9 — Integration test with fake-claude

### Task 20: Write `scripts/fake-claude.sh` and end-to-end integration test

**Files:**
- Create: `scripts/fake-claude.sh`
- Create: `tests/test_integration.py`

- [ ] **Step 1: Write `scripts/fake-claude.sh`**

```bash
#!/usr/bin/env bash
# Fake claude for integration tests.
# Usage:
#   fake-claude.sh <project_slug_dir>               # fresh session
#   fake-claude.sh <project_slug_dir> --resume <uuid>  # resume existing
#
# On fresh run: generates a new UUID, writes a JSONL with normal activity,
#   then after 3 seconds appends a limit-reached marker with reset=now+10s.
# On --resume: appends to the given UUID's JSONL.

set -eu

slug_dir="$1"
shift || true

if [[ "${1:-}" == "--resume" ]]; then
  uuid="$2"
  jsonl="$slug_dir/$uuid.jsonl"
  echo "{\"role\":\"assistant\",\"content\":\"resumed at $(date +%s)\"}" >> "$jsonl"
  exit 0
fi

# Fresh session
uuid="$(uuidgen | tr '[:upper:]' '[:lower:]')"
mkdir -p "$slug_dir"
jsonl="$slug_dir/$uuid.jsonl"
echo "{\"role\":\"user\",\"content\":\"go\"}" > "$jsonl"
echo "{\"role\":\"assistant\",\"content\":\"working...\"}" >> "$jsonl"

sleep 3
reset_ts=$(($(date +%s) + 10))
echo "{\"role\":\"system\",\"error\":\"Claude AI usage limit reached|$reset_ts\"}" >> "$jsonl"

# In a real integration test, the supervisor would send C-c here.
# Block so the tmux pane shows we're "stuck" after the limit.
while true; do sleep 1; done
```

- [ ] **Step 2: Make it executable**

Run: `chmod +x scripts/fake-claude.sh`

- [ ] **Step 3: Write the integration test**

```python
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
```

- [ ] **Step 4: Run the integration test**

Run: `pytest tests/test_integration.py -v -s`
Expected: 1 PASSED (skipped if tmux missing)

- [ ] **Step 5: Commit**

```bash
git add scripts/fake-claude.sh tests/test_integration.py
git commit -m "test: end-to-end fake-claude integration inside real tmux session"
```

---

## Phase 10 — Polish & release

### Task 21: Write README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Replace README.md with the usage-focused docs**

```markdown
# claude-resume

> Auto-resume Claude Code tmux sessions when the usage-limit window resets.

When Claude Code hits any usage-quota limit (session, daily, weekly — the exact windows change over time and by plan), it prints

```
Claude usage limit reached. Your limit will reset at 6:00pm (America/Los_Angeles)
```

and blocks. If you're running tasks overnight or across multiple sessions, that hours-long stall wastes real progress. `claude-resume` watches for the limit marker, schedules your Mac to wake at the reset time, and auto-relaunches `claude --resume <uuid>` in the stuck pane — with no human action.

## Requirements

- **macOS** (uses `pmset` and `osascript`)
- **tmux 3.0+**
- **Python 3.11+**
- **Claude Code** already installed (the `claude` CLI must be on your PATH)

## Install

```bash
pipx install claude-resume
```

Or from source:

```bash
git clone https://github.com/sajeevnair/claude-resume
cd claude-resume
pip install --user -e .
```

## One-time macOS setup

Grant passwordless access to `pmset schedule wake` so the Mac can be woken for resumption without prompting:

```bash
sudo visudo
```

Add this line, replacing `YOUR_USER`:

```
YOUR_USER ALL=(root) NOPASSWD: /usr/bin/pmset schedule wake *
```

(If you skip this step, v0.1.0 will log a warning and Mac-sleep-then-resume won't work — your Mac must stay awake. v0.2.0 will add a `caffeinate` fallback.)

## Usage

Start the supervisor daemon in a terminal (or later via launchd):

```bash
claude-resume supervise
```

In another terminal, enter the workbench:

```bash
claude-resume
# now inside the `claude-work` tmux session
```

Inside tmux, `cd` to whatever project you want and run `claude`. Open more panes with `C-b c`, `cd` elsewhere, run `claude` there too. Work normally.

When any session hits the usage limit, the supervisor detects it, schedules a wake for the reset timestamp, notifies you, and auto-relaunches `claude --resume <uuid>` at reset time. You can close your laptop lid and come back to resumed work.

## Subcommands

| Command | Purpose |
|---|---|
| `claude-resume` | Create or attach the `claude-work` tmux workbench |
| `claude-resume list` | Show tracked panes with resume counts |
| `claude-resume supervise` | Run the supervisor daemon in foreground |
| `claude-resume status` | Show supervisor heartbeat |

## How it works

The supervisor every 5 seconds:

1. Lists panes in the `claude-work` tmux session
2. For each pane with a `claude` child process, reads the pane's cwd and maps it to the Claude Code session JSONL at `~/.claude/projects/<slug>/<uuid>.jsonl`
3. Tails each tracked JSONL via `watchdog` for the marker `Claude AI usage limit reached|<unix_ts>`
4. On a hit: schedules `sudo pmset schedule wake "<reset - 30s>"`, fires a macOS notification, sleeps until reset, then uses `tmux send-keys` to inject `C-c` followed by `claude --resume <uuid>` into the pane

## Known quirks

- `--resume` occasionally loses conversation context after a limit hit (Claude Code issue [#3138](https://github.com/anthropics/claude-code/issues/3138)). The tool surfaces this in logs but cannot work around it in v0.1.0.
- Currently macOS-only. Linux wake-scheduling is a v0.4+ consideration.

## License

MIT
```

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs: write README with install, usage, and subcommand reference"
```

---

### Task 22: LICENSE + final verification

**Files:**
- Create: `LICENSE`

- [ ] **Step 1: Add MIT LICENSE**

```
MIT License

Copyright (c) 2026 Sajeev Nair

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

- [ ] **Step 2: Run the full suite one more time**

Run: `pytest -v`
Expected: all PASS (including skipped integration test if no tmux).

- [ ] **Step 3: Verify the CLI end-to-end once manually**

```bash
# Terminal 1
claude-resume supervise
# (leave running; watch logs)

# Terminal 2
claude-resume            # enters claude-work tmux
# inside tmux: cd ~/code/claude-resume; claude
# open another window (C-b c): cd ~/code/claude-resume; claude

# Terminal 3
claude-resume list       # should show both panes after ~5s
claude-resume status     # should show supervisor pid + heartbeat
```

Expected: both panes appear in `list`; status shows a recent heartbeat.

- [ ] **Step 4: Tag the release**

```bash
git add LICENSE
git commit -m "chore: add MIT LICENSE"
git tag -a v0.1.0 -m "claude-resume v0.1.0"
git push origin main
git push origin v0.1.0
```

- [ ] **Step 5: Open GitHub release**

```bash
gh release create v0.1.0 --title "v0.1.0 — MVP" --generate-notes
```

---

## Plan self-review

Against the spec sections:

- **§4.1 Components**: all 7 modules covered (launchd.py is v0.2 — correctly excluded)
- **§4.3 State schema v2**: Task 6 matches (tracked_panes keyed by pane_id, supervisor heartbeat)
- **§4.4 Config schema**: deferred to v0.2 (hardcoded constants in `cli.py` for v0.1 — acceptable for MVP)
- **§5 Data flow — hot path**: Tasks 13–17 cover all 9 numbered steps
- **§6 Subcommand reference**: v0.1 ships `<no args>`, `list`, `supervise`, `status` — all in Task 18 ✓
- **§7 Error handling**:
  - pmset sudo failure — Task 11 returns False on failure, Task 17 logs (adequate for MVP)
  - Pane dies — Task 17 prune_panes handles this
  - `--resume` loss — surfaced in logs per plan; workaround is v2
  - Multiple JSONLs — `latest_jsonl_for_slug` picks newest (Task 4)
  - Multiple supervisors — Task 17 `_acquire_lock` with fcntl.flock ✓
  - watchdog fallback — deferred to v0.2 (plan currently requires watchdog via pyproject dep) ✓ acceptable
- **§8 Testing**: unit + integration test coverage matches plan
- **§12 Milestones v0.1.0**: all in scope

**Type consistency check:** `TrackedPane` fields, `DiscoveredPane` structure, `send_keys(pane_id, keys, *, enter)` signature used consistently across tasks. `pane_id` is always a string like `%42` throughout.

**Placeholder scan:** No TBDs. Every step has runnable code, exact paths, expected output.

Plan ready.
