#!/usr/bin/env bash
# Fake claude for integration tests.
# Usage:
#   fake-claude.sh <project_slug_dir>               # fresh session
#   fake-claude.sh <project_slug_dir> --resume <uuid>  # resume existing
#
# On fresh run: generates a new UUID, writes a JSONL with normal activity,
#   then after 3 seconds appends a limit-reached marker with reset=now+10s.
# On --resume: appends to the given UUID's JSONL.

set -eu

slug_dir="$1"
shift || true

if [[ "${1:-}" == "--resume" ]]; then
  uuid="$2"
  jsonl="$slug_dir/$uuid.jsonl"
  echo "{\"role\":\"assistant\",\"content\":\"resumed at $(date +%s)\"}" >> "$jsonl"
  exit 0
fi

# Fresh session
uuid="$(uuidgen | tr '[:upper:]' '[:lower:]')"
mkdir -p "$slug_dir"
jsonl="$slug_dir/$uuid.jsonl"
echo "{\"role\":\"user\",\"content\":\"go\"}" > "$jsonl"
echo "{\"role\":\"assistant\",\"content\":\"working...\"}" >> "$jsonl"

sleep 3
reset_ts=$(($(date +%s) + 10))
echo "{\"role\":\"system\",\"error\":\"Claude AI usage limit reached|$reset_ts\"}" >> "$jsonl"

# In a real integration test, the supervisor would send C-c here.
# Block so the tmux pane shows we're "stuck" after the limit.
while true; do sleep 1; done
