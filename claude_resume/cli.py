"""Command-line entry point. Subcommands dispatch to functions in other modules."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from claude_resume import __version__


WORKBENCH_SESSION = "claude-work"
STATE_DIR = Path(os.path.expanduser("~/.claude-resume"))
PROJECTS_ROOT = Path(os.path.expanduser("~/.claude/projects"))


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
    )


def _cmd_workbench(args: argparse.Namespace) -> int:
    """Create or attach the claude-work tmux session."""
    from claude_resume.tmux import has_session, new_session

    if not has_session(WORKBENCH_SESSION):
        new_session(WORKBENCH_SESSION)
    # Replace our process with `tmux attach -t claude-work` so the user's
    # terminal is taken over by tmux directly.
    os.execvp("tmux", ["tmux", "attach", "-t", WORKBENCH_SESSION])


def _cmd_list(args: argparse.Namespace) -> int:
    from claude_resume.state import load_state

    state = load_state(STATE_DIR / "state.json")
    if not state.tracked_panes:
        print("No panes tracked yet. Start the supervisor and run `claude` in a workbench pane.")
        return 0
    # Simple table: pane_id, cwd, session_uuid (truncated), resume_count
    header = f"{'PANE':<6} {'CWD':<50} {'UUID':<12} RESUMES  LAST LIMIT"
    print(header)
    print("-" * len(header))
    for pane in state.tracked_panes.values():
        uuid_short = pane.session_uuid[:8]
        last_limit = pane.last_limit_hit_at or "-"
        print(f"{pane.pane_id:<6} {pane.cwd:<50} {uuid_short:<12} {pane.resume_count:>7}  {last_limit}")
    return 0


def _cmd_supervise(args: argparse.Namespace) -> int:
    from claude_resume.supervisor import run_supervisor

    run_supervisor(
        state_dir=STATE_DIR,
        workbench_session=WORKBENCH_SESSION,
        projects_root=PROJECTS_ROOT,
    )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from claude_resume.state import load_state

    state = load_state(STATE_DIR / "state.json")
    if state.supervisor is None:
        print("supervisor: NOT RUNNING (no heartbeat in state)")
        return 1
    print(f"supervisor: pid={state.supervisor.pid}")
    print(f"  started_at:        {state.supervisor.started_at}")
    print(f"  last_heartbeat_at: {state.supervisor.last_heartbeat_at}")
    print(f"  tracked panes:     {len(state.tracked_panes)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="claude-resume",
        description="Auto-resume Claude Code tmux sessions when the usage-limit window resets.",
    )
    parser.add_argument("--version", action="version", version=f"claude-resume {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true")
    subs = parser.add_subparsers(dest="command")

    subs.add_parser("list", help="Show tracked panes")
    subs.add_parser("supervise", help="Run the supervisor daemon in foreground")
    subs.add_parser("status", help="Show supervisor status")

    args = parser.parse_args(argv)
    _setup_logging(args.verbose)

    # Default (no subcommand) = workbench entry.
    if args.command is None:
        return _cmd_workbench(args)
    elif args.command == "list":
        return _cmd_list(args)
    elif args.command == "supervise":
        return _cmd_supervise(args)
    elif args.command == "status":
        return _cmd_status(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
