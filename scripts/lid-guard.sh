#!/bin/bash
# Sourced by scripts/run-headless.sh: is the Mac's lid closed?
#
#   source scripts/lid-guard.sh
#   LID="$(lid_guard)"      # empty = run; otherwise why not (exit status 1)
#
# With the lid closed and no external display, a Mac sleeps, and launchd fires the hourly check during a
# "dark wake" a few seconds long. A run started then is frozen as soon as the Mac sleeps again: the agent's
# command timeout runs out in clock time, the fetch is stopped, and nothing is delivered (2026-12-25 and
# 2026-12-28 with claude -p). So a due run is skipped while the lid is closed; the next hourly check retries.
# A Mac run closed on an external display doesn't sleep: set SKIP_IF_LID_CLOSED=0 to run it anyway.
#
# Not a Mac, or no clamshell (Mac mini, iMac): ioreg has no AppleClamshellState, so the guard passes.
# IOREG overrides the ioreg command (tests).
lid_guard() {
  local ioreg="${IOREG:-ioreg}" out
  command -v "$ioreg" >/dev/null 2>&1 || return 0
  out="$("$ioreg" -r -k AppleClamshellState -d 1 2>/dev/null)" || return 0
  if [[ "$out" == *'"AppleClamshellState" = Yes'* ]]; then
    echo "lid closed (the Mac sleeps)"
    return 1
  fi
  return 0
}
