#!/bin/bash
# Hourly entry point for the daily run (fired by launchd, cron, systemd or Task Scheduler; see
# docs/scheduled-task.md).
#
#   scripts/run-headless.sh             # check the window, then run the agent headless if due
#   scripts/run-headless.sh --dry-run   # print status, prompt and command; do not start the agent
#   scripts/run-headless.sh --no-limit  # this run only: no time limit (same as RUN_LIMIT_MINUTES=0)
#
# The agent is $AGENT_CMD (default `claude -p`; scripts/agent-command.sh). The cheap `--check` runs here in
# the shell, so `done` / `outside-window` firings never start it.
# `--check` also validates the config (src/validate_config.py): if it's broken, the run doesn't start
# (exit 4). Then the checkout guard (scripts/checkout-guard.sh): if this folder isn't on `main` or has
# uncommitted code changes, the run doesn't start (exit 3). Either way, on the last check it sends the
# "run failed" note by `delivery.method` (src/deliver.py): smtp from the shell, agent-email by starting
# the agent only for that, local-only not at all.
# A due run is also skipped while a Mac's lid is closed (scripts/lid-guard.sh; SKIP_IF_LID_CLOSED=0 turns
# that off), and each firing first drops logs older than LOG_KEEP_DAYS days (src/prune_logs.py).
set -uo pipefail

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1

# Stops a hung run so the next hourly check can retry. Any limit under the hour between checks works;
# 50 min leaves room for a big day (e.g. a backfill with dozens of jobs to score). 0 = no limit.
RUN_LIMIT_MINUTES="${RUN_LIMIT_MINUTES:-50}"
# Days of logs kept in user/logs/ (src/prune_logs.py, on each firing). 0 = keep everything.
LOG_KEEP_DAYS="${LOG_KEEP_DAYS:-7}"
# 1 = skip a due run while the Mac's lid is closed (it sleeps); 0 = run anyway, e.g. on an external display.
SKIP_IF_LID_CLOSED="${SKIP_IF_LID_CLOSED:-1}"
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run)  DRY_RUN=1 ;;
    --no-limit) RUN_LIMIT_MINUTES=0 ;;
    *) echo "unknown option: $arg (use --dry-run or --no-limit)" >&2; exit 64 ;;
  esac
done
if ! [[ "$RUN_LIMIT_MINUTES" =~ ^[0-9]+$ ]]; then
  echo "RUN_LIMIT_MINUTES must be a whole number of minutes (0 = no limit), got: $RUN_LIMIT_MINUTES" >&2
  exit 64
fi
if ! [[ "$LOG_KEEP_DAYS" =~ ^[0-9]+$ ]]; then
  echo "LOG_KEEP_DAYS must be a whole number of days (0 = keep everything), got: $LOG_KEEP_DAYS" >&2
  exit 64
fi
if ! [[ "$SKIP_IF_LID_CLOSED" =~ ^[01]$ ]]; then
  echo "SKIP_IF_LID_CLOSED must be 1 (skip while the lid is closed) or 0 (run anyway), got: $SKIP_IF_LID_CLOSED" >&2
  exit 64
fi
LIMIT_TEXT="$([[ "$RUN_LIMIT_MINUTES" == 0 ]] && echo "none" || echo "${RUN_LIMIT_MINUTES} min")"

# Per-user files (logs, daily output) live in user/ or $JOB_PIPELINE_HOME; src/paths.py is the one rule.
if ! USER_HOME="$(.venv/bin/python src/paths.py home)"; then
  echo "$(date '+%F %T') could not resolve the user directory (src/paths.py home)" >&2
  exit 1
fi
LOGS="$USER_HOME/logs"
mkdir -p "$LOGS"
STAMP="$(date +%F-%H%M)"
LOG="$LOGS/$STAMP.log"
log() { echo "$(date '+%F %T') $*" | tee -a "$LOGS/runs.log"; }

# Keep LOG_KEEP_DAYS days of logs. A dry run only reports what would go (below).
if (( ! DRY_RUN )); then
  PRUNED="$(.venv/bin/python src/prune_logs.py --days "$LOG_KEEP_DAYS" --summary 2>&1)" \
    || PRUNED="log pruning failed (src/prune_logs.py): $(printf '%s' "$PRUNED" | tail -n 1)"
  [[ -n "$PRUNED" ]] && log "$PRUNED"
fi

CHECK="$(.venv/bin/python src/run_daily.py --check 2>&1)"
STATUS="${CHECK%%$'\n'*}"                                   # first line: the status
DETAILS=""; [[ "$CHECK" == *$'\n'* ]] && DETAILS="${CHECK#*$'\n'}"   # any lines after it
# A run that is due but mustn't start: why, and the exit code (3 = checkout guard, 4 = invalid config).
NOT_STARTED=""; NOT_STARTED_RC=0
case "$STATUS" in
  done|outside-window)
    log "check=$STATUS; nothing to do"
    exit 0 ;;
  run|last-check) ;;
  invalid-config|invalid-config-last-check)
    NOT_STARTED="invalid config in user/criteria.yaml (python src/validate_config.py): $(printf '%s' "$DETAILS" | paste -sd ';' - | sed 's/;/; /g')"
    NOT_STARTED_RC=4 ;;
  *)
    log "check failed: $CHECK"
    osascript -e 'display notification "run_daily.py --check failed; see user/logs/runs.log" with title "Job pipeline"' 2>/dev/null
    exit 1 ;;
esac
IS_LAST=0; [[ "$STATUS" == last-check || "$STATUS" == invalid-config-last-check ]] && IS_LAST=1

source scripts/checkout-guard.sh
GUARD="$(checkout_guard)"
if [[ -n "$GUARD" && -z "$NOT_STARTED" ]]; then
  NOT_STARTED="checkout guard: $GUARD. The scheduled folder must be on main with no uncommitted code changes; work on the pipeline in a git worktree (docs/scheduled-task.md)"
  NOT_STARTED_RC=3
fi

# A closed lid: the Mac is asleep but for a few seconds, so a run started now would freeze.
source scripts/lid-guard.sh
LID=""; (( SKIP_IF_LID_CLOSED )) && LID="$(lid_guard)"

# How the digest goes out (delivery.method). It decides who sends the "run failed" note. If it can't be
# read (e.g. invalid config), fall back to agent-email, the original behavior.
METHOD="$(.venv/bin/python src/deliver.py method 2>/dev/null)" || METHOD="agent-email"
# The only recipient (delivery.email_to), for the prompts' {{EMAIL_TO}}. Empty when the config doesn't give
# exactly one address: then no agent is asked to email anyone, and a due run doesn't start.
EMAIL_TO="$(.venv/bin/python src/deliver.py recipient 2>/dev/null)" || EMAIL_TO=""
if [[ -z "$EMAIL_TO" && -z "$NOT_STARTED" ]]; then
  NOT_STARTED="could not read one address from delivery.email_to (python src/deliver.py recipient)"
  NOT_STARTED_RC=4
fi
case "$METHOD" in
  smtp)       NOTE_PLAN="would send the run-failed note (smtp)" ;;
  local-only) NOTE_PLAN="local-only: no run-failed note" ;;
  *)          NOTE_PLAN="$([[ -n "$EMAIL_TO" ]] && echo "would send the run-failed note" \
                           || echo "no valid delivery.email_to: no run-failed note")" ;;
esac
# With the lid closed only the shell can act, so only smtp still sends the note.
case "$METHOD" in
  smtp|local-only) LID_NOTE_PLAN="$NOTE_PLAN" ;;
  *)               LID_NOTE_PLAN="no run-failed note (the agent can't send it while the Mac sleeps)" ;;
esac

PROMPT="$(cat scripts/headless-prompt.md)"
PROMPT="${PROMPT//\{\{STATUS\}\}/$STATUS}"
PROMPT="${PROMPT//\{\{EMAIL_TO\}\}/$EMAIL_TO}"
source scripts/agent-command.sh
agent_command "$PROMPT"
CMD=("${AGENT_ARGV[@]}")

if (( DRY_RUN )); then
  echo "status: $STATUS"
  [[ -n "$DETAILS" ]] && printf '%s\n' "$DETAILS" | sed 's/^/        /'
  echo "guard:  ${GUARD:-ok}"
  if (( SKIP_IF_LID_CLOSED )); then echo "lid:    ${LID:-ok}"; else echo "lid:    not checked (SKIP_IF_LID_CLOSED=0)"; fi
  if (( LOG_KEEP_DAYS )); then echo "logs:   keep $LOG_KEEP_DAYS days"; else echo "logs:   keep everything (LOG_KEEP_DAYS=0)"; fi
  .venv/bin/python src/prune_logs.py --days "$LOG_KEEP_DAYS" --dry-run | sed 's/^/        /'
  if [[ -n "$LID" ]]; then
    echo "would skip: $LID$( ((IS_LAST)) && echo "; last check: $LID_NOTE_PLAN")"
    exit 0
  fi
  if [[ -n "$NOT_STARTED" ]]; then
    echo "would not start (exit $NOT_STARTED_RC)$( ((IS_LAST)) && echo "; last check: $NOTE_PLAN")"
    exit 0
  fi
  echo "log:    $LOG"
  echo "limit:  $LIMIT_TEXT"
  agent_command "<prompt>"
  echo "command: ${AGENT_ARGV[*]}"
  echo "--- prompt ---"
  echo "$PROMPT"
  exit 0
fi

# One run at a time: a run longer than an hour must not overlap the next firing.
LOCK="$LOGS/.run.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  log "check=$STATUS; previous run still in progress ($LOCK); skipping"
  exit 0
fi
trap 'rmdir "$LOCK"' EXIT

# Time limit: a run that hangs (2026-11-23: network drop, 4 h of API retries) would otherwise block
# every later hourly check that day. Normal runs take 5-10 min.
run_agent() {   # run_agent command [args...] -> its exit code, or 124 at the time limit; output to $LOG
  if (( RUN_LIMIT_MINUTES > 0 )); then
    source scripts/run-with-limit.sh
    run_with_limit "$((RUN_LIMIT_MINUTES * 60))" "$@" >"$LOG" 2>&1
  else
    "$@" >"$LOG" 2>&1
  fi
}

# The "run failed" note, by delivery.method. smtp sends it from the shell, with no agent, so it still
# goes out when the agent can't start (e.g. an expired sign-in); deliver.py sends it at most once a day.
# agent-email starts the agent only to send it. local-only sends nothing (the notification is all).
send_failed_note() {   # send_failed_note reason
  case "$METHOD" in
    smtp)
      log "last check: sending the run-failed note by smtp"
      .venv/bin/python src/deliver.py failed "$(date +%F)" --reason "$1" >>"$LOG" 2>&1
      log "run-failed note (smtp) exited $?" ;;
    local-only)
      log "last check: local-only, no run-failed note" ;;
    *)
      if [[ -z "$EMAIL_TO" ]]; then
        log "last check: no valid delivery.email_to; no run-failed note"
        return
      fi
      local note_prompt
      note_prompt="$(cat scripts/headless-not-started-prompt.md)"
      note_prompt="${note_prompt//\{\{REASON\}\}/$1}"
      note_prompt="${note_prompt//\{\{EMAIL_TO\}\}/$EMAIL_TO}"
      note_prompt="${note_prompt//\{\{DATE\}\}/$(date +%F)}"
      log "last check: starting the agent to send the run-failed note -> $LOG"
      agent_command "$note_prompt"
      run_agent "${AGENT_ARGV[@]}"
      log "agent (run-failed note) exited $?" ;;
  esac
}

# Lid closed: skip, and let the next hourly check retry. No macOS notification (no one would see it). On the
# last check, smtp still sends the note from the shell; an agent can't, as the Mac goes back to sleep.
if [[ -n "$LID" ]]; then
  if (( ! IS_LAST )); then
    log "check=$STATUS; $LID; skipping (next check retries)"
  else
    log "check=$STATUS; $LID; skipping (the last check of the day: no digest today)"
    case "$METHOD" in
      smtp|local-only) send_failed_note "the Mac's lid was closed at the last check of the day, so the run didn't start" ;;
      *)               log "last check: $LID_NOTE_PLAN" ;;
    esac
  fi
  exit 0
fi

# A due run that mustn't start (checkout guard or invalid config): log, notify, and on the last check
# of the day send the "run failed" note.
if [[ -n "$NOT_STARTED" ]]; then
  if (( NOT_STARTED_RC == 3 )); then
    log "check=$STATUS; guard: $GUARD; not starting the run"
  else
    log "check=$STATUS; $NOT_STARTED; not starting the run"
  fi
  SQ="'"
  NOTE="${NOT_STARTED:0:200}"
  osascript -e "display notification \"${NOTE//\"/$SQ}\" with title \"Job pipeline run not started\"" 2>/dev/null
  (( IS_LAST )) && send_failed_note "$NOT_STARTED"
  exit "$NOT_STARTED_RC"
fi

log "check=$STATUS; starting ${CMD[0]##*/} (limit: $LIMIT_TEXT) -> $LOG"
run_agent "${CMD[@]}"
RC=$?
if (( RC == 124 )); then
  log "agent stopped after the ${RUN_LIMIT_MINUTES}-minute limit; next check retries"
else
  log "agent exited $RC"
fi
# The agent can exit 0 after a failed step (it reports and stops), so "delivered" is the real success test.
if (( RC == 0 )) && [[ ! -f "$USER_HOME/new/$(date +%F)-delivered.json" ]]; then
  log "no delivered marker after the run; next check retries"
  RC=2
fi
# smtp backstop: on the last check, a run that ended without delivering (the agent couldn't start, crashed
# or hit the limit) still gets its note. If the agent already sent it, deliver.py's marker stops a second copy.
if (( RC != 0 && IS_LAST )) && [[ "$METHOD" == smtp ]]; then
  send_failed_note "the scheduled run ended without delivering the digest (exit $RC); see $LOG"
fi
if (( RC != 0 )); then
  osascript -e "display notification \"No digest delivered (exit $RC); see $LOG\" with title \"Job pipeline run failed\"" 2>/dev/null
fi
exit "$RC"
