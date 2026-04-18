import time
from pathlib import Path
from unittest.mock import patch

from claude_resume.discovery import cwd_to_slug, has_claude_child, latest_jsonl_for_slug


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
