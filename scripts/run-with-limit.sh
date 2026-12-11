# Sourced by run-headless.sh (and tests/test_run_headless.py). macOS has no `timeout` command, so this
# works the same on macOS and Linux.
#
#   run_with_limit SECONDS command [args...]
#
# Runs the command in the background and waits for it. If it is still running after SECONDS, the
# command and everything it started (e.g. a python run_daily.py child) get SIGTERM, then SIGKILL
# 10s later. Returns the command's exit code, or 124 on timeout (same as GNU timeout).
# Why: on 2026-11-23 the network dropped mid-run and `claude -p` retried for 4 hours, so every
# later hourly check that day was skipped.

_descendants() {   # pids of every process below $1, deepest first
  local child
  for child in $(pgrep -P "$1" 2>/dev/null); do
    _descendants "$child"
    echo "$child"
  done
}

_kill_tree() {     # signal $2 to process $1 and all of its descendants
  local pid
  for pid in $(_descendants "$1") "$1"; do
    kill "-$2" "$pid" 2>/dev/null
  done
}

run_with_limit() {
  local limit="$1"; shift
  local flag rc pid watcher
  # A full template with X's: Linux's mktemp (GNU) rejects macOS's `mktemp -t name` form.
  flag="$(mktemp "${TMPDIR:-/tmp}/run-with-limit.XXXXXX")" || return 1
  rm -f "$flag"                      # created by the watcher only when it fires
  "$@" &
  pid=$!
  (
    sleep "$limit"
    if kill -0 "$pid" 2>/dev/null; then
      : >"$flag"
      _kill_tree "$pid" TERM
      sleep 10
      _kill_tree "$pid" KILL
    fi
  ) &
  watcher=$!
  wait "$pid"
  rc=$?
  _kill_tree "$watcher" TERM         # the command finished first: stop the watcher and its sleep
  wait "$watcher" 2>/dev/null
  if [[ -e "$flag" ]]; then
    rm -f "$flag"
    return 124
  fi
  return "$rc"
}
