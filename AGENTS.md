# AGENTS.md: job-pipeline

You are helping the user run a daily job search. Who they are and what they want: `user/search-profile.md`,
`user/resume.md` and the rest of `user/` (below). How it fits together: `README.md`.

## Hard rules
- Never submit applications, send messages, or contact anyone on the user's behalf.
  The only permitted send is the daily digest (or its "run failed" note) to `delivery.email_to` in
  `user/criteria.yaml`, by `delivery.method`.
- Never invent experience or metrics. Items marked [TBD] in the resume stay [TBD].
- LinkedIn scraping stays OFF unless `user/criteria.yaml` says `linkedin: true`.
- Respect rate limits in `user/criteria.yaml`; on HTTP 429 / block, stop that site for the day.
- Verify every company ATS slug against its live public endpoint before adding it to `user/companies.yaml`.
- Postings with no listed pay: flag "pay unknown", do not drop.

## Source of truth
Every per-user file lives in `user/` (or `$JOB_PIPELINE_HOME`; `src/paths.py` is the only code that builds
these paths). The engine (`src/`, `scripts/`, `docs/`) never stores personal data.
- `user/resume.md`: master resume (and any variants it defines)
- `user/search-profile.md`: who the user is, targets, level, logistics
- `user/criteria.yaml`: machine-readable search, scoring and delivery config
- `user/company-criteria.md`: what kinds of companies to add to the pool
- `user/seen_jobs.csv`: every job already surfaced (dedupe key = company|title|location, lowercased)

## Setup
No `user/criteria.yaml` yet, or the user asks to set up a search: follow `docs/onboarding.md`. It checks the
repo isn't public before writing any personal file, and it sends nothing.

## Daily run (scheduled)
Runs unattended, hourly in the run window: a scheduler (launchd, cron, systemd or Task Scheduler) ->
`scripts/run-headless.sh` -> a headless agent (`$AGENT_CMD`, default `claude -p`) with
`scripts/headless-prompt.md`, or a Claude Desktop scheduled task (setup for both: `docs/scheduled-task.md`).
1. `python src/run_daily.py --check`: `done` (today's `user/new/YYYY-MM-DD-delivered.json` exists)
   or `outside-window` (weekend, or outside `delivery.run_window`) -> stop.
   `run` or `last-check` -> continue. `invalid-config` (with the problems on the following lines) -> stop:
   `scripts/run-headless.sh` reports it, and `python src/validate_config.py` lists the problems. (The
   marker, not the shortlist .md, means done: the .md is written before delivery, so a failed send must
   still retry on the next hourly check.)
2. `python src/run_daily.py` -> `user/new/YYYY-MM-DD.json` (L1 + L2, deduped) + `-report.json`.
   Takes up to ~12 min (the JobSpy sweep paces its requests): use a 15-minute Bash timeout.
3. (Dropped 2026-12-08: the Indeed connector. Indeed is covered by the JobSpy sweep in step 2.
   Kept as a numbered step so references to steps 4-7 stay correct.)
4. Score each new job 0-100 per `docs/scoring.md` -> `user/new/YYYY-MM-DD-scores.json`
   (keys: `python src/shortlist.py keys YYYY-MM-DD`).
5. `python src/shortlist.py build YYYY-MM-DD` -> `user/shortlists/YYYY-MM-DD-job-matches.md` + `.pdf`,
   `user/new/YYYY-MM-DD-email.html`; prints the PDF's `sha256:...` attachment reference.
6. Deliver by `delivery.method` in `user/criteria.yaml` (`python src/deliver.py method` prints it).
   - Project save, only when `delivery.project_doc_name` is set: save the .md to the claude.ai Project
     under that name (`{date}` = YYYY-MM-DD). A run with no claude.ai Project tool (e.g. `claude -p`)
     skips this save and says so via `shortlist.py build --note ...`; the .md stays in `user/shortlists/`
     (and reaches GitHub in step 7 when `git.commit_daily` is true).
   - `agent-email`: email the digest to `delivery.email_to` only (`python src/deliver.py recipient`
     prints it): subject `Job matches YYYY-MM-DD`, htmlBody = the email .html, PDF attached by the
     printed `sha256:...` reference. Once the send succeeds, write `user/new/YYYY-MM-DD-delivered.json` =
     `{"message_id": ..., "sent_at": ...}`.
   - `smtp` or `local-only`: `python src/deliver.py send YYYY-MM-DD`. It sends the digest (smtp) or
     nothing (local-only) and writes the delivered marker itself. Exit 1 = not delivered: a failed step.
7. Only after delivery: `python src/dedupe.py mark user/new/YYYY-MM-DD.json`; add 3-5 newly verified
   companies to the pool (`python src/fetch_ats.py verify <ats> --name <company>`, same one-line
   format, `last_match: null`). Then `python src/commit_daily.py YYYY-MM-DD`, the only way the run
   commits: when `git.commit_daily` in `user/criteria.yaml` is true, it commits `user/seen_jobs.csv`,
   `user/companies.yaml` and `user/shortlists/YYYY-MM-DD-job-matches.md`, unsigned, as
   "Daily run YYYY-MM-DD", and pushes; when false (or unset), it commits nothing and the files stay
   changed locally. Exit 1 = the commit or push failed: leave it for the user and say so in the
   summary; the digest is already delivered, so the run isn't retried.

If any step fails: do not mark seen and do not write the delivered marker, so the next hourly check
retries. If step 1 printed `last-check` and it still fails, send the user a short note instead, by
method: `agent-email`: email it to `delivery.email_to` (subject `Job matches YYYY-MM-DD: run failed`,
with the step and error); `smtp`: `python src/deliver.py failed YYYY-MM-DD --reason "<step>: <error>"`;
`local-only`: no note. That is the only other send.

## Code conventions
- Python 3.12+ (the numpy pin in `constraints.txt` needs it; the daily run uses 3.15.2, see `.python-version`), stdlib + requirements.txt only. Small functions, type hints, no hidden network calls.
- Every fetcher returns a list of dicts in the shared schema defined in `src/schema.py`.
