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
