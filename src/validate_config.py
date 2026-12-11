"""Check user/criteria.yaml and user/companies.yaml before a run: every problem, in plain words.

  python src/validate_config.py     # "config ok (...)" and exit 0, or one line per problem and exit 1

`run_daily.py --check` runs this first, so a typo stops the day's run up front (status `invalid-config`)
instead of failing halfway or quietly producing a wrong digest.

Problems in criteria.yaml (edited only by hand) stop the run. Problems in companies.yaml are **warnings**:
the daily run edits that file itself (last_match, new companies), and a bad entry only breaks that one
board, so they never stop a run; they appear in this command's output and in the digest's run notes.
No network: ATS slugs are checked for form here and verified against the live board when they're added
(fetch_ats.py verify).
It also warns about a user file that still has a template's EXAMPLE ONLY note: onboarding (docs/onboarding.md)
isn't finished. That warning is only in this command's output.
"""
from __future__ import annotations

import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import deliver
import fetch_ats
import fetch_jobspy
import paths
import shortlist

LAUNCHD_LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")   # a file name and a launchctl target
EMAIL_RE = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}")
WORK_MODES = {"hybrid", "onsite", "remote"}
JOBSPY_SITES = set(fetch_jobspy.DEFAULT_SITES) | {"linkedin"}
EXAMPLE_NOTE = "EXAMPLE ONLY"   # at the top of every file in templates/; onboarding deletes it
RENAMED = {   # (section, old key) -> what replaced it
    ("search", "commutable_towns"): "search.home_area {state, metro_aliases, towns}",
    ("scoring", "stack_match"): "scoring.skills_match",
    ("sources", "indeed_connector"): "nothing (dropped 2026-12-08; Indeed is covered by sources.jobspy)",
    ("search", "exclude_role_types"): "profile.excluded_role_types (applied by the scoring rubric since #36)",
}


def _section(criteria: dict, name: str) -> dict:
    value = criteria.get(name)
    return value if isinstance(value, dict) else {}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _positive_int(v) -> bool:
    return _is_int(v) and v > 0


def _strings(v) -> list[str]:
    return [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []


def check_renamed(criteria: dict) -> list[str]:
    return [f"{sec}.{key} is no longer used: use {new}"
            for (sec, key), new in RENAMED.items() if key in _section(criteria, sec)]


def check_search(criteria: dict) -> list[str]:
    out = []
    search = _section(criteria, "search")
    if not _strings((search.get("titles") or {}).get("primary")):
        out.append("search.titles.primary: list at least one target title")
    try:
        fetch_ats.HomeArea.from_criteria(criteria)
    except fetch_ats.ConfigError as e:
        out.append(str(e).removeprefix("criteria.yaml: "))
    if not _strings(search.get("ats_title_keywords")):
        out.append("search.ats_title_keywords: list the title words that keep a company-board job")
    locs = search.get("locations")
    if not isinstance(locs, list) or not locs:
        out.append("search.locations: list at least one place and work mode")
    else:
        for i, loc in enumerate(locs):
            loc = loc if isinstance(loc, dict) else {}
            modes = {str(m).lower() for m in loc.get("mode") or []}
            if not modes or not modes <= WORK_MODES:
                out.append(f"search.locations[{i}].mode: use one or more of {sorted(WORK_MODES)}")
            if "remote" not in modes and not str(loc.get("name") or "").strip():
                out.append(f"search.locations[{i}].name: a non-remote location needs a place, e.g. \"Austin, TX\"")
    floor, target = search.get("salary_floor_usd"), search.get("salary_target_usd")
    for key, v in (("salary_floor_usd", floor), ("salary_target_usd", target)):
        if not _positive_int(v):
            out.append(f"search.{key}: a whole number of US dollars a year")
    if _positive_int(floor) and _positive_int(target) and floor > target:
        out.append(f"search.salary_floor_usd ({floor}) is above salary_target_usd ({target})")
    age = search.get("max_posting_age_days")
    if age is not None and not _positive_int(age):
        out.append("search.max_posting_age_days: a positive whole number of days, or leave it out")
    return out


def check_profile(criteria: dict) -> list[str]:
    out = []
    profile = _section(criteria, "profile")
    if not str(profile.get("field") or "").strip():
        out.append("profile.field: the kind of work you do, e.g. \"software engineering\" (docs/scoring.md)")
    if not _strings((profile.get("skills") or {}).get("primary")):
        out.append("profile.skills.primary: list the skills that are your main work (docs/scoring.md)")
    excluded = profile.get("excluded_role_types")
    if excluded is not None and (not isinstance(excluded, list) or len(_strings(excluded)) != len(excluded)):
        out.append("profile.excluded_role_types: a list of kinds of work never to shortlist, e.g. [\"sales\"], "
                   "or leave it out")
    levels = profile.get("levels")
    if levels is not None and not isinstance(levels, dict):
        out.append("profile.levels: a mapping of target, stretch and above, each a list of levels (docs/scoring.md)")
    elif levels:
        above = levels.get("above")
        if above is not None and (not isinstance(above, list) or len(_strings(above)) != len(above)):
            out.append("profile.levels.above: a list of levels too senior to shortlist, e.g. [\"Director\", \"VP\"], "
                       "or leave it out")
        elif above:
            wanted = {str(v).strip().lower() for key in ("target", "stretch") for v in (levels.get(key) or [])}
            both = [v for v in above if v.strip().lower() in wanted]
            if both:
                out.append(f"profile.levels.above: {both} also in target or stretch; list each level once")
    return out


def check_scoring(criteria: dict) -> list[str]:
    try:
        weights = shortlist.weights_from(criteria)
    except shortlist.ScoreError as e:
        return [f"scoring: {e}".replace("criteria.yaml scoring is ", "")]
    out = []
    scoring = _section(criteria, "scoring")
    bad = [d for d in shortlist.DIMENSIONS if not _is_int(scoring.get(d)) or scoring[d] < 0]
    if bad:
        out.append(f"scoring: weights must be whole numbers 0 or more: {bad}")
    elif sum(weights.values()) != 100:
        out.append(f"scoring: weights add up to {sum(weights.values())}, not 100")
    min_score = scoring.get("shortlist_min_score", 60)
    if not _is_int(min_score) or not 0 <= min_score <= 100:
        out.append("scoring.shortlist_min_score: a whole number from 0 to 100")
    if not _positive_int(scoring.get("shortlist_max", 15)):
        out.append("scoring.shortlist_max: a whole number, 1 or more")
    cap = scoring.get("shortlist_max_per_company")
    if cap is not None and not _positive_int(cap):
        out.append("scoring.shortlist_max_per_company: a whole number, 1 or more, or leave it out")
    return out


def check_delivery(criteria: dict) -> list[str]:
    out = []
    delivery = _section(criteria, "delivery")
    if not EMAIL_RE.fullmatch(str(delivery.get("email_to") or "").strip()):
        out.append("delivery.email_to: one email address, where the digest goes")
    how = deliver.method(criteria)
    if how not in deliver.METHODS:
        out.append(f"delivery.method {how!r}: use one of {list(deliver.METHODS)}")
    elif how == "smtp":
        out.extend(f"delivery.method smtp: {p}" for p in deliver.smtp_problems(deliver.smtp_env()))
    name = delivery.get("project_doc_name")
    if name is not None and not str(name).strip():
        out.append("delivery.project_doc_name: a file name such as \"{date}-job-matches.md\", or leave it out "
                   "to skip the claude.ai Project save")
    window = delivery.get("run_window") if isinstance(delivery.get("run_window"), dict) else {}
    tz = str(window.get("timezone") or "").strip()
    if not tz:
        out.append("delivery.run_window.timezone: required, an IANA name such as \"America/New_York\"")
    else:
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            out.append(f"delivery.run_window.timezone {tz!r}: not an IANA time zone (e.g. \"America/Chicago\")")
    first, last = window.get("first_hour", 7), window.get("last_hour", 14)
    if not (_is_int(first) and _is_int(last) and 0 <= first <= last <= 23):
        out.append("delivery.run_window: first_hour and last_hour are hours 0-23, first_hour <= last_hour")
    if not isinstance(window.get("weekdays_only", True), bool):
        out.append("delivery.run_window.weekdays_only: true or false")
    label = delivery.get("launchd_label")
    if label is not None and not LAUNCHD_LABEL_RE.fullmatch(str(label)):
        out.append(f"delivery.launchd_label {label!r}: letters, digits, '.', '-' or '_' (e.g. local.job-pipeline)")
    return out


def check_git(criteria: dict) -> list[str]:
    value = _section(criteria, "git").get("commit_daily", False)
    return [] if isinstance(value, bool) else ["git.commit_daily: true or false (false, or leave it out, to commit nothing)"]


def check_sources(criteria: dict) -> list[str]:
    out = []
    sources = _section(criteria, "sources")
    jobspy = sources.get("jobspy") if isinstance(sources.get("jobspy"), dict) else {}
    if jobspy.get("enabled", True):
        sites = _strings(jobspy.get("sites")) or list(fetch_jobspy.DEFAULT_SITES)
        unknown = sorted(set(sites) - JOBSPY_SITES)
        if unknown:
            out.append(f"sources.jobspy.sites: unknown {unknown}; use {sorted(JOBSPY_SITES)}")
        if "linkedin" in sites and not jobspy.get("linkedin"):
            out.append("sources.jobspy.sites lists linkedin but sources.jobspy.linkedin is false (LinkedIn stays off "
                       "unless linkedin: true)")
        if not _strings(jobspy.get("queries")) and not _strings((_section(criteria, "search").get("titles") or {})
                                                                .get("primary")):
            out.append("sources.jobspy.queries: list what to search for")
        for key in ("max_requests_per_site", "results_per_query", "time_budget_seconds"):
            if key in jobspy and not _positive_int(jobspy[key]):
                out.append(f"sources.jobspy.{key}: a whole number, 1 or more")
    ats = sources.get("ats_feeds") if isinstance(sources.get("ats_feeds"), dict) else {}
    unknown = sorted(set(_strings(ats.get("providers"))) - set(fetch_ats.PROVIDERS))
    if unknown:
        out.append(f"sources.ats_feeds.providers: unknown {unknown}; use {list(fetch_ats.PROVIDERS)}")
    return out


def warnings(pool: list[dict]) -> list[str]:
    """companies.yaml entries that will be skipped or read twice. Never fatal (see the module docstring)."""
    out = []
    seen: dict[str, int] = {}
    for i, c in enumerate(pool):
        c = c if isinstance(c, dict) else {}
        name = str(c.get("company") or "").strip()
        where = f"companies.yaml entry {i + 1}" + (f" ({name})" if name else "")
        if not name:
            out.append(f"{where}: company name missing")
        ats = str(c.get("ats") or "").strip()
        try:
            fetch_ats.parse_ats(ats)
        except ValueError as e:
            out.append(f"{where}: {e}")
            continue
        if ats.lower() in seen:
            out.append(f"{where}: ats {ats} is already entry {seen[ats.lower()] + 1}")
        seen.setdefault(ats.lower(), i)
    return out


def example_leftovers() -> list[str]:
    """User files that still have their template's EXAMPLE ONLY note, so they still hold the example's details."""
    out = []
    for path in (paths.criteria(), paths.companies(), paths.company_criteria(), paths.resume(),
                 paths.search_profile()):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if EXAMPLE_NOTE in text:
            out.append(f"{paths.display(path)} still has the template's {EXAMPLE_NOTE} note: replace the example's "
                       "details with yours, then delete the note (docs/onboarding.md)")
    return out


def problems(criteria: dict) -> list[str]:
    """Every problem in criteria.yaml, each naming the setting. Empty = valid. These stop a run."""
    if not isinstance(criteria, dict):
        return ["criteria.yaml: not a YAML mapping of sections (search, profile, scoring, ...)"]
    return [*check_renamed(criteria), *check_search(criteria), *check_profile(criteria), *check_scoring(criteria),
            *check_delivery(criteria), *check_sources(criteria), *check_git(criteria)]


def main() -> int:
    criteria, pool = fetch_ats.load_criteria(), fetch_ats.load_pool()
    found, warned = problems(criteria), warnings(pool) + example_leftovers()
    for w in warned:
        print(f"  warning: {w}")
    if found:
        print(f"{len(found)} problem(s) in {paths.display(paths.criteria())}:")
        for p in found:
            print(f"  - {p}")
        return 1
    note = f"; {len(warned)} warning(s) above, not blocking" if warned else ""
    print(f"config ok ({paths.display(paths.criteria())}, {paths.display(paths.companies())}: "
          f"{len(pool)} companies{note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
