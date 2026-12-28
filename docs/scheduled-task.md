# Scheduled run: daily job matches

The daily run is unattended. Something fires every hour inside the run window, and an agent follows
`AGENTS.md`. The repo is the source of truth: the run prompt (`scripts/headless-prompt.md`) points at
`AGENTS.md`, so changing the pipeline never means editing the schedule. Pick one trigger below, and
never run two at once: they race.

## How a run works (any tool)
None of this depends on the scheduler or the agent:
- **Hourly check.** Every firing starts with `python src/run_daily.py --check`, which is cheap and needs
  no agent. It prints one status:
  - `run`: a run is due;
  - `last-check`: a run is due, and this is the last check of the day;
  - `done`: today's delivered marker exists;
  - `outside-window`: a weekend, or outside the window;
  - `invalid-config`: `user/criteria.yaml` has problems, listed on the following lines.
- **Run window.** `delivery.run_window` in `user/criteria.yaml` gives the time zone, the first and last
  hour, and weekdays only or not. `--check` enforces it, whatever the scheduler fires. So a firing at a
  wrong hour, or one launchd replays after the Mac sleeps, stops at the check.
- **Delivered marker.** `user/new/YYYY-MM-DD-delivered.json` means "done for today", and only it. The
  shortlist .md is written before delivery, so a failed send leaves no marker and the next hourly
  check retries. The last check of the day sends a "run failed" note instead (by `delivery.method`).

## Trigger 1: a scheduler + `scripts/run-headless.sh` (recommended)
The scheduler is launchd (macOS), cron (macOS or Linux), a systemd timer (Linux) or Task Scheduler
(Windows, with the pipeline in WSL2). Each has a section below.

The scheduler fires `scripts/run-headless.sh` hourly. The script runs `--check` in the shell, so `done`
and `outside-window` firings never start an agent. When a run is due, it starts the headless agent with
the prompt and adds what a bare scheduled task doesn't have:
- a lock, so one run at a time;
- a time limit, so a hung run can't block the later checks;
- the checkout guard ("Working on the pipeline" below);
- the "run failed" note, even when the run can't start;
- a log line per firing and a macOS notification when a run fails.

### The agent: `AGENT_CMD`
`AGENT_CMD` is the agent's command, as words separated by spaces. It defaults to `claude -p`.
- **Claude Code** (`claude …`): the runner adds the prompt and this repo's unattended options: the
  permission allowlist `scripts/headless-settings.json`, no permission prompts, plain text output.
  Anything the allowlist doesn't name is denied, never prompted. Extra flags go in `AGENT_CMD`, e.g.
  `AGENT_CMD="claude -p --model sonnet"`.
- **Any other agent:** the runner adds only the prompt, as the last argument, so the agent brings its
  own sandbox and approval flags. Codex, for example:
  ```bash
  AGENT_CMD="codex exec --sandbox workspace-write --config sandbox_workspace_write.network_access=true"
  ```
  Codex reads `AGENTS.md` itself. Its `workspace-write` sandbox blocks the network unless you turn it on,
  and the run needs the job boards. It also keeps `.git` read-only, so the run's `git pull` and the daily
  commit fail there: keep `git.commit_daily: false` and update the repo yourself. Use
  `delivery.method: smtp` or `local-only`, because `agent-email` relies on Claude's Gmail connector.
  The Codex command is untested here.

### launchd (macOS)
```bash
.venv/bin/python scripts/install-launchd.py              # install or reinstall (after changing run_window)
.venv/bin/python scripts/install-launchd.py --print      # print the plist it would install; changes nothing
.venv/bin/python scripts/install-launchd.py --uninstall  # stop and remove (do this before changing launchd_label)
AGENT_CMD="codex exec ..." .venv/bin/python scripts/install-launchd.py   # install with another agent
launchctl print gui/$(id -u)/<label>       # is it loaded? last exit code (<label> = delivery.launchd_label)
launchctl kickstart gui/$(id -u)/<label>   # fire once now (still subject to --check)
```
The installer writes `~/Library/LaunchAgents/<label>.plist` from `delivery.run_window` (one entry per
weekday × hour at :05, so 40 entries for Mon–Fri 7–14) and loads it. `<label>` is
`delivery.launchd_label` (default `local.job-pipeline`). The plist is built for this machine from the
repo's own path, and is never committed. If `AGENT_CMD`, `RUN_LIMIT_MINUTES`, `LOG_KEEP_DAYS` or
`SKIP_IF_LID_CLOSED` is set when you run the installer, it is written into the plist; re-run without them
to go back to the defaults.

launchd uses the Mac's clock, and the installer warns if that isn't the window's time zone. If the Mac
sleeps through firings, launchd runs once on wake; a wake outside the window stops at the check.

**Keep the lid open during the run window.** With the lid closed and no external display, a Mac sleeps and
wakes only for a few seconds at a time, and launchd fires the check during one of those wakes. A run started
then freezes when the Mac sleeps again: the agent's command timeout runs out in clock time and nothing is
delivered. So `run-headless.sh` skips a due run while the lid is closed (`scripts/lid-guard.sh`): it logs
`check=run; lid closed (the Mac sleeps); skipping (next check retries)`, and the next hourly check after you
open the lid runs as usual. On the last check of the day, smtp still sends the "run failed" note; agent-email
can't. If you run the Mac closed on an external display, it doesn't sleep: install with
`SKIP_IF_LID_CLOSED=0` to run anyway. A Mac with no lid, Linux and WSL are never skipped.

### Matching the run window (cron, systemd, Task Scheduler)
Only the launchd installer reads `delivery.run_window`. With cron, a systemd timer or Task Scheduler you
type the hours yourself, and nothing warns you when they drift from the window:
- **Cover the window's last hour, in the window's time zone.** `--check` answers `last-check` only for a
  firing in `last_hour` in the window's `timezone` (default `America/New_York`), and only that firing
  sends the "run failed" note. If no firing lands there, a day whose run fails sends nothing.
- **Use the scheduler's clock.** The examples below fire Mon–Fri 7:05–14:05 in the machine's local time,
  which matches the default window only on a machine set to New York time. Elsewhere, shift the hours:
  on a machine in UTC, for example, the default window is 12:05–19:05 in winter and 11:05–18:05 in summer,
  so cover 11:05–19:05.
- **Edit the schedule whenever you change `run_window`.** Extra firings are harmless (outside the window
  they stop at the check), so err on the side of a wider schedule.

### cron (macOS or Linux)
One line, in the machine's local time (match the hours to your window: "Matching the run window" above).
For Mon–Fri 7:05–14:05 (`crontab -e`; create `user/logs/` first):
```
5 7-14 * * 1-5 /bin/bash /path/to/job-pipeline/scripts/run-headless.sh >>/path/to/job-pipeline/user/logs/cron.log 2>&1
```
For another agent, add an `AGENT_CMD=...` line above it. The runner sets its own `PATH` and `cd`s to the
repo, so cron's bare environment is enough. Unlike launchd, cron skips firings while the machine sleeps:
on a Linux laptop, use the systemd timer below. Linux gets no notifications (they use macOS's
`osascript`), so check `user/logs/runs.log`. Untested here.

### systemd timer (Linux)
Unlike cron, a systemd timer with `Persistent=true` runs a missed firing once when the machine wakes, as
launchd does; a catch-up outside the window stops at the check. Put two files in
`~/.config/systemd/user/`, for Mon–Fri 7:05–14:05 in the machine's local time (match the hours to your
window: "Matching the run window" above).

`job-pipeline.service`:
```ini
[Unit]
Description=job-pipeline hourly check

[Service]
Type=oneshot
ExecStart=/bin/bash /path/to/job-pipeline/scripts/run-headless.sh
```
`job-pipeline.timer`:
```ini
[Unit]
Description=job-pipeline hourly check, in the run window

[Timer]
OnCalendar=Mon..Fri *-*-* 07..14:05:00
Persistent=true

[Install]
WantedBy=timers.target
```
Then:
```bash
systemd-analyze calendar 'Mon..Fri *-*-* 07..14:05:00'   # check the schedule; prints the next firing
systemctl --user daemon-reload
systemctl --user enable --now job-pipeline.timer
systemctl --user list-timers job-pipeline.timer          # last and next firing
journalctl --user -u job-pipeline                        # what the runner printed
loginctl enable-linger "$USER"   # only on a machine nobody logs in to, such as a server
```
For another agent, add `Environment="AGENT_CMD=..."` under `[Service]`. A user timer runs only while you
have a login session, unless lingering is on (the last command). Untested here.

### Windows (WSL2 + Task Scheduler)
The pipeline runs inside WSL2, Windows' built-in Linux, exactly as on Linux; Task Scheduler fires it.
Native Windows isn't supported: the runner is a bash script, and the run prompt and Claude's allowlist
(`scripts/headless-settings.json`) name `.venv/bin/python`, which a Windows venv doesn't have.
1. In your WSL distribution (Ubuntu below), install git, the Python in `.python-version` and your agent
   CLI, and sign the agent in there ([`install.md`](install.md#linux-and-windows-wsl2)). An agent CLI
   installed on the Windows side isn't used.
2. Clone your copy into the Linux file system (`~/job-pipeline`), not under `/mnt/c`, and follow the
   README's Quick start from step 2, in WSL.
3. Schedule it from Windows, in PowerShell. This registers one weekly trigger per hour, Mon–Fri
   7:05–14:05 in Windows' local time, as the launchd installer does. `7..14` are the hours: match them to
   your window ("Matching the run window" above). Replace `Ubuntu` with your distribution's name from
   `wsl -l -v`, and `you` with your WSL user name:
   ```powershell
   $days     = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'
   $triggers = 7..14 | ForEach-Object {
     New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At ([datetime]::Today.AddHours($_).AddMinutes(5))
   }
   $action    = New-ScheduledTaskAction -Execute 'wsl.exe' `
                  -Argument '-d Ubuntu -- /bin/bash /home/you/job-pipeline/scripts/run-headless.sh'
   $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive
   $settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable
   Register-ScheduledTask -TaskName 'job-pipeline' -Action $action -Trigger $triggers `
     -Principal $principal -Settings $settings
   ```
   `-LogonType Interactive` runs it only while you're logged in to Windows, as "Needs" below asks.
   `-StartWhenAvailable` runs a firing missed while the PC slept once it's available again, as launchd
   does. (`schtasks` can't express this schedule: its repeat options, `/du` and `/et`, are documented
   only for minute and hourly schedules.)

Use Task Scheduler rather than cron inside WSL: WSL stops when idle, and cron there fires only while it's
running. Each firing starts WSL for the check and the run. Logs are in WSL, under `user/logs/`. Untested
here.

### By hand
```bash
scripts/run-headless.sh --dry-run    # show status, guard, command and prompt; starts no agent
scripts/run-headless.sh --no-limit   # run now (if due) with no time limit
```

## Trigger 2: a Claude Desktop scheduled task
Claude Desktop can run a prompt on a schedule. Make an **Hourly** task that works in the repo's folder,
with this prompt:

> In the job-pipeline repo, run `.venv/bin/python src/run_daily.py --check`. If it prints `done`,
> `outside-window` or `invalid-config`, stop. Otherwise follow `scripts/headless-prompt.md` from its
> step 2, reading `{{STATUS}}` as what the check printed and `{{EMAIL_TO}}` as what
> `.venv/bin/python src/deliver.py recipient` prints.

It gets the hourly check, window and marker, but none of the runner's extras: no lock, no time limit, no
checkout guard, and no "run failed" note when the run can't start.

**Check first that the task can reach your machine's tools and the network.** In this instance
(2026-11-19), the scheduled task ran in a sandboxed Linux VM: it couldn't use the Mac's `.venv` or reach
the Greenhouse/Lever/Ashby APIs, PyPI or GitHub, so the run failed, and the run moved to launchd. That
task is disabled, not deleted.

## Pieces
| File | Role |
|---|---|
| `scripts/run-headless.sh` | Trigger 1's entry point: `--check` -> stop on `done`/`outside-window`; lock; the agent (`AGENT_CMD`) with the prompt, stopped after `RUN_LIMIT_MINUTES` (default 50; `scripts/run-with-limit.sh`) so a hang can't block later checks (`--no-limit` or `RUN_LIMIT_MINUTES=0` turns it off for one manual run); log; macOS notification if the agent fails, times out, or no delivered marker appears. Each firing first drops logs older than `LOG_KEEP_DAYS` (default 7; `src/prune_logs.py`), and a due run is skipped while a Mac's lid is closed (see "launchd") |
| `scripts/lid-guard.sh` | `lid_guard`, run by `run-headless.sh` after `--check`: a due run doesn't start while a Mac's lid is closed (`SKIP_IF_LID_CLOSED=0` turns it off) |
| `src/prune_logs.py` | Keeps `user/logs/` to the last `LOG_KEEP_DAYS` days: deletes older per-run logs and trims older lines from `runs.log`, `launchd.log` and `cron.log` (`--dry-run` shows what would go) |
| `scripts/agent-command.sh` | Builds the agent's command from `AGENT_CMD` (see "The agent" above) |
| `scripts/install-launchd.py` | Writes and loads the launchd plist (see "launchd") |
| `scripts/checkout-guard.sh` | `checkout_guard`, run by `run-headless.sh` after `--check`: the run starts only if this folder is on `main` with no uncommitted code changes (see "Working on the pipeline") |
| `scripts/headless-prompt.md` | The run prompt (`{{STATUS}}` = `run` or `last-check`, `{{EMAIL_TO}}` = `delivery.email_to`) |
| `src/validate_config.py` | Run by `--check` before anything else. Problems in `user/criteria.yaml` stop a due run (status `invalid-config`, exit 4); problems in `user/companies.yaml` are only warnings (the run edits that file itself), shown in the digest's run notes. Run it by hand after editing either file |
| `scripts/headless-not-started-prompt.md` | Used only with `delivery.method: agent-email`, when the last check of the day can't start the run (invalid config or the checkout guard): the agent sends the "run failed" note and nothing else |
| `src/deliver.py` | Delivery by `delivery.method` (see "Delivery" below): `send` for smtp / local-only, `failed` for the smtp "run failed" note, `method` for the runner |
| `src/commit_daily.py` | The run's only commit (AGENTS.md step 7), when `git.commit_daily` is true (see "Daily commit") |
| `scripts/headless-settings.json` | Claude's permission allowlist for unattended runs (`dontAsk`: anything not listed is denied, never prompted). No `git add`/`commit`/`push`: the run commits only through `src/commit_daily.py`. Gmail: `send_message`, plus read-only `search_threads` to check Sent after a send error |

## Needs
- The machine awake and logged in. Claude Desktop does **not** need to be open for Trigger 1.
- Your agent CLI installed and signed in: the one in `AGENT_CMD`, or `claude` when that isn't set. The
  runner looks for it only in `~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin` and the system
  folders; if yours is elsewhere, put its full path in `AGENT_CMD`
  ([Can the scheduler find it?](install.md#can-the-scheduler-find-it)). With `delivery.method:
  agent-email`, Claude must be logged in to the claude.ai account that has the Gmail connector.
- With `delivery.method: smtp`: a `.env` at the repo root with the SMTP settings (`.env.example`).
- The repo's `.venv`, built with the Python in `.python-version` and
  `pip install -r requirements.txt -c constraints.txt`. With `git.commit_daily: true`, git push
  credentials too. Daily commits are unsigned by design.

## Delivery
`delivery.method` in `user/criteria.yaml` says how the digest goes out. The recipient is always
`delivery.email_to` alone, and "done for today" is always the delivered marker.

| Method | Digest | "Run failed" note (last check) |
|---|---|---|
| `agent-email` | The agent sends it with Claude's Gmail connector (AGENTS.md step 6) and writes the marker | The agent sends it; if the run can't start, the runner starts the agent only for the note |
| `smtp` | `src/deliver.py send` sends it with `smtplib` (settings in `.env`) and writes the marker | `src/deliver.py failed`, run by the agent or by the runner itself, at most once a day; needs no agent, so it still goes out if the agent's sign-in has lapsed |
| `local-only` | Nothing is sent: `src/deliver.py send` writes the marker; read the digest in `user/shortlists/` | None; the macOS notification is all |

A failed `smtp` send writes no marker, so the next hourly check retries. Its error names the exception
class and SMTP code only, never the password. `python src/validate_config.py` checks the method, and for
`smtp` that the `.env` keys are present.

A claude.ai Project save (AGENTS.md step 6, only when `delivery.project_doc_name` is set) needs a
Project tool, which `claude -p` doesn't have. Runs without one skip it and add a run note to the digest.
The .md stays in `user/shortlists/`, so add it to your Project by hand if you want it there.

## Daily commit
`git.commit_daily` in `user/criteria.yaml` decides whether the run commits. After delivery, AGENTS.md
step 7 marks the jobs seen and grows the company pool, then runs `python src/commit_daily.py YYYY-MM-DD`:
- `true`: commits `user/seen_jobs.csv`, `user/companies.yaml` and the day's shortlist .md, unsigned, as
  `Daily run YYYY-MM-DD`, and pushes. Only those three files, even if something else is staged. If the
  push fails, the commit is left for you; the digest has already gone out, so the run isn't retried.
- `false`, or left out (the template default): no commit. The three files stay changed in your working
  tree, and the checkout guard ignores them. Commit or back them up yourself if you want history.

The default is off because a daily push to a public fork would publish your resume and seen jobs. Turn it
on only for a private repo.

## Working on the pipeline
The scheduler runs whatever this folder has checked out. Don't switch branches or leave edits here. Work
in a git worktree, a second folder on its own branch that shares this repo:
```bash
git worktree add ../job-pipeline-dev -b <branch> origin/main   # then work, commit and push from there
git worktree remove ../job-pipeline-dev                         # after the PR is merged
```
Merge after that day's digest has gone out. The run's own `git pull` picks the change up, but the runner
and prompt are read before that pull, so pull this folder right after a merge that touches `scripts/`.

The guard (`scripts/checkout-guard.sh`) enforces this. It stops the run, with exit code 3, a `guard:` line
in `user/logs/runs.log` and a macOS notification, when:
- this folder is on another branch, or on a detached HEAD;
- a tracked file has uncommitted changes (staged or not), **except** the files the run writes itself
  (`RUN_OWNED_PATHS`: `user/companies.yaml`, `user/seen_jobs.csv`, `user/shortlists/`, `user/new/`,
  `user/logs/`). `run_daily.py` writes `last_match` into `companies.yaml` early, so a run that fails halfway
  leaves it edited; counting it would block every retry that day. With `git.commit_daily: false` these
  files stay changed for good. Files you edit by hand (`user/resume.md`, `user/search-profile.md`,
  `user/criteria.yaml`, `user/company-criteria.md`) **do** count: the run never commits them, so commit
  your edits. The one exception is the session log, `user/log.md` (`NOTES_PATHS`): no code reads it and
  it is edited often, so an uncommitted log edit doesn't stop the run.

Untracked files never count. On the last check of the day, a stopped run still sends the "run failed"
note. Exit codes: 1 = `--check` failed unexpectedly, 2 = no delivered marker, 3 = guard, 4 = invalid
config (`python src/validate_config.py` lists the problems), 124 = time limit. A run skipped because the lid
is closed, or because the previous run is still going, exits 0.

## Checking on it
- One line per firing: `user/logs/runs.log`. Full agent output per run: `user/logs/YYYY-MM-DD-HHMM.log`.
  launchd errors: `user/logs/launchd.log`. Only the last 7 days are kept (`LOG_KEEP_DAYS`; 0 keeps
  everything); `.venv/bin/python src/prune_logs.py --dry-run` shows what the next firing would drop.
- Delivered today? `ls user/new/$(date +%F)-delivered.json`
- What it sent: your inbox, subject `Job matches YYYY-MM-DD`.
- What it committed (only with `git.commit_daily: true`): `git log --oneline -3` shows
  `Daily run YYYY-MM-DD` (unsigned by design).
- Board failures or blocks: `user/new/YYYY-MM-DD-report.json`, also listed under "Run notes" in the digest.
