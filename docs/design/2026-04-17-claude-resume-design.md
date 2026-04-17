# claude-resume — Design Spec

**Date:** 2026-04-17
**Author:** Sajeev Nair
**Status:** Draft
**Target repo:** `github.com/sajeevnair/claude-resume` (public)

## 1. Problem

When Claude Code hits any usage-quota limit (whatever the window: session, daily, weekly, per-plan), the TUI prints:

```
Claude usage limit reached. Your limit will reset at <HH>(am|pm) (<Timezone>)
```

and blocks further input until the window resets. The underlying session JSONL log records a machine-readable variant:

```
Claude AI usage limit reached|<unix_timestamp>
```

The exact limits (their duration, when they trigger, what tier they apply to) change over time and differ across plans. This tool is deliberately agnostic to *which* limit was hit — it reacts to the single machine-readable marker and the reset timestamp it carries.

Users running two or more parallel sessions unattended currently must:

1. Notice the limit hit (or come back to find it long stale),
2. Manually kill each stuck TUI,
3. Relaunch `claude --resume <session-id>` per project,
4. Restart their workflow.

This wastes hours of wall-clock progress and burns cache warmth across restarts.

## 2. Goals

- **Auto-resume** each managed Claude Code session within seconds of the usage window resetting (whatever its duration), with no human action.
- **Detect limits reliably** via session-log tailing rather than stdout scraping of the TUI.
- **Support two launch modes:** adopt an already-running session, or launch a new one under management.
- **Work overnight unattended** via macOS wake scheduling, with a battery-friendly fallback when sudo access to `pmset` isn't available.
- **Notify** on limit hit and on successful resume so the user knows state without attaching to the session.

## 3. Non-goals

- Preventing the limit from being hit (throttling, quota monitoring). Claude Code doesn't expose live quota in a scriptable way; this tool is recovery-only.
- Managing blockers other than the usage-quota limit (context-window exhaustion, auth failures, network errors — out of scope for v1).
- Non-macOS platforms. Linux wake-scheduling primitives differ and are deferred.
- Bypassing `--resume`'s known context-loss bug (Claude Code issue #3138). The tool relies on whatever `--resume` provides and surfaces degradation when detected.
- Supporting the non-tmux "plain terminal" flow. User has agreed to run sessions under tmux.

## 4. Architecture

```
┌────────────────────────────────────────────────────────────────┐
│  claude-resume CLI                                             │
│  start | adopt | list | attach | stop | supervise |            │
│  status | doctor | install-agent | uninstall-agent             │
└────────────────────┬───────────────────────────────────────────┘
                     │ writes
                     ▼
            ~/.claude-resume/state.json
                     ▲
                     │ reads
┌────────────────────┴───────────────────────────────────────────┐
│  Supervisor daemon  (`claude-resume supervise`)                │
│                                                                │
│   watchdog → tails ~/.claude/projects/*/*.jsonl                │
│       └─► detect "Claude AI usage limit reached|<ts>"          │
│                 │                                              │
│                 ├─► map jsonl → managed session via state      │
│                 ├─► wake scheduler: pmset | caffeinate         │
│                 ├─► notifier.notify("limit_hit", ...)          │
│                 ├─► sleep until <ts>                           │
│                 ├─► tmux send-keys C-c  (flush stuck TUI)      │
│                 ├─► tmux send-keys "claude --resume <id>"      │
│                 └─► notifier.notify("resumed", ...)            │
└────────────────────────────────────────────────────────────────┘
```

### 4.1 Components

| Component | Responsibility |
|---|---|
| `claude_resume/cli.py` | Argparse subcommand parser, user-facing I/O |
| `claude_resume/supervisor.py` | Daemon loop, JSONL tailing, limit detection, orchestration |
| `claude_resume/tmux.py` | Thin wrapper over `tmux` subprocess (new-session, send-keys, list, kill) |
| `claude_resume/state.py` | Read/write `state.json`, JSONL session-ID discovery, atomic updates |
| `claude_resume/wake.py` | `pmset schedule wake` + `caffeinate -i` fallback |
| `claude_resume/notify.py` | Pluggable notifier interface; `OsaScriptNotifier` default |
| `claude_resume/launchd.py` | Plist generation + `launchctl` bootstrap/bootout |
| `tests/` | pytest suites per module |

### 4.2 External dependencies

- **stdlib:** `subprocess`, `pathlib`, `json`, `argparse`, `dataclasses`, `logging`, `datetime`, `tomllib` (Python 3.11+)
- **Third-party:** `watchdog` (filesystem event monitoring). Fallback implemented as polling `os.stat` if `watchdog` unavailable, to keep install friction low.
- **System tools invoked:** `tmux`, `pmset`, `caffeinate`, `osascript`, `launchctl`

### 4.3 State schema

Path: `~/.claude-resume/state.json`

```json
{
  "version": 1,
  "sessions": {
    "qus-373": {
      "name": "qus-373",
      "workdir": "/Users/sajeevnair/code/unisync-QUS-373",
      "project_slug": "-Users-sajeevnair-code-unisync-QUS-373",
      "tmux_target": "mywork:0",
      "session_uuid": "b3c5e1f0-4a7b-4d8c-9e12-abc123def456",
      "discovery": "tracked",
      "created_at": "2026-04-17T08:30:00-07:00",
      "last_limit_hit_at": null,
      "last_reset_at": null,
      "last_resumed_at": null,
      "resume_count": 0
    }
  }
}
```

Writes are atomic: write to `state.json.tmp`, `fsync`, then `rename`.

### 4.4 Config schema

Path: `~/.claude-resume/config.toml`

```toml
[supervisor]
log_level = "INFO"
poll_interval_seconds = 2          # watchdog event backup poll
resume_retry_attempts = 2
wake_buffer_seconds = 30           # wake N seconds before reset to be ready

[notifications]
channels = ["osascript"]           # extensible: add "discord" in v2

# [notifications.discord]  # v2 only
# webhook_url = ""
```

## 5. Data flow — the hot path

1. User runs `claude-resume start --name qus-373 --workdir ~/code/unisync-QUS-373`
2. CLI:
   - Resolves project slug: `/Users/sajeevnair/code/unisync-QUS-373` → `-Users-sajeevnair-code-unisync-QUS-373`
   - Snapshots existing JSONLs in `~/.claude/projects/<slug>/`
   - Creates tmux session `cr-qus-373` with initial window in the workdir
   - Sends `claude` + Enter to the tmux pane
   - Polls for new JSONL file (up to 10s); on discovery, records `session_uuid` from filename stem
   - Writes state entry with `discovery: "tracked"`
3. Claude Code runs normally; user interacts via `claude-resume attach qus-373` (→ `tmux attach -t cr-qus-373`)
4. Supervisor daemon (separate process, launched via `claude-resume supervise` or launchd) is already running with an active `watchdog.observers.Observer` on `~/.claude/projects/`
5. User hits the usage limit. Claude Code appends `Claude AI usage limit reached|1713312000` to the JSONL.
6. Supervisor receives `FileModifiedEvent`, reads the tail of the file, matches the limit regex
7. Supervisor:
   - Maps JSONL path → managed session via state's `project_slug` + `session_uuid`
   - Parses unix timestamp `1713312000` → `datetime(2026-04-17T01:00:00+00:00)`
   - Updates state: `last_limit_hit_at`, `last_reset_at`
   - Schedules wake: `sudo -n pmset schedule wake "04/17/2026 17:59:30"` (30s before reset per `wake_buffer_seconds`)
   - Dispatches notification: "qus-373 hit limit, resuming at 6:00pm"
   - Spawns per-session worker thread that sleeps until reset time
8. Mac sleeps (user went to bed). At 17:59:30, `pmset` wakes the Mac.
9. Worker thread's sleep completes at 18:00:00. It:
   - Sends `C-c` to tmux pane via `tmux send-keys -t mywork:0 C-c`
   - Waits 500ms
   - Sends `claude --resume b3c5e1f0-... \n` via `tmux send-keys`
   - Waits up to 30s for new lines to appear in the existing `<session_uuid>.jsonl` to confirm resumption (resume reuses the same JSONL, not a new file)
   - Updates state: `last_resumed_at`, `resume_count += 1`
   - Dispatches notification: "qus-373 resumed"
10. User wakes up, attaches, sees work continued through the night.

## 6. Subcommand reference

| Command | Purpose |
|---|---|
| `claude-resume start --name N --workdir W` | Create tmux session, launch managed `claude` inside it, track session UUID |
| `claude-resume adopt --name N --workdir W --tmux-target T` | Bring an already-running tmux-hosted `claude` under management via most-recent-JSONL heuristic |
| `claude-resume list` | Show all managed sessions, tmux target, last limit hit, resume count |
| `claude-resume attach N` | Convenience wrapper for `tmux attach -t cr-<N>` |
| `claude-resume stop N` | Kill tmux session and remove from state |
| `claude-resume supervise` | Run the daemon in foreground (used by launchd, or for dev) |
| `claude-resume status` | Print daemon running state (PID from launchd, last heartbeat) |
| `claude-resume doctor` | Probe `tmux`, `pmset` sudo access, `osascript`, `watchdog` availability; print actionable guidance |
| `claude-resume install-agent` | Write launchd plist and bootstrap |
| `claude-resume uninstall-agent` | Bootout and remove plist |

## 7. Error handling

| Condition | Behavior |
|---|---|
| `pmset` needs sudo and `sudo -n` fails | Log warning, fall back to `caffeinate -i` in background. `doctor` guides user to NOPASSWD sudoers entry. |
| tmux pane died mid-wait | Mark session `orphaned`, notify user, stop tracking. User manually cleans up and `adopt`s again. |
| `claude --resume` fails or starts with lost context (issue #3138) | Detect via no new lines appended to the session JSONL within 30s of keystroke injection. Retry once with same UUID. If still failing, fall back to plain `claude` (starts fresh session) and log degradation in state. |
| Limit marker not found but session idle beyond an expected threshold | Not auto-handled in v1. User can manually `claude-resume kick N` (deferred to v2). |
| Supervisor crashes | launchd `KeepAlive=true` restarts. Circuit breaker: if 3 crashes within 60s, stop restarting and fire an osascript alert. |
| Multiple JSONLs for same project in adopt mode | List files with mtimes, prompt user to select interactively. |
| `watchdog` not installed | Fall back to 2s-polling loop over `os.stat` mtimes. Slower, still functional. |

## 8. Testing

### 8.1 Unit tests (pytest)

- `test_state.py` — atomic write, schema validation, session-UUID discovery from fresh JSONL dirs
- `test_tmux.py` — subprocess mocking; verifies `send-keys` quoting for `C-c`, paths with spaces, session names
- `test_wake.py` — `sudo -n pmset -g` probe branching; pmset date formatting; caffeinate fallback invocation
- `test_notify.py` — osascript command construction; pluggable notifier dispatch; no-op in test mode
- `test_supervisor.py` — regex against fixtures of real JSONL limit lines; timestamp parsing edge cases (timezone-naive, Y2K38, leap seconds)

### 8.2 Integration tests

Spawn a **fake `claude` shell script** that:
- Writes a JSONL with normal activity
- After N seconds, appends a forged `Claude AI usage limit reached|<ts>` line with `ts = now + 10s`
- Exits cleanly

Run supervisor end-to-end against a real tmux session wrapping the fake claude. Assert:
- Notification fired on limit hit
- Wake scheduled (mocked `pmset` via shim)
- `send-keys` invoked with `C-c` then `claude --resume <uuid>` within 2s of reset time
- State updated correctly

### 8.3 Manual e2e

Dogfood on live 2-session workflow. Document observations in README's "Known quirks" section.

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
│   ├── tmux.py
│   ├── state.py
│   ├── wake.py
│   ├── notify.py
│   └── launchd.py
├── tests/
│   ├── conftest.py
│   ├── fixtures/
│   │   ├── limit_line.jsonl           (real captured sample)
│   │   └── normal_session.jsonl
│   ├── test_state.py
│   ├── test_tmux.py
│   ├── test_wake.py
│   ├── test_notify.py
│   └── test_supervisor.py
├── scripts/
│   ├── fake-claude.sh                 (integration test helper)
│   └── com.sajeevnair.claude-resume.plist.template
└── docs/
    └── superpowers/
        └── specs/
            └── 2026-04-17-claude-resume-design.md
```

## 10. Install & usage (target README summary)

```bash
# install
pipx install claude-resume        # or: pip install --user claude-resume

# one-time macOS setup (optional, enables Mac sleep between resumes)
sudo visudo
  # add: sajeevnair ALL=(root) NOPASSWD: /usr/bin/pmset schedule wake *

# start the supervisor (auto-starts at login after this)
claude-resume install-agent

# launch a managed session
claude-resume start --name qus-373 --workdir ~/code/unisync-QUS-373

# adopt an existing tmux-hosted session
claude-resume adopt --name other --workdir ~/code/other --tmux-target other-work:0

# check health
claude-resume doctor

# see what's tracked
claude-resume list
```

## 11. Open questions (non-blocking)

- **Publishing:** PyPI name is `claude-resume`. Should reserve early. Not blocking v1 dev.
- **Launchd log rotation:** `~/.claude-resume/supervisor.log` — simple daily truncate, or hook into macOS `newsyslog`? Daily truncate for v1.
- **Cross-user install:** tool is single-user. Not a concern for v1.

## 12. Milestones

- **v0.1.0 (MVP):** `start`, `adopt`, `list`, `attach`, `stop`, `supervise`, `status` + limit detection + pmset wake + osascript notify. No launchd, no doctor.
- **v0.2.0:** `doctor`, `install-agent`, `uninstall-agent`, caffeinate fallback, circuit breaker on crashes.
- **v0.3.0:** Discord notifier, `kick` subcommand for manual re-resume, README polish, PyPI publish.

## 13. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| `--resume` loses context (issue #3138) | Medium | Medium | Detect and surface in logs; accept degradation; v2 explores workarounds |
| Limit marker format changes in a Claude Code update | Low | High | Regex pinned to `\|<10-digit-unix-ts>$` pattern; monitor issue tracker; graceful no-op if not matched |
| pmset wake denied by macOS power policy | Low | Medium | Caffeinate fallback covers this; `doctor` surfaces the issue |
| tmux version skew (pre-3.0 lacks some send-keys options) | Low | Low | Document minimum tmux version (3.0+) in README |
| User runs multiple `supervise` instances | Low | Medium | PID file at `~/.claude-resume/supervisor.pid`; refuse to start if already running |
