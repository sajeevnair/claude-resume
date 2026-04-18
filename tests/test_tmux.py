from __future__ import annotations

from unittest.mock import patch

from claude_resume.tmux import Pane, list_panes


class TestListPanes:
    def test_parses_tmux_output(self):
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

    def test_returns_empty_list_when_session_missing(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = ""
            mock_run.return_value.returncode = 1
            mock_run.return_value.stderr = "can't find session: claude-work"
            assert list_panes("claude-work") == []

    def test_handles_cwd_with_spaces(self):
        mock_output = "%42\t99100\t/Users/x/my project\n"
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = mock_output
            mock_run.return_value.returncode = 0
            panes = list_panes("claude-work")
            assert panes == [Pane(pane_id="%42", pane_pid=99100, cwd="/Users/x/my project")]
