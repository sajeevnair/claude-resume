from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

from claude_resume.wake import can_pmset_without_password, format_pmset_datetime, schedule_wake


class TestFormatPmsetDatetime:
    def test_formats_midnight_utc(self):
        dt = datetime(2026, 4, 17, 0, 0, 0, tzinfo=timezone.utc)
        result = format_pmset_datetime(dt.astimezone())
        assert len(result) == len("MM/DD/YYYY HH:MM:SS")

    def test_specific_date_time(self):
        dt = datetime(2026, 4, 17, 17, 59, 30)
        assert format_pmset_datetime(dt) == "04/17/2026 17:59:30"

    def test_single_digit_components_are_padded(self):
        dt = datetime(2026, 1, 3, 4, 5, 6)
        assert format_pmset_datetime(dt) == "01/03/2026 04:05:06"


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
