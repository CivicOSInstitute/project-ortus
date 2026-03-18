#!/usr/bin/env bash
set -euo pipefail

LANE="${1:-all}"
DATE="$(date +%F)"

mkdir -p artifacts/claude-lane

run_prompt() {
  local lane="$1"
  local prompt_file="automation/prompts/${lane}.md"
  if [[ ! -f "$prompt_file" ]]; then
    echo "Missing prompt file: $prompt_file" >&2
    return 1
  fi

  echo "Running lane: $lane"
  claude --print "$(cat "$prompt_file")" > "artifacts/claude-lane/${lane}-${DATE}.md"
}

case "$LANE" in
  governance|grading|validation|simulation)
    run_prompt "$LANE"
    ;;
  all)
    run_prompt governance
    run_prompt grading
    run_prompt validation
    run_prompt simulation
    ;;
  *)
    echo "Unknown lane: $LANE" >&2
    exit 1
    ;;
esac

echo "Claude lane run complete: $LANE"
