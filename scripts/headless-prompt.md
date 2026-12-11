You are running the daily job-search pipeline for the user, unattended (a scheduler starts a headless
agent; see docs/scheduled-task.md). No one is watching: never wait for input.

1. You are in the repo root. The hourly check (`.venv/bin/python src/run_daily.py --check`)
   already printed `{{STATUS}}`. Do not re-run it. `last-check` means this is the last check of the day.
   Run every command from the repo root exactly as written (relative paths, no `cd ... &&` prefix,
   no pipes or chaining): the permission allowlist matches commands literally.
   Write files with the Write tool (e.g. user/new/YYYY-MM-DD-scores.json), not shell redirects.
2. Run `git pull --ff-only`. If the pull fails, continue with the local copy and add
   `--note "git pull failed: <error>"` to the step 5 build command.
3. Read AGENTS.md and follow its "Hard rules" and "Daily run (scheduled)" steps exactly, in order,
   starting at step 2 (step 1 is done above). Use .venv/bin/python for every Python command.
   Score with docs/scoring.md. `src/run_daily.py` can take up to 12 minutes (the JobSpy sweep paces
   its requests): run it with a 15-minute (900000 ms) timeout and wait for it; do not start it twice.
   - If you have no claude.ai Project tool and `delivery.project_doc_name` is set, skip the Project
     save in step 6 and build with
     `--note "Project doc not saved (headless run); the .md is in user/shortlists/"`.
     Delivery, the delivered marker, mark-seen, pool growth and the step 7 commit all still happen.
   - Step 7's commit: run `.venv/bin/python src/commit_daily.py YYYY-MM-DD`. It commits and pushes only
     when `git.commit_daily` is true, and prints what it did.
4. Hard limits for this run:
   - Send at most one email, to {{EMAIL_TO}} only: the digest, or (only when the check
     printed `last-check`) the "run failed" note. Never email or message anyone else.
   - Never apply to jobs or contact companies. Never invent pay or experience.
   - Commit only through `src/commit_daily.py` (AGENTS.md step 7). Never run `git add`, `git commit`
     or `git push` yourself.
   - `agent-email` (Gmail connector): if a send errors (timeout, connection reset), check before
     retrying: search Gmail with `in:sent subject:"Job matches YYYY-MM-DD" newer_than:1d`. If it is
     there, use that message id as sent. If not, retry the send once. Never send if a copy is already
     in Sent.
   - `smtp` / `local-only`: deliver only with `.venv/bin/python src/deliver.py send YYYY-MM-DD` (and
     `failed YYYY-MM-DD --reason "..."` for the note). Don't retry a failed `deliver.py` yourself: the
     next hourly check retries.
   - If a tool is denied, do not look for a workaround: treat it as a failed step.
5. End with a 3-line summary: jobs fetched/new/shortlisted, email message id (or why none), and the
   commit hash (or what `commit_daily.py` printed instead).
