# Sourced by run-headless.sh (and tests/test_run_headless.py). Run from the repo root.
#
#   checkout_guard     # prints why the checkout isn't safe to run and returns 1; silent, returns 0 if safe
#
# The scheduler (launchd, cron, systemd or Task Scheduler) runs the daily job in whatever this folder has checked out. Work on the pipeline happens in a
# git worktree (docs/scheduled-task.md), so this folder should always be on `main` with no uncommitted
# code changes. The guard stops the run when it isn't, instead of shipping a half-made branch or edit.

# Files the daily run itself writes in user/ (src/paths.py) before its own commit (AGENTS.md step 7;
# run_daily.py writes `last_match` into user/companies.yaml in step 2). They are expected to be modified
# after a failed run, and counting them would block every retry that day. With `git.commit_daily: false`
# (src/commit_daily.py) the run never commits them, so they stay modified for good. Files you edit by hand
# (resume.md, search-profile.md, criteria.yaml, company-criteria.md) still count: the run never commits
# them, so an uncommitted edit would go unbacked-up and could block its `git pull`.
# Assumes the default user/ (with $JOB_PIPELINE_HOME outside the repo, these paths don't exist here).
# The only place this list is defined.
RUN_OWNED_PATHS=(user/companies.yaml user/seen_jobs.csv user/shortlists user/new user/logs)

# Notes no code reads: the working-session log (user/log.md). Edited by hand and by interactive sessions,
# so an uncommitted edit is routine and must not cost a day's digest. The run never commits it, and a
# `git pull` it blocks only leaves the run on the local copy (headless-prompt.md step 2).
NOTES_PATHS=(user/log.md)

checkout_guard() {
  local branch status err p
  local -a spec=(.)
  branch="$(git symbolic-ref --short -q HEAD)" || branch="(detached HEAD)"
  if [[ "$branch" != main ]]; then
    echo "wrong branch: $branch"
    return 1
  fi
  for p in "${RUN_OWNED_PATHS[@]}" "${NOTES_PATHS[@]}"; do spec+=(":(exclude)$p"); done
  if ! status="$(git status --porcelain --untracked-files=no -- "${spec[@]}" 2>&1)"; then
    err="${status//$'\n'/ }"
    echo "git status failed: $err"
    return 1
  fi
  if [[ -n "$status" ]]; then
    # Porcelain lines are "XY path"; list the paths.
    echo "uncommitted changes: $(cut -c4- <<<"$status" | paste -sd ',' - | sed 's/,/, /g')"
    return 1
  fi
  return 0
}
