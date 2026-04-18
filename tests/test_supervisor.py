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
