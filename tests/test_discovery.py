import time
from pathlib import Path

from claude_resume.discovery import cwd_to_slug, latest_jsonl_for_slug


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
