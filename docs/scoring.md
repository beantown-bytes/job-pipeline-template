# Scoring rubric (daily run, AGENTS.md step 4)

Claude scores every job in `user/new/YYYY-MM-DD.json` and writes `user/new/YYYY-MM-DD-scores.json`.
`src/shortlist.py` validates the file and builds the outputs; it fails loudly on a bad score file.

Inputs: the job record (title, location, `extra.workplace`, pay, description), `user/resume.md`,
`user/search-profile.md`, `user/criteria.yaml`, `user/company-criteria.md`.
The bands below read their specifics from `user/criteria.yaml`: `search.titles`, `search.locations`,
`search.home_area`, `search.salary_floor_usd` / `salary_target_usd`, and the `profile` block (field, skills,
levels, company signal, favored domains, excluded employers, excluded role types). Read those first; this file
needs no edit when they change.

A job with no description (some broad-sweep sources): score skills_match from its "no description" band, and
don't guess from the title alone. `extra.matched_on: "description"` means the title is generic and the job was
kept because its description names one of `search.description_keywords`: judge title_fit and skills_match
from what the role actually does, and score it low when those words only appear in passing.
Weights come from `scoring` in `criteria.yaml`; if they change, scale the bands below to match.

Pick the **first band that applies** in each dimension. Judge from the posting text, not the company's
reputation. When the posting is silent, use the "unclear" band; never assume.

## Excluded role types: `profile.excluded_role_types`
Kinds of work the user won't take at all (unlike `profile.avoid_work`, which only scores low). When the
role's **main work** is one of them, add flag `excluded role` and score the job as usual: `src/shortlist.py`
keeps it off the shortlist whatever the score. Judge from what the role does, using the description, not
from one word in the title. A role that only serves one isn't excluded: building the software a sales or
support team uses is not sales or support work. When the list is empty or missing, never use this flag.

## Above your level: `profile.levels.above`
Levels the user won't consider yet, such as Director and VP. When the role is at one of them, or clearly higher
(a C-level role when the list has VP), score seniority 0 and add flag `above level`: `src/shortlist.py` keeps it
off the shortlist whatever the score. Judge the level the posting describes (title, scope, who reports to the
role, years asked), not one word: a "Head of Mobile" leading three engineers at a startup is a first-line
manager, not a director. Banks and other financial firms use VP, AVP and Director as titles for individual
contributors ("Full Stack Engineer, VP"): when the role is hands-on work with no team of its own, judge it by that
work, not by the title. When the level is unclear, use "level not stated"; never assume a job is above level.
A level the user lists in `target` or `stretch` is never above level. When the list is empty or missing, never
use this band or flag.

## title_fit (25): is this the kind of role the user is targeting?
| Points | Band |
|---|---|
| 25 | Primary family: the role is the work `search.titles.primary` describes. Titles vary ("Senior X" or "X, Senior"; with or without a team name); judge the role, not exact wording |
| 22 | Secondary family: the work `search.titles.secondary` describes (e.g. a lead or staff version of the primary work, when the title says so) |
| 15 | People manager of a primary-family team, when `profile.open_to_management` is true (otherwise use the bands below) |
| 12 | Stretch family: the work `search.titles.stretch` describes |
| 5 | The field's work but of a kind in `profile.avoid_work` (e.g. testing the primary work instead of doing it) |
| 5 | Another role in `profile.field` |
| 0 | Not a role in `profile.field` (a title keyword matched by accident) |

## skills_match (25): how much of the day-to-day work the user already does
| Points | Band |
|---|---|
| 5 | The role is mainly work in `profile.avoid_work`, whatever skills it lists |
| 25 | A `profile.skills.primary` entry is the main work (smaller other work alongside it is fine) |
| 20 | A primary skill is one of several equal parts of the role (e.g. one platform of several) |
| 15 | A `profile.skills.secondary` entry is the main work or a major part of it, not just listed (check `user/resume.md` for where the user did it) |
| 10 | A `profile.skills.adjacent` entry is the main work or a major part of it |
| 5 | Mostly other skills within `profile.field` |
| 0 | Nothing in `profile.field` (e.g. a non-engineering role when the field is engineering), no skills described, or no description to judge from |

## seniority (15)
| Points | Band |
|---|---|
| 15 | A `profile.levels.target` level (individual contributor) |
| 12 | A `profile.levels.stretch` level (above the target levels; a stretch) |
| 0 | A `profile.levels.above` level, or clearly higher: add flag `above level` (see "Above your level") |
| 10 | People manager, when `profile.open_to_management` is true |
| 8 | One level below the targets (e.g. "II"/"III", mid-level), or level not stated |
| 0 | Entry level: junior, associate, "I", new grad |

## location_mode (15)
`search.locations` lists acceptable places and work modes in order of preference.
| Points | Band |
|---|---|
| 15 | Matches the first `search.locations` entry (here: hybrid in `search.home_area`) |
| 12 | Matches a later entry (here: remote, US) |
| 10 | In `search.home_area` but a work mode no entry lists (here: onsite), or remote with heavy travel or time-zone limits |
| 6 | Unclear from the posting |
| 0 | Onsite/hybrid outside `search.home_area`, or a role based outside the US (should already be filtered; flag it) |

## comp (10): `search.salary_floor_usd` and `search.salary_target_usd`
| Points | Band |
|---|---|
| 10 | Listed max at or above the target |
| 6 | Listed max from the floor up to the target |
| 5 | Pay not listed: add flag `pay unknown` (neutral; never drop for this) |
| 0 | Listed max below the floor: add flag `below floor` (shortlist.py excludes these from the shortlist) |

Use only the pay in the job record (`salary_min`/`salary_max`). Never estimate pay. `extra.listed_pay`
(a single figure or an hourly range from the broad sweep) is context only: you may mention it in the reason,
but score comp as "pay not listed" (5, flag `pay unknown`). A single figure is often not the posted range
(2026-11-20: one listing's single "$153k" was really a $184k-$257k range).

## company_fit (10): `profile.company_signal`, `profile.favored_domains`, `user/company-criteria.md`
This is about the **company**, not this role: judge `company_signal` and the domain from what the company
does, even when this particular role doesn't touch it (that is what title_fit and skills_match measure).
| Points | Band |
|---|---|
| 10 | The company matches `profile.company_signal` AND works in one of `profile.favored_domains` |
| 7 | One of the two |
| 4 | Neither |
| 0 | One of `profile.excluded_employers`, or a staffing agency or recruiter: add flag `excluded company` |

## reason
One line, at most 20 words. Cite facts from the posting (skills, team, mode, pay) and how they map to the
targets in `user/search-profile.md`. Only claim experience that is in `user/resume.md`; never invent
experience or metrics, and leave [TBD] items as [TBD].
Example: `Primary skills are the core of the role; small senior team; remote US; pay above target.`

## Flags (use these exact strings)
`pay unknown`, `below floor`, `excluded company`, `excluded role`, `above level`, `location unclear`,
`possible duplicate`
(same role already in the list from another source or a near-identical title).

## Score file format: `user/new/YYYY-MM-DD-scores.json`
One entry per job, `key` copied exactly from the job (company|title|location, lowercased).
`score` must equal the sum of `breakdown`, and each dimension must be at most its weight.
```json
[
  {
    "key": "acme|senior platform specialist|remote - us",
    "breakdown": {"title_fit": 25, "skills_match": 25, "seniority": 15, "location_mode": 12, "comp": 10, "company_fit": 7},
    "score": 94,
    "reason": "Primary skills are the core of the role; small senior team; remote US; pay above target.",
    "flags": []
  }
]
```
Get the keys with: `python src/shortlist.py keys YYYY-MM-DD`.
