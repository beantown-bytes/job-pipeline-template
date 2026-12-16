# Onboarding: set up a new job search

A prompt for any agent (Claude, Codex, Cursor, ...). Follow it when the user asks to set up their search, or
when a command says "run onboarding first". Work through the steps in order, with the user. It takes them from
a resume to a first shortlist, and it ends before anything is scheduled or sent.

The user's files go in the user directory: `user/`, or `$JOB_PIPELINE_HOME` when that is set
(`python src/paths.py home` prints it). Below, `user/` means that directory.

## Rules for the whole flow
- Never send email, apply, or contact anyone. Don't run `src/deliver.py`, `src/dedupe.py mark` or
  `src/commit_daily.py`: onboarding sends, marks and commits nothing.
- Never invent experience, titles, dates, tools or numbers. A number the user hasn't given is [TBD], and it
  stays [TBD] until they give it.
- The resume stays on this machine. Web searches (for companies, step 7) use only the field, the location and
  industries, never resume text, the user's name or their employer.
- Write no personal file until step 2 passes.
- Ask before changing any file that was already there (step 3).
- LinkedIn stays off (`sources.jobspy.linkedin: false`).
- Show the user each file you write, and change it when they ask.

## 1. Tools and Python
Check the tools first:
```bash
git --version
python3.15 --version                                       # if it's missing: python3 --version
```
git must be there, and one of the two must print Python 3.12 or later: the numpy pinned in `constraints.txt`
won't install on anything older, and a Mac's built-in `python3` is 3.9. If git or a new enough Python is
missing, stop and walk the user through `docs/install.md`.

If `.venv/` is missing, build it with that Python:
```bash
python3.15 -m venv .venv                                   # or the python3 above, if it's 3.12+
.venv/bin/pip install -r requirements.txt -c constraints.txt
```
If `.venv/` is already there, `.venv/bin/python --version` must be 3.12 or later. If it isn't, tell the user
and, if they agree, delete `.venv/` and build it again as above.

Run every command below with `.venv/bin/python`, or after `source .venv/bin/activate`.

## 2. Check where this copy lives
```bash
python src/onboard.py repo
```
GitHub forks of a public repo are always public. A resume committed to a fork of the template is published,
along with the pay floor and every job the user has seen.
- **Exit 0** (`not-public`, or `outside-repo` when `$JOB_PIPELINE_HOME` is outside the repo): go on.
- **Exit 1** (`public`): stop here and write nothing. Tell the user why, and how to start over:
  1. Open https://github.com/beantown-bytes/job-pipeline-template, choose **Use this template** →
     **Create a new repository**, and set its visibility to **Private**.
  2. Clone the new repo and start onboarding there.
  3. If this public copy is a fork with personal files already pushed, delete it (**Settings** → **Danger
     Zone** → **Delete this repository**): pushed files stay in its history.

  A plain clone of the template can stay on this computer instead: `git remote remove origin`, then run this
  step again (it then asks, as below).
- **Exit 3** (`no-remote` or `unknown`): the check couldn't tell. Ask the user to confirm that the repo is
  private, or will stay on this computer, before going on. If they can't, stop.

## 3. Copy the examples
```bash
python src/onboard.py init
```
It copies `templates/` into `user/` under the real names (`criteria.example.yaml` becomes `criteria.yaml`)
and never overwrites a file. Exit 3 means some files were already there (the `exists` lines): ask the user,
file by file, whether to keep each one or start it over, and change only the ones they name. Keep
`seen_jobs.csv` unless they ask: it is what stops old jobs from coming back.

The copies describe a fictional product marketing manager in Austin (Jordan Rivera). Steps 4-7 replace every
example value and delete each file's `EXAMPLE ONLY` note, so nothing of Jordan's is left. Step 8 warns about any
file that still has the note.

## 4. Resume: `user/resume.md`
Ask for the resume: a file path (PDF, Word, text) or pasted text. Draft `user/resume.md` in the shape of
`templates/resume.example.md`, without its EXAMPLE note.
- Keep what the resume says: titles, employers, dates, tools, results.
- A result with no number gets [TBD] where the number goes ("cut ramp-up time by [TBD]%"). At the end, ask
  for all the missing numbers in one list. Whatever the user can't supply stays [TBD].
- Mark new wording (a summary, a variant) "(proposed)", and build it only from facts in the resume.

Show the draft and apply the user's edits.

## 5. Interview
Ask in small groups. Propose answers from the resume, so the user mostly confirms. Cover:
- **Roles:** target titles, best first; stretch titles; the field ("product marketing", "nursing",
  "software engineering"); their level now and the next step up; levels that are too big a step for now
  (Director, VP: kept off the shortlist); whether they're open to managing people.
- **Skills:** the main work they already do (primary), solid but secondary, adjacent. Also work they'd rather
  avoid: it is scored low but still listed.
- **Location:** home state; the towns within commuting distance; the name postings use for the metro
  ("Greater Austin"); hybrid, onsite, remote US; their time zone.
- **Pay:** the floor (a job whose listed range tops out below it is left off the shortlist) and the target.
- **Deal-breakers:** kinds of work they'd never take (`excluded_role_types`); title words that always rule a
  job out (`exclude_title_terms`: intern, junior, ...); employers to leave out, starting with the current one.
- **Companies:** what makes a company a good fit, favored industries, any companies to include or skip.
- **Email:** where the digest should go later. Nothing is sent during onboarding (`local-only`).

## 6. Write the search files
- `user/search-profile.md`, in the shape of `templates/search-profile.example.md` without its EXAMPLE note,
  from the interview.
- `user/criteria.yaml`: keep the example's structure and comments, replace every value, and delete the
  `EXAMPLE ONLY` note at the top.
  - `search.titles` and the `profile` block are what each job is scored against (`docs/scoring.md`). The
    `profile` block holds field, skills, avoid_work, levels (target, stretch, above), open_to_management,
    company_signal, favored_domains, excluded_employers and excluded_role_types.
  - `search.ats_title_keywords` decides which company-board jobs are kept. Keywords match whole words, after
    lowercasing, `sr.` → senior and punctuation → spaces. Cover the usual variants and abbreviations of the
    target titles: broad enough to catch them, since scoring sorts out the fit.
  - `search.description_keywords`: a few phrases that only a target job would use, or `[]`.
  - `search.locations` and `search.home_area` (two-letter state, towns, metro_aliases).
  - `search.salary_floor_usd` and `salary_target_usd`: whole US dollars a year.
  - `sources.jobspy.queries`: 3-6 searches, the way a person would type them into a job board.
  - Keep `sources.jobspy.sites: ["indeed"]` (the other boards mostly block automated searches) and
    `linkedin: false`.
  - `delivery.method: local-only`, `delivery.email_to`, and `delivery.run_window.timezone`, an IANA name such
    as "America/Denver". Keep `git.commit_daily: false`.
- `user/company-criteria.md`, in the shape of `templates/company-criteria.example.md` without its EXAMPLE
  note, for this user.

## 7. Seed 15-30 companies: `user/companies.yaml`
Pick companies that fit `user/company-criteria.md` and hire in the user's area or remotely in the US. The
pipeline reads only Greenhouse, Lever and Ashby boards, so look for companies that use one of them. For each
one, guess the board (usually the company name, lowercased: `greenhouse:acme`, `lever:acme` or `ashby:acme`)
and check it:
```bash
python src/fetch_ats.py verify greenhouse:acme --name "Acme"
```
- Keep a company only when `ok` is true and the board is clearly that company. For Greenhouse, check
  `company_name`. For Lever and Ashby, look for `name_hits` above 0 and sample titles that fit. Drop anything
  else, and never add a slug that didn't verify.
- `matching_jobs` counts the open roles that pass the user's filters (it reads `user/criteria.yaml`). Zero is
  fine: the pool is for the weeks ahead.
- Verify a few boards per command; it already pauses between them.

Replace the example companies, one line each, in the example's format: `added` and `verified` set to today,
`last_match: null`, and a short `note`. Group them under comments if that helps. Delete the example's
`EXAMPLE ONLY` note and its group comments too.

## 8. Validate
```bash
python src/validate_config.py
```
Fix every problem and warning it lists, until it prints `config ok` with no warnings. A file that still has
its template's `EXAMPLE ONLY` note is a warning: finish that file (steps 4-7).

## 9. Dry run
With today's date as YYYY-MM-DD:
```bash
python src/run_daily.py                    # fetch and dedupe: up to ~12 minutes, so allow 15
python src/shortlist.py keys YYYY-MM-DD
```
Score every job per `docs/scoring.md` into `user/new/YYYY-MM-DD-scores.json`. Then:
```bash
python src/shortlist.py build YYYY-MM-DD   # user/shortlists/YYYY-MM-DD-job-matches.md and .pdf
```
Stop there: no delivery, no `dedupe.py mark`, no commit. These jobs stay unseen, so the first scheduled run
shows them again, scored with the calibrated settings.
- If no jobs come back, check `user/new/YYYY-MM-DD-report.json` for a blocked site or empty boards. Then widen
  `ats_title_keywords`, `queries` or `locations`.
- Running `python src/run_daily.py` again fetches again, the same day too: nothing was marked seen.

## 10. Calibrate
Walk through the shortlist with the user, then the "Not shortlisted" lists at the end. For each job, ask:
would you apply? Then turn the answers into settings:

| What the user says | Change |
| --- | --- |
| "Not my field" | `exclude_title_terms`, or narrower `ats_title_keywords` or `queries` |
| "I'd never do that kind of work" | `profile.excluded_role_types` |
| A good job scored too low | `profile.skills`, `profile.levels`, `search.titles` |
| "Too senior for me" | `profile.levels.above` |
| Too many or too few listed | `scoring.shortlist_min_score`, `scoring.shortlist_max` |
| Pay | `search.salary_floor_usd` |
| Wrong places | `search.locations`, `search.home_area` |

Validate again, then redo only what the change touches:
- search settings: fetch again (step 9);
- profile, titles or pay: score again and rebuild;
- shortlist limits: `shortlist.py build` only.

Note each change and its reason inline in `criteria.yaml`. Stop when the user is happy with the list.

## 11. Next steps (onboarding ends here)
Tell the user what's left. Each one is their decision:
- **Delivery:** pick `delivery.method` (`docs/scheduled-task.md`, "Delivery"). For `smtp`, the user copies
  `.env.example` to `.env` and fills it in themselves: the app password never goes through the agent.
- **Schedule:** see `docs/scheduled-task.md` (launchd, cron or a Claude Desktop scheduled task). Until then,
  nothing runs on its own.
- **Daily commit:** set `git.commit_daily: true` only in a private repo.
- **Saving `user/`:** committing it to the private repo is up to the user.
