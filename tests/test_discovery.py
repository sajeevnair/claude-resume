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
