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
