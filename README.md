# claude-resume

> Auto-resume Claude Code tmux sessions when the usage-limit window resets.

When Claude Code hits any usage-quota limit (session, daily, weekly — the exact windows change over time and by plan), it prints

```
Claude usage limit reached. Your limit will reset at 6:00pm (America/Los_Angeles)
```

and blocks. If you're running tasks overnight or across multiple sessions, that hours-long stall wastes real progress. `claude-resume` watches for the limit marker, schedules your Mac to wake at the reset time, and auto-relaunches `claude --resume <uuid>` in the stuck pane — with no human action.

## Requirements

- **macOS** (uses `pmset` and `osascript`)
- **tmux 3.0+**
- **Python 3.11+**
- **Claude Code** already installed (the `claude` CLI must be on your PATH)

## Install

```bash
pipx install claude-resume
```

Or from source:

```bash
git clone https://github.com/sajeevnair/claude-resume
cd claude-resume
pip install --user -e .
```

## One-time macOS setup

Grant passwordless access to `pmset schedule wake` so the Mac can be woken for resumption without prompting:

```bash
sudo visudo
```

Add this line, replacing `YOUR_USER`:

```
YOUR_USER ALL=(root) NOPASSWD: /usr/bin/pmset schedule wake *
```

(If you skip this step, v0.1.0 will log a warning and Mac-sleep-then-resume won't work — your Mac must stay awake. v0.2.0 will add a `caffeinate` fallback.)

## Usage

Start the supervisor daemon in a terminal (or later via launchd):

```bash
claude-resume supervise
```

In another terminal, enter the workbench:

```bash
claude-resume
# now inside the `claude-work` tmux session
```

Inside tmux, `cd` to whatever project you want and run `claude`. Open more panes with `C-b c`, `cd` elsewhere, run `claude` there too. Work normally.

When any session hits the usage limit, the supervisor detects it, schedules a wake for the reset timestamp, notifies you, and auto-relaunches `claude --resume <uuid>` at reset time. You can close your laptop lid and come back to resumed work.

## Subcommands

| Command | Purpose |
|---|---|
| `claude-resume` | Create or attach the `claude-work` tmux workbench |
| `claude-resume list` | Show tracked panes with resume counts |
| `claude-resume supervise` | Run the supervisor daemon in foreground |
| `claude-resume status` | Show supervisor heartbeat |

## How it works

The supervisor every 5 seconds:

1. Lists panes in the `claude-work` tmux session
2. For each pane with a `claude` child process, reads the pane's cwd and maps it to the Claude Code session JSONL at `~/.claude/projects/<slug>/<uuid>.jsonl`
3. Tails each tracked JSONL via `watchdog` for the marker `Claude AI usage limit reached|<unix_ts>`
4. On a hit: schedules `sudo pmset schedule wake "<reset - 30s>"`, fires a macOS notification, sleeps until reset, then uses `tmux send-keys` to inject `C-c` followed by `claude --resume <uuid>` into the pane

## Known quirks

- `--resume` occasionally loses conversation context after a limit hit (Claude Code issue [#3138](https://github.com/anthropics/claude-code/issues/3138)). The tool surfaces this in logs but cannot work around it in v0.1.0.
- Currently macOS-only. Linux wake-scheduling is a v0.4+ consideration.

## License

MIT
