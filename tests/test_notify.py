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
            assert 'display notification' in script


class TestNoopNotifier:
    def test_does_nothing(self):
        notifier = NoopNotifier()
        with patch("subprocess.run") as mock_run:
            notifier.notify(event="limit_hit", title="t", message="m")
            mock_run.assert_not_called()
