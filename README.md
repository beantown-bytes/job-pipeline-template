# job-pipeline

A daily job search that runs on your own computer. Every weekday it fetches new postings from company job
boards and from Indeed, and drops the jobs you've already seen. Your AI agent then scores each new job against
your resume and criteria, and you get a ranked shortlist (Markdown and PDF, emailed if you like). It never
applies, messages or contacts anyone: you do the applying.

> [!WARNING]
> **Keep your copy private.** `user/` holds your resume, your pay floor and every job you've seen, and the
> daily run can commit them. On GitHub, a fork of a public repo is always public, so don't fork this repo to
> run your search. Make a private copy with **Use this template** ([Quick start](#quick-start), step 1).

## What it does
Each weekday, in a time window you choose:
1. **Fetch** new postings from the company boards in your pool and from a broad Indeed sweep
   ([Sources](#sources)).
2. **Filter and dedupe**: keep titles matching your keywords, in your area or remote in the US, recent
   enough, and not already seen.
3. **Score**: the agent scores each job from 0 to 100 against your resume and criteria, on six dimensions:
   title, skills, seniority, location, pay and company ([`docs/scoring.md`](docs/scoring.md)).
4. **Shortlist**: the best jobs above your minimum score, each with a one-line reason. Everything else is
   listed under "Not shortlisted", with why.
5. **Deliver** by email, or keep it on your computer ([Delivery](#delivery)). Then add a few newly verified
   companies to your pool.

It works for any kind of role, not only software. It is **US only** for now: locations, states and pay (USD)
assume the US ([`docs/decisions/template.md`](docs/decisions/template.md)).

## Requirements
- macOS, Linux (untested), or Windows with the pipeline inside WSL2 (untested). Native Windows isn't
  supported
- Python 3.12 or later (3.15 recommended: `.python-version` names the version it's tested on). A Mac's
  built-in `python3` is too old
- git, and a GitHub account for your private copy. The GitHub CLI (`gh`) is the easiest way to give git your
  GitHub sign-in, which cloning a private repo needs
- An LLM agent CLI of your choice that can run without a person at the keyboard, follow
  [`AGENTS.md`](AGENTS.md), and run commands and edit files in this folder. Install it the way its own site
  says; the scheduled runner starts it through `AGENT_CMD`. It sets you up and scores every run, so each
  weekday run uses your agent's plan or credits.
- Node.js and npm only if your agent CLI installs with npm. The pipeline itself doesn't use them

Step-by-step installs for each system, and checks that everything works: [`docs/install.md`](docs/install.md).

## Quick start
Install the tools in [Requirements](#requirements) first: [`docs/install.md`](docs/install.md) walks
through each one.
1. **Make your private copy.** Open https://github.com/beantown-bytes/job-pipeline-template, choose
   **Use this template** → **Create a new repository**, and set the visibility to **Private**.
2. **Clone it and install** (replace `YOUR-ACCOUNT/YOUR-REPO` with your copy's name). Git needs your
   GitHub sign-in to clone a private repo ([`docs/install.md`](docs/install.md#sign-git-in-to-github)):
   ```bash
   git clone https://github.com/YOUR-ACCOUNT/YOUR-REPO.git
   cd YOUR-REPO
   python3.15 -m venv .venv      # or another Python 3.12+; not a Mac's built-in python3, which is too old
   .venv/bin/pip install -r requirements.txt -c constraints.txt
   ```
3. **Onboard.** Open your agent in this folder (for example, run `claude`) and say *"Set up my job search."*
   It follows [`docs/onboarding.md`](docs/onboarding.md):
   - it checks your copy isn't public;
   - it drafts `user/resume.md` from your resume, and marks missing numbers [TBD] rather than inventing them;
   - it interviews you about titles, level, location, pay and deal-breakers;
   - it picks 15-30 companies and checks each one's job board;
   - it does a dry run that sends nothing, then tunes the results with you.
4. **Choose delivery and a schedule** ([Delivery](#delivery), [Scheduling](#scheduling)).

## Your files: `user/`
Everything about your search lives in `user/`. The rest of the repo is the engine, and never stores personal
data.

| File | What it holds |
| --- | --- |
| `resume.md` | Your master resume (and any variants) |
| `search-profile.md` | Who you are and what you're looking for, in words |
| `criteria.yaml` | Your search, scoring and delivery settings. Check it with `src/validate_config.py` |
| `company-criteria.md` | What kinds of companies belong in your pool |
| `companies.yaml` | Your company pool: one verified job board per line |
| `seen_jobs.csv` | Every job already shown to you, so it isn't shown again |
| `shortlists/`, `new/`, `logs/` | Daily shortlists, each day's fetched jobs and scores, and run logs |

Onboarding creates these from the examples in [`templates/`](templates/). To keep them outside the repo, set
`JOB_PIPELINE_HOME` to another folder.

## Sources
- **Company boards (the main source).** The public job APIs of Greenhouse, Lever and Ashby, for the companies
  in `user/companies.yaml`. They need no login and no scraping. Every board is checked against its live API
  before it's added, and each run adds 3-5 companies. Companies on these boards lean toward tech, so in other
  fields the broad sweep matters more.
- **Broad sweep.** [python-jobspy](https://github.com/speedyapply/JobSpy), searching **Indeed only** by
  default. ZipRecruiter, Glassdoor and Google are supported (`sources.jobspy.sites`), but they often block
  automated searches with 403 errors. When a source returns nothing, the digest says so at the top.
- **LinkedIn** is off unless you set `sources.jobspy.linkedin: true`.

## Scraping and rate limits
The broad sweep reads job boards' public search pages. Respect each site's terms of service: you're
responsible for how you use it. The limits in `user/criteria.yaml` keep the load low:
- `sources.jobspy.max_requests_per_site`, `jitter_seconds` and `time_budget_seconds` cap and pace the sweep;
- `sources.ats_feeds.pause_seconds` paces the company boards;
- a 403 or 429 answer stops that site for the rest of the day.

## Delivery
`delivery.method` in `user/criteria.yaml` sets how the digest goes out. It only ever goes to
`delivery.email_to`.

| Method | What happens |
| --- | --- |
| `local-only` | Nothing is sent; read the digest in `user/shortlists/` (the onboarding default) |
| `smtp` | `src/deliver.py` emails it, using an app password you put in `.env` (see `.env.example`) |
| `agent-email` | Your agent's email connector sends it (Claude with the Gmail connector) |

Details, including the "run failed" note: [`docs/scheduled-task.md`](docs/scheduled-task.md#delivery).

## Scheduling
A scheduler fires every hour inside `delivery.run_window`. Each firing starts with a quick check
(`src/run_daily.py --check`), so only one run a day does any work, and a failed run retries on the next hour.
Pick one trigger:
- **launchd** (macOS, recommended): `.venv/bin/python scripts/install-launchd.py` installs it from your run
  window.
- **cron** (macOS or Linux): one line that runs `scripts/run-headless.sh`.
- **A systemd timer** (Linux): like cron, but it catches up on a firing missed while the machine slept.
- **Task Scheduler** (Windows): runs `scripts/run-headless.sh` inside WSL2, where the pipeline lives.
- **A Claude Desktop scheduled task**: check first that it can reach your computer's files and the network.

The agent command is `claude -p` unless you set `AGENT_CMD` (for example, to a `codex exec` command).
`git.commit_daily: true` makes each run commit and push your seen jobs, pool and shortlist. Leave it false
unless your copy is private. All the details are in [`docs/scheduled-task.md`](docs/scheduled-task.md).

## Everyday commands
```bash
.venv/bin/python src/validate_config.py           # check user/criteria.yaml and companies.yaml after editing
.venv/bin/python src/run_daily.py --check         # would a run start now? run, done, outside-window, ...
.venv/bin/python src/fetch_ats.py verify greenhouse:gusto --name Gusto   # check a board before adding it
.venv/bin/python src/onboard.py repo              # is it safe to keep personal files in this copy?
.venv/bin/python -m unittest discover -s tests    # the offline tests
```

## How it's built
- [`AGENTS.md`](AGENTS.md): the rules every agent follows, and the daily run step by step. `CLAUDE.md`
  imports it.
- [`docs/`](docs/): [installing the tools](docs/install.md), the [scoring rubric](docs/scoring.md),
  [scheduling and delivery](docs/scheduled-task.md), [onboarding](docs/onboarding.md) and the
  [template's ground rules](docs/decisions/template.md).
- `src/`: fetching, filtering, deduping, validation, the shortlist and PDF, and delivery.
- `scripts/`: the scheduled runner and the launchd installer.
- `templates/`: example files for a fictional user. `tests/`: unit tests, which need no network.

## Contributing
Fixes are welcome. To send one back, fork this template repo (a fork has no `user/` data; don't run your own
search in it), make the change on a branch, run the tests, and open a pull request.

## License
MIT: see [`LICENSE`](LICENSE).
