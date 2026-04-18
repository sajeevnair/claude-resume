from __future__ import annotations

from unittest.mock import patch

from claude_resume.tmux import Pane, has_session, list_panes, new_session, send_keys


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
            mock_run.assert_called_once_with(
                ["tmux", "list-panes", "-s", "-t", "claude-work", "-F", "#{pane_id}\t#{pane_pid}\t#{pane_current_path}"],
                capture_output=True,
                text=True,
                check=False,
            )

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
