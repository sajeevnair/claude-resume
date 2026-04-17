# claude-resume — Design Spec

**Date:** 2026-04-17
**Author:** Sajeev Nair
**Status:** Draft (revised)
**Target repo:** `github.com/sajeevnair/claude-resume` (public)

## 1. Problem

When Claude Code hits any usage-quota limit (whatever the window — session, daily, weekly, per-plan), the TUI prints:

```
Claude usage limit reached. Your limit will reset at <HH>(am|pm) (<Timezone>)
```

and blocks further input until the window resets. The underlying session JSONL log records a machine-readable variant:

```
Claude AI usage limit reached|<unix_timestamp>
```

The exact limits (duration, trigger conditions, plan tiering) change over time. This tool is deliberately agnostic to *which* limit was hit — it reacts to the one machine-readable marker and the reset timestamp it carries.

Users running multiple parallel sessions unattended currently must notice the hit, kill each stuck TUI, relaunch `claude --resume <uuid>` per project, and restart the workflow. Hours of wall-clock progress are wasted.

## 2. Goals

- **Auto-resume** any managed Claude Code pane within seconds of the usage window resetting, with no human action.
- **Zero ceremony.** The user opens a tmux workbench and runs `claude` in any pane, wherever. The tool discovers and manages it automatically — no per-session registration, no workdir parameters, no naming.
- **Unattended-overnight safe** via macOS wake scheduling, with a battery-friendly fallback when sudo access to `pmset` isn't available.
- **Notify** on limit hit and on successful resume.

## 3. Non-goals

- Preventing the limit from being hit (throttling, quota monitoring). Recovery-only.
- Managing blockers other than the usage-quota marker (context-window exhaustion, auth failures, network errors).
- Non-macOS platforms. Wake-scheduling primitives differ; deferred.
- Bypassing `--resume`'s known context-loss bug (Claude Code issue #3138). Relies on whatever `--resume` provides; surfaces degradation when detected.
- Supporting a non-tmux flow. Sessions must run inside tmux.

## 4. Architecture

### Core model

**One long-lived tmux session** named `claude-work` acts as a workbench. The user opens panes/windows inside it as they would in any tmux session, runs `claude` wherever they like, and moves on.

**One supervisor daemon** continuously scans every pane in `claude-work`, detects panes that have a `claude` child process, maps each to its session JSONL, and watches those JSONLs for the usage-limit marker. On a hit, it schedules a wake, sleeps until reset, and injects `C-c` + `claude --resume <uuid>` into the pane.

```
┌─────────────────────────────────────────────────────────────────┐
│  claude-resume CLI                                              │
│  (no args) | list | supervise | status | doctor |               │
│  install-agent | uninstall-agent                                │
└────────────────────┬────────────────────────────────────────────┘
                     │ writes
                     ▼
            ~/.claude-resume/state.json
                     ▲
                     │ reads
┌────────────────────┴────────────────────────────────────────────┐
│  Supervisor daemon (`claude-resume supervise`)                  │
│                                                                 │
│   pane scanner (every 5s):                                      │
│     tmux list-panes -a -t claude-work -F \                      │
│       '#{pane_id} #{pane_pid} #{pane_current_path}'             │
│     for each pane: is `claude` running as a child of pane_pid?  │
│       → resolve pane_current_path → project slug                │
│       → find latest JSONL in ~/.claude/projects/<slug>/         │
│       → track {pane_id → session_uuid, cwd, jsonl_path}         │
│                                                                 │
│   JSONL watcher (watchdog):                                     │
│     on modify: scan tail for "Claude AI usage limit reached|ts" │
│       → wake scheduler: pmset | caffeinate                      │
│       → notifier.notify("limit_hit", ...)                       │
│       → sleep until ts                                          │
│       → tmux send-keys <pane_id> C-c                            │
│       → tmux send-keys <pane_id> "claude --resume <uuid>" Enter │
│       → notifier.notify("resumed", ...)                         │
└─────────────────────────────────────────────────────────────────┘
```

### 4.1 Components

| Component | Responsibility |
|---|---|
| `claude_resume/cli.py` | Argparse subcommand parser, user-facing I/O |
| `claude_resume/supervisor.py` | Daemon loop: pane scanner + JSONL watcher + resume orchestration |
| `claude_resume/tmux.py` | Thin wrapper over `tmux` subprocess (list-panes, send-keys, new-session, kill-session, has-session) |
| `claude_resume/discovery.py` | cwd → project-slug conversion, latest-JSONL resolution, pid → claude-child detection |
| `claude_resume/state.py` | Read/write `state.json` atomically |
| `claude_resume/wake.py` | `pmset schedule wake` + `caffeinate -i` fallback |
| `claude_resume/notify.py` | Pluggable notifier interface; `OsaScriptNotifier` default |
| `claude_resume/launchd.py` | Plist generation + `launchctl` bootstrap/bootout |
| `tests/` | pytest suites per module |

### 4.2 External dependencies

- **stdlib:** `subprocess`, `pathlib`, `json`, `argparse`, `dataclasses`, `logging`, `datetime`, `tomllib` (Python 3.11+)
- **Third-party:** `watchdog` (filesystem event monitoring). Polling fallback via `os.stat` if unavailable.
- **System tools:** `tmux`, `pmset`, `caffeinate`, `osascript`, `launchctl`, `pgrep`

### 4.3 State schema

Path: `~/.claude-resume/state.json`

```json
{
  "version": 2,
  "tracked_panes": {
    "%42": {
      "pane_id": "%42",
      "tmux_session": "claude-work",
      "tmux_window": "claude-work:1",
      "cwd": "/Users/sajeevnair/code/unisync-QUS-373",
      "project_slug": "-Users-sajeevnair-code-unisync-QUS-373",
      "session_uuid": "b3c5e1f0-4a7b-4d8c-9e12-abc123def456",
      "jsonl_path": "/Users/sajeevnair/.claude/projects/-Users-sajeevnair-code-unisync-QUS-373/b3c5e1f0-4a7b-4d8c-9e12-abc123def456.jsonl",
      "first_seen_at": "2026-04-17T08:30:00-07:00",
      "last_limit_hit_at": null,
      "last_reset_at": null,
      "last_resumed_at": null,
      "resume_count": 0
    }
  },
  "supervisor": {
    "pid": 42817,
    "started_at": "2026-04-17T08:00:00-07:00",
    "last_heartbeat_at": "2026-04-17T10:15:23-07:00"
  }
}
```

- **Keyed by tmux pane_id** (`%42`, stable for pane lifetime). When a pane closes, its entry is pruned on next scan.
- `session_uuid` and `jsonl_path` update if the claude inside the pane is relaunched (new JSONL).
- `supervisor.last_heartbeat_at` updated every scan cycle; `status` subcommand reads this.

Writes are atomic: `state.json.tmp` → `fsync` → `rename`.

### 4.4 Config schema

Path: `~/.claude-resume/config.toml`

```toml
[supervisor]
log_level = "INFO"
pane_scan_interval_seconds = 5
resume_retry_attempts = 2
wake_buffer_seconds = 30       # wake N seconds before reset

[workbench]
session_name = "claude-work"   # tmux session created/attached by `claude-resume` (no args)

[notifications]
channels = ["osascript"]       # v2: add "discord"
```

## 5. Data flow — hot path

1. **User enters workbench:** `claude-resume`
   - If tmux session `claude-work` exists, `exec tmux attach -t claude-work`
   - Otherwise `tmux new-session -s claude-work` then attach
2. Inside the workbench, user `cd`s anywhere, runs `claude` (or opens new tmux windows/panes via `C-b c` / `C-b "` and runs `claude` in each). No further CLI action needed.
3. **Supervisor's pane scanner** (runs every 5s) executes `tmux list-panes -a -t claude-work -F '#{pane_id} #{pane_pid} #{pane_current_path}'`. For each pane:
   - `pgrep -P <pane_pid> claude` → detect running claude
   - Convert `pane_current_path` to project slug (`/Users/x/code/y` → `-Users-x-code-y`)
   - Find newest JSONL in `~/.claude/projects/<slug>/`
   - Upsert state entry keyed by `pane_id`
4. **JSONL watcher** (watchdog `Observer` on `~/.claude/projects/`) fires `FileModifiedEvent`. Supervisor reads the tail, matches the limit regex `^.*Claude AI usage limit reached\|(\d{10})$`.
5. Mapping path: JSONL path → `state.tracked_panes[*].jsonl_path` → pane_id.
6. Supervisor:
   - Parses unix timestamp → `datetime`
   - Updates state: `last_limit_hit_at`, `last_reset_at`
   - Schedules wake: `sudo -n pmset schedule wake "<reset - 30s, formatted MM/DD/YYYY HH:MM:SS>"`
   - Dispatches notification: `"pane <id> (<cwd>): limit hit, resuming at <local time>"`
   - Spawns worker thread that sleeps until reset time
7. Mac sleeps if idle. At `reset - 30s`, pmset wakes it.
8. Worker:
   - `tmux send-keys -t <pane_id> C-c` (flush stuck TUI)
   - `sleep 0.5`
   - `tmux send-keys -t <pane_id> "claude --resume <uuid>" Enter`
   - Waits up to 30s for new lines appended to the existing `<uuid>.jsonl` to confirm resumption (resume reuses the same JSONL; no new file)
   - Updates state: `last_resumed_at`, `resume_count += 1`
   - Dispatches notification: `"pane <id>: resumed"`
9. User comes back, `claude-resume attach` (or plain `tmux attach -t claude-work`), sees work continued.

## 6. Subcommand reference

| Command | Purpose |
|---|---|
| `claude-resume` (no args) | Create or attach the `claude-work` tmux session. Primary entry point. |
| `claude-resume list` | Table of every tracked pane: pane_id, cwd, session_uuid, last limit hit, resume count |
| `claude-resume supervise` | Run the daemon in foreground. Used by launchd; also for dev. |
| `claude-resume status` | Daemon running state (PID, last heartbeat, tracked pane count) |
| `claude-resume doctor` | Probe `tmux`, `pmset` sudo access, `osascript`, `watchdog`, `pgrep`; print actionable guidance |
| `claude-resume install-agent` | Write launchd plist and `launchctl bootstrap` |
| `claude-resume uninstall-agent` | `launchctl bootout` and remove plist |

Deliberately **not** provided: `start`, `stop`, `adopt`, per-session naming, `--workdir`. Users run `claude` in any tmux pane they want; the tool discovers rather than registers. `adopt` for external tmux sessions is a v2+ possibility if needed.

## 7. Error handling

| Condition | Behavior |
|---|---|
| `pmset` needs sudo and `sudo -n` fails | Log warning, fall back to `caffeinate -i` in background. `doctor` guides user to the NOPASSWD sudoers entry. |
| Pane dies while waiting for reset | Cancel the scheduled wake/sleep for that pane. Remove from state. Log. |
| `claude --resume` fails or starts with lost context (issue #3138) | Detect via no new lines appended to the session JSONL within 30s of keystroke injection. Retry once. If still failing, log degradation (keeps retrying on next limit hit; user can intervene). |
| Multiple JSONLs in the same project dir | Pick the one with most recent mtime at pane-discovery time. Pin it to the pane so mid-session changes don't cause drift. |
| Pane cwd has no JSONL yet (claude just started, hasn't written anything) | Skip this scan cycle; re-check next one. |
| Multiple panes in same cwd (two claudes, same project) | Each gets its own JSONL (UUIDs differ). Pin per-pane by newest-at-discovery. |
| Supervisor crashes | launchd `KeepAlive=true` restarts. Circuit breaker: 3 crashes within 60s → stop restarting, fire osascript alert. |
| `watchdog` not installed | Fall back to 2s polling over `os.stat` mtimes of tracked JSONLs. |
| User runs `claude-resume supervise` twice | PID file at `~/.claude-resume/supervisor.pid` + `fcntl.flock`; second invocation exits with a clear message. |

## 8. Testing

### 8.1 Unit tests (pytest)

- `test_discovery.py` — cwd → slug conversion, slug collision cases, latest-JSONL selection with ties, pid → claude-child detection (mocked `pgrep`)
- `test_state.py` — atomic write, schema migration v1→v2, pane pruning on pane-gone
- `test_tmux.py` — subprocess mocking, `list-panes` parsing, `send-keys` quoting for `C-c` and paths with spaces
- `test_wake.py` — `sudo -n pmset -g` probe, pmset date formatting, caffeinate fallback invocation
- `test_notify.py` — osascript command construction, pluggable dispatch, no-op in test mode
- `test_supervisor.py` — regex against real JSONL fixtures, timestamp parsing edge cases (Y2K38, timezone boundaries)

### 8.2 Integration tests

A **fake `claude`** shell script:
- Writes synthetic activity to a new JSONL in a test project dir
- After N seconds, appends a forged `Claude AI usage limit reached|<ts>` with `ts = now + 10s`
- On re-invocation with `--resume <uuid>`, appends to the same JSONL

Spin up a throwaway tmux session, run fake-claude inside a pane, start the supervisor, assert:
- Pane discovered within one scan cycle
- Notification dispatched on limit hit (mock channel)
- Wake scheduled (mocked `pmset`)
- `send-keys` invoked with `C-c` then `claude --resume <uuid>` within 2s of reset
- State mutations correct

### 8.3 Manual e2e

Dogfood on the live 2-session workflow. Document observations in README's "Known quirks" section.

## 9. Project layout

```
~/code/claude-resume/
├── pyproject.toml
├── README.md
├── LICENSE                            (MIT)
├── .gitignore
├── claude_resume/
│   ├── __init__.py
│   ├── __main__.py                    (python -m claude_resume)
│   ├── cli.py
│   ├── supervisor.py
│   ├── discovery.py
│   ├── tmux.py
│   ├── state.py
│   ├── wake.py
│   ├── notify.py
│   └── launchd.py
├── tests/
│   ├── conftest.py
│   ├── fixtures/
│   │   ├── limit_line.jsonl
│   │   └── normal_session.jsonl
│   ├── test_discovery.py
│   ├── test_state.py
│   ├── test_tmux.py
│   ├── test_wake.py
│   ├── test_notify.py
│   └── test_supervisor.py
├── scripts/
│   ├── fake-claude.sh
│   └── com.sajeevnair.claude-resume.plist.template
└── docs/
    └── design/
        └── 2026-04-17-claude-resume-design.md
```

## 10. Install & usage (target README)

```bash
# install
pipx install claude-resume

# one-time macOS setup (optional, enables Mac sleep between resumes)
sudo visudo
  # add: sajeevnair ALL=(root) NOPASSWD: /usr/bin/pmset schedule wake *

# start the supervisor (auto-starts at login after this)
claude-resume install-agent

# enter the workbench — primary usage
claude-resume
  # inside: cd anywhere, run `claude`, open more panes (C-b c), run `claude` in those too.
  # Done. Supervisor handles everything else.

# see what's tracked
claude-resume list

# check health
claude-resume doctor
```

## 11. Open questions (non-blocking)

- **PyPI name reservation** — `claude-resume`. Reserve early; not blocking v1.
- **Log rotation** — `~/.claude-resume/supervisor.log` daily truncate for v1. Hook into `newsyslog` later if needed.
- **Cross-user install** — single-user tool. Not a concern for v1.

## 12. Milestones

- **v0.1.0 (MVP):** workbench entry (`claude-resume`), `list`, `supervise`, `status`, + limit detection, pmset wake, osascript notify.
- **v0.2.0:** `doctor`, `install-agent`, `uninstall-agent`, caffeinate fallback, supervisor crash circuit breaker.
- **v0.3.0:** Discord notifier, `adopt` for external tmux sessions (if a need emerges), README polish, PyPI publish.

## 13. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| `--resume` loses context (issue #3138) | Medium | Medium | Detect and log; accept degradation; revisit in v2 |
| Limit-marker format changes in a future Claude Code release | Low | High | Regex pinned to `\|<10-digit-unix-ts>$`; graceful no-op if not matched; monitor issue tracker |
| pmset wake blocked by macOS power policy | Low | Medium | Caffeinate fallback; `doctor` surfaces the issue |
| tmux version skew (pre-3.0) | Low | Low | Document minimum tmux 3.0 in README |
| Two `supervise` instances running | Low | Medium | PID file + `flock`; refuse second invocation |
| Pane scan overhead with many panes | Low | Low | 5s interval; `list-panes` is O(panes) and cheap (<10ms for 50 panes) |
| Ambiguous JSONL (rapid relaunches in same cwd within 1s) | Low | Low | Pin per-pane at discovery; tolerate staleness until next scan |
