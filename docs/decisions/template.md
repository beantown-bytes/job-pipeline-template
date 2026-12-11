# Decision record: the public template

Decided 2026-12-10 (GitHub #4, part of #2). These shape the work in #5 through #20. Change one here,
with the date and reason, before changing the code that depends on it.

This file is written to be published with the template. The only names in it are public on purpose: the
license holder, the repo's account and its noreply address. The export audit (#17, #18) allows exactly
these strings: `Copyright (c) 2026 Chris Compton`, `beantown-bytes/job-pipeline-template` and
`143896959+beantown-bytes@users.noreply.github.com`. Any other personal term still fails the export.
Added 2026-12-10 (#17): the audit's email and phone patterns skip, by definition, what is reserved for
examples (`example.com` and the other documentation domains, and 555-0100 to 555-0199) and git remote syntax
(`git@host:`, a URL's `name@`). Those are rules of the patterns, not allowed strings: the deny list still
checks every line (`scripts/export_audit.py`).

| Decision | Choice | Why |
| --- | --- | --- |
| License | **MIT**, `Copyright (c) 2026 Chris Compton` | Short and permissive: anyone may use, change and share the code, keeping the copyright notice. The usual choice for a small tool meant to be copied. |
| Public repo | **`beantown-bytes/job-pipeline-template`** | "template" in the name says to start with **Use this template**, not Fork. Forks of a public repo are always public, and a user's copy holds their resume (#15, #16). |
| Country | **US only** for the first release | Location rules, state lists, `is_foreign()` and pay (USD) all assume the US. Half-supporting other countries would give wrong filtering. The README and `validate_config.py` say so. Non-US support stays on the "not planned yet" list in #2. |
| Role types | **Any role**: the scoring dimension becomes `skills_match` | The engine has nothing software-specific apart from the rubric's wording and the example keywords. #9 renames `stack_match` to `skills_match` and words every band from config. |
| Instance layout | Per-user files under **`user/`** | User data and engine code don't touch, so engine updates merge cleanly (#7). |
| Where code fixes go | **Into the template**, then pulled into private copies | Every copy, including the original private one, gets fixes the same way, and outside pull requests land in one place (#20). |
| Public commit author | The account's **GitHub noreply address** (`143896959+beantown-bytes@users.noreply.github.com`) | A commit made with a personal or work address would publish it (#19). |

## Consequences of "any role"
- **#9** must rename `stack_match` to `skills_match` (`criteria.yaml`, `DIMENSIONS` in `src/shortlist.py`,
  `docs/scoring.md`). Its "or software roles only" escape no longer applies.
- **Title and description keywords** (`ats_title_keywords`, `description_keywords`) are config, not code,
  and onboarding (#15) writes them for the user's field.
- **Company boards** (Greenhouse, Lever, Ashby) list every role a company has, but the companies that use
  them skew to tech. The README (#16) says so: for other fields the broad sweep matters more.
- **Proving it:** the dry-run persona (#18) and the example files (#14) use a role outside software
  engineering, so the template is tested on something other than what it was built for.
