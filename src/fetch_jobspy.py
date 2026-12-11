"""L1: broad sweep via JobSpy (Indeed, Glassdoor, ZipRecruiter, Google) with a polite rate limiter.

Rules (user/criteria.yaml -> sources.jobspy, AGENTS.md hard rules):
  - one site per call, calls strictly sequential, random sleep within jitter_seconds between calls
  - small caps: results_per_query, max_requests_per_site (one search = one request against the cap),
    time_budget_seconds for the whole sweep
  - on HTTP 403/429 the site is blocked for the rest of the day (blocklist.py) and skipped
  - LinkedIn only if linkedin: true
  - descriptions: Indeed and Google include them; Glassdoor costs one extra request per 25 jobs
    (fetch_description_sites); ZipRecruiter would cost one per job, so its jobs have none

Pay: only an employer-stated USD yearly range becomes salary_min/max. Site estimates are dropped
(Indeed: patch_indeed_estimates; ZipRecruiter's are already hidden), and single figures or hourly
ranges go to extra.listed_pay for context only. Otherwise pay is parsed from the description.

Results go through the same filters as the company boards (fetch_ats.reject_reason). Jobs from
companies already in user/companies.yaml are dropped: L2 reads those boards in full, with better
pay and descriptions.

JobSpy reports per-site failures in df.attrs["errors"] instead of raising, e.g.
"response status code 429 (blocked: use a proxy)".

CLI (live test tool; writes nothing except a blocklist entry on 403/429):
  python src/fetch_jobspy.py sweep
  python src/fetch_jobspy.py sweep --sites indeed --queries "product marketing manager" --out /tmp/l1.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import enum
import json
import math
import pathlib
import random
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable

import blocklist
import fetch_ats
import paths
from schema import Job

DEFAULT_SITES = ("indeed", "glassdoor", "zip_recruiter", "google")
MAX_LOOKBACK_HOURS = 96
DEFAULT_TIME_BUDGET_SECONDS = 360
_BLOCK_RE = re.compile(r"status code (403|429)\b|\bblocked\b", re.I)
_REMOTE_TEXT_RE = re.compile(r"\b(remote|anywhere|work from home|wfh)\b", re.I)
_US_COUNTRY = {"", "us", "usa", "u.s.", "u.s.a.", "united states", "united states of america", "worldwide"}
_COMPANY_SUFFIX_RE = re.compile(
    r"[,\s]+(inc|incorporated|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|plc|pbc)\.?\s*$", re.I)


@dataclass(frozen=True)
class Search:
    site: str
    query: str
    location: str
    distance: int | None
    is_remote: bool

    @property
    def label(self) -> str:
        where = "remote US" if self.is_remote else f"{self.location} ({self.distance} mi)"
        return f"{self.site}: {self.query} / {where}"


# --------------------------------------------------------------------------- config

def jobspy_cfg(criteria: dict) -> dict:
    return (criteria.get("sources") or {}).get("jobspy") or {}


def sites_from(criteria: dict) -> list[str]:
    cfg = jobspy_cfg(criteria)
    sites = [s for s in cfg.get("sites") or DEFAULT_SITES if s]
    if not cfg.get("linkedin"):
        sites = [s for s in sites if s != "linkedin"]
    return list(dict.fromkeys(sites))


def build_searches(criteria: dict) -> list[Search]:
    """Every query x location x site, sites innermost so calls to one site are spread out."""
    cfg = jobspy_cfg(criteria)
    search = criteria.get("search") or {}
    queries = cfg.get("queries") or (search.get("titles") or {}).get("primary") or []
    places: list[tuple[str, int | None, bool]] = []
    for loc in search.get("locations") or []:
        modes = [m.lower() for m in loc.get("mode") or []]
        if "remote" in modes:
            places.append(("United States", None, True))
        elif loc.get("name"):
            places.append((loc["name"], int(loc.get("distance_miles") or 25), False))
    sites = sites_from(criteria)
    return [Search(site, q, where, dist, remote) for q in queries for where, dist, remote in places for site in sites]


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def wide_window(criteria: dict, today: dt.date | None) -> tuple[int, str] | None:
    """(hours, kind) when today searches a wider window than "since the last digest", else None.

    sources.jobspy.backfill: {date, hours} = a one-time catch-up on that date.
    sources.jobspy.weekly_lookback: {weekday, hours} = every week on that weekday, so a posting
    missed once (outside the top results, or posted just before a window) is still found later.
    The backfill wins when both fall on the same day.
    """
    if today is None:
        return None
    cfg = jobspy_cfg(criteria)
    backfill = cfg.get("backfill") or {}
    if backfill.get("date") and str(backfill["date"]) == today.isoformat():
        return int(backfill.get("hours") or 336), "backfill"
    weekly = cfg.get("weekly_lookback") or {}
    day = str(weekly.get("weekday") or "").strip().lower()
    if day in WEEKDAYS and WEEKDAYS.index(day) == today.weekday():
        return int(weekly.get("hours") or 336), "weekly"
    return None


def lookback_hours(now: dt.datetime, criteria: dict, new_dir: pathlib.Path | None = None,
                   today: dt.date | None = None) -> int:
    """Hours since the last delivered digest (+1), clamped to [search.hours_old, max_lookback_hours].

    A Monday run then covers the weekend; dedupe removes any overlap. A wide window
    (wide_window: one-time backfill or weekly lookback) replaces this on its day.
    """
    cfg = jobspy_cfg(criteria)
    wide = wide_window(criteria, today)
    if wide:
        return wide[0]
    cap = int(cfg.get("max_lookback_hours") or MAX_LOOKBACK_HOURS)
    floor = int((criteria.get("search") or {}).get("hours_old") or 24)
    last: dt.datetime | None = None
    for p in (new_dir or paths.new_dir()).glob("*-delivered.json"):
        try:
            sent = dt.datetime.fromisoformat(str(json.loads(p.read_text()).get("sent_at")))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if sent.tzinfo is None:
            sent = sent.replace(tzinfo=dt.timezone.utc)
        if sent < now and (last is None or sent > last):
            last = sent
    if last is None:
        return floor
    hours = math.ceil((now - last).total_seconds() / 3600) + 1
    return max(floor, min(cap, hours))


# --------------------------------------------------------------------------- normalize

def _clean(v: Any) -> Any:
    """pandas NaN/NaT -> None; enums -> their value."""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, enum.Enum):
        return v.value
    try:
        if v != v:            # NaT and other NaN-likes
            return None
    except (TypeError, ValueError):
        pass
    return v


def clean_company(name: str | None) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip())
    name = re.sub(r"\s+-\s+job posting$", "", name, flags=re.I)     # ZipRecruiter: "Upbound - Job Posting"
    prev = None
    while prev != name:
        prev, name = name, _COMPANY_SUFFIX_RE.sub("", name).strip().rstrip(",").strip()
    return name


def company_key(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", clean_company(name).lower().replace("&", " and ")).strip()


def _country_text(v: Any) -> str:
    v = _clean(v)
    if isinstance(v, (tuple, list)):
        v = v[0] if v else ""
    return str(v or "").strip()


def format_location(loc: Any, remote: bool) -> str:
    """'City, ST' (country only when not the US); 'Remote' for a remote job with no place.

    JobSpy's DataFrame holds Location.display_location() strings ('Raleigh, NC, USA');
    a dict or Location model is accepted too.
    """
    if isinstance(loc, str):
        parts = [p.strip() for p in loc.split(",") if p.strip()]
        while parts and parts[-1].lower() in _US_COUNTRY:
            parts.pop()
        text = ", ".join(parts)
    else:
        if not isinstance(loc, dict):     # a jobspy Location model, or None/NaN
            loc = {k: getattr(loc, k, None) for k in ("city", "state", "country")}
        country = _country_text(loc.get("country"))
        parts = [str(_clean(loc.get("city")) or "").strip(), str(_clean(loc.get("state")) or "").strip()]
        if country.lower() not in _US_COUNTRY:
            parts.append(country.title() if country.islower() else country)
        text = ", ".join(p for p in parts if p)
    if remote and not text:
        return "Remote"
    return text


def _job_types(v: Any) -> str | None:
    v = _clean(v) if not isinstance(v, (list, tuple)) else v
    if not v:
        return None
    items = v if isinstance(v, (list, tuple)) else [v]
    return ", ".join(str(_clean(x)) for x in items if _clean(x)) or None


def _date(v: Any) -> str | None:
    v = _clean(v)
    if v is None:
        return None
    if isinstance(v, (dt.date, dt.datetime)):
        return (v.date() if isinstance(v, dt.datetime) else v).isoformat()
    m = re.match(r"\d{4}-\d{2}-\d{2}", str(v))
    return m.group(0) if m else None


def _money(v: Any) -> str:
    return f"${v / 1000:,.0f}k" if v >= 1000 else f"${v:,.2f}".replace(".00", "")


def normalize_row(row: dict, site: str, search: Search) -> Job | None:
    """One JobSpy result row -> Job (None when there's no title or URL)."""
    r = {k: _clean(v) if not isinstance(v, (dict, list, tuple)) else v for k, v in row.items()}
    title = str(r.get("title") or "").strip()
    url = str(r.get("job_url") or "").strip()
    if not title or not url:
        return None
    wfh = fetch_ats.normalize_workplace(r.get("work_from_home_type"))
    location_raw = r.get("location")
    if site == "google":
        # Google's is_remote is just "remote" appearing anywhere in the description: ignore it.
        loc_text = format_location(location_raw, False)
        remote_source = "location text" if _REMOTE_TEXT_RE.search(loc_text) else None
        workplace = wfh or ("remote" if remote_source else None)
    else:
        workplace = wfh or ("remote" if r.get("is_remote") is True else None)
        remote_source = "work_from_home_type" if wfh else ("is_remote" if workplace else None)
    place = format_location(location_raw, workplace == "remote")
    # A remote role is often listed once per city (Mattermost: Raleigh, DC, Fairfax). Show it as
    # "Remote" so the copies share one dedupe key; the place stays in extra.locations so the
    # US-only rule (fetch_ats.location_ok) still sees "Toronto, ON, Canada".
    location = "Remote" if workplace == "remote" else place
    description = str(r.get("description") or "").strip() or None
    job = Job(
        company=clean_company(r.get("company")),
        title=title,
        location=location,
        url=url,
        source=f"jobspy:{site}",
        posted=_date(r.get("date_posted")),
        remote=None if workplace is None else workplace == "remote",
        description=description,
        extra={
            "site": site,
            "job_id": r.get("id"),
            "job_url_direct": r.get("job_url_direct"),
            "workplace": workplace,
            "remote_source": remote_source,
            "locations": [place] if place else [],
            "employment_type": _job_types(row.get("job_type")),
            "query": search.label,
        },
    )
    interval = str(r.get("interval") or "").lower()
    lo, hi = r.get("min_amount"), r.get("max_amount")
    currency = str(r.get("currency") or "USD").upper()
    has_pay = isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and currency == "USD"
    # Only an employer-stated range becomes salary_min/max (and so can trip the floor). A single
    # figure (min == max) is often not the posted range: Meta's $153k on ZipRecruiter (2026-11-20)
    # was really $184k-$257k. Keep it for context only.
    if (has_pay and lo < hi and interval == "yearly"
            and fetch_ats.PAY_MIN_PLAUSIBLE <= lo <= hi <= fetch_ats.PAY_MAX_PLAUSIBLE):
        job.salary_min, job.salary_max = int(lo), int(hi)
        job.extra["pay_source"] = "jobspy"
        return job
    if has_pay and lo == hi:
        job.extra["listed_pay"] = f"{_money(lo)} {interval or ''} (single figure)".replace("  ", " ")
    elif has_pay and interval:
        job.extra["listed_pay"] = f"{_money(lo)}–{_money(hi)} {interval}"   # not converted to annual
    fetch_ats.apply_pay(job, None, description or "")
    return job


# --------------------------------------------------------------------------- sweep

def described_as_target(job: Job, patterns: tuple[re.Pattern, ...]) -> bool:
    """The description names a target skill or kind of work (search.description_keywords).

    Rescues generic titles ("Staff Software Engineer - Guest App Platform", "Senior Manager, Launches")
    that the title keywords drop, when the description names the target work. Broad sweep only: on the
    company boards, a skill mentioned in passing would let through every generic role a company lists.
    """
    text = fetch_ats._norm(job.description or "")
    return bool(patterns and text) and any(p.search(text) for p in patterns)


_BIGINT_RE = re.compile(r"^\$n-?\d+$")


def decode_bigints(obj: Any) -> Any:
    """'$n1788944657' -> 1788944657, recursively (React Server Components BigInt encoding)."""
    if isinstance(obj, dict):
        return {k: decode_bigints(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [decode_bigints(v) for v in obj]
    if isinstance(obj, str) and _BIGINT_RE.match(obj):
        return int(obj[2:])
    return obj


def patch_ziprecruiter() -> None:
    """Work around JobSpy 1.4.1 (latest as of 2026-11-19) silently returning 0 ZipRecruiter jobs.

    ZipRecruiter's page data now encodes timestamps as "$n<digits>" strings, which JobSpy's
    page_values() leaves as text; every job then fails validation and is skipped with only a
    hidden warning. Decoding them restores the results. Harmless once JobSpy handles "$n"
    itself (no such strings left to decode); remove when upstream fixes it.
    """
    import jobspy.ziprecruiter as zr
    original = zr.page_values
    if getattr(original, "_decodes_bigints", False):
        return

    def page_values(html: str, *keys: str) -> dict[str, object]:
        return decode_bigints(original(html, *keys))

    page_values._decodes_bigints = True   # type: ignore[attr-defined]
    zr.page_values = page_values


def patch_indeed_estimates() -> None:
    """Keep only employer pay from Indeed (JobSpy 1.4.1).

    jobspy.indeed.util.get_compensation falls back to Indeed's own salary *estimate* when the
    employer lists none, and the result doesn't say which it is. An estimate isn't listed pay
    (AGENTS.md: never invent pay), and one under the floor would wrongly exclude a job, so
    estimate-only compensation becomes empty. Pay stated in the description is still parsed.
    Remove if JobSpy starts marking estimates (e.g. via salary_source).
    """
    import jobspy.indeed as ind
    from jobspy.model import Compensation
    original = ind.get_compensation
    if getattr(original, "_employer_only", False):
        return

    def get_compensation(compensation: Any) -> Any:
        if compensation is None or not getattr(compensation, "baseSalary", None):
            return Compensation()
        return original(compensation)

    get_compensation._employer_only = True   # type: ignore[attr-defined]
    ind.get_compensation = get_compensation


def _default_scrape(**kwargs: Any) -> Any:
    from jobspy import scrape_jobs   # imported lazily: heavy (pandas), and only the sweep needs it
    patch_ziprecruiter()
    patch_indeed_estimates()
    return scrape_jobs(**kwargs)


def _rows_and_error(df: Any, site: str) -> tuple[list[dict], str | None]:
    errors = dict(getattr(df, "attrs", {}).get("errors") or {})
    rows = df.to_dict("records") if df is not None and len(df) else []
    return rows, errors.get(site) or (next(iter(errors.values())) if errors else None)


def sweep(
    criteria: dict,
    pool: list[dict] | None = None,
    *,
    scrape: Callable[..., Any] = _default_scrape,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
    clock: Callable[[], float] = time.monotonic,
    now: dt.datetime | None = None,
    today: dt.date | None = None,
    new_dir: pathlib.Path | None = None,
    block_dir: pathlib.Path | None = None,
    searches: list[Search] | None = None,
) -> tuple[list[Job], dict]:
    """Run every search sequentially; return (kept jobs, report)."""
    cfg = jobspy_cfg(criteria)
    now = now or dt.datetime.now(dt.timezone.utc)
    today = today or dt.date.today()
    searches = build_searches(criteria) if searches is None else searches
    filters = fetch_ats.Filters.from_criteria(criteria, today)
    hours_old = lookback_hours(now, criteria, new_dir, today)
    rescue = fetch_ats._word_patterns((criteria.get("search") or {}).get("description_keywords") or [])
    per_query = int(cfg.get("results_per_query") or 25)
    wide = wide_window(criteria, today)
    # Indeed returns up to 100 jobs per request, so a wide window can ask for more at no extra
    # request cost; other sites page in smaller steps, so they keep results_per_query.
    wide_per_query = int(cfg.get("wide_results_per_query") or per_query) if wide else per_query
    cap = int(cfg.get("max_requests_per_site") or 20)
    lo, hi = (cfg.get("jitter_seconds") or [5, 15])[:2]
    budget = float(cfg.get("time_budget_seconds") or DEFAULT_TIME_BUDGET_SECONDS)
    describe = set(cfg.get("fetch_description_sites") or [])
    pool_keys = {company_key(c.get("company")) for c in pool or [] if c.get("company")}

    started = clock()
    calls: Counter[str] = Counter()
    blocked: dict[str, str] = {}
    errors: list[dict] = []
    per_search: list[dict] = []
    rejected: Counter[str] = Counter()
    kept: list[Job] = []
    scanned = in_pool = by_description = 0
    out_of_time = False
    first = True

    for s in searches:
        entry = {"search": s.label, "site": s.site, "status": "ok", "total": 0, "kept": 0}
        per_search.append(entry)
        site_id = f"jobspy:{s.site}"
        if s.site in blocked or blocklist.is_blocked(site_id, today, block_dir):
            blocked.setdefault(s.site, blocklist.load(today, block_dir).get(site_id, "blocked earlier today"))
            entry["status"] = "blocked"
            continue
        if calls[s.site] >= cap:
            entry["status"] = "capped"
            continue
        if out_of_time or clock() - started >= budget:
            out_of_time = True
            entry["status"] = "skipped (time budget)"
            continue
        if not first:
            sleep(jitter(float(lo), float(hi)))
        first = False
        calls[s.site] += 1
        try:
            df = scrape(
                site_name=[s.site], search_term=s.query, location=s.location, distance=s.distance,
                is_remote=s.is_remote, hours_old=hours_old,
                results_wanted=wide_per_query if s.site == "indeed" else per_query,
                country_indeed="usa", fetch_description=s.site in describe,
                description_format="markdown", verbose=0,
            )
            rows, error = _rows_and_error(df, s.site)
        except Exception as e:        # a scraper bug must not take down the other sites
            rows, error = [], f"{type(e).__name__}: {e}"
        if error and _BLOCK_RE.search(error):
            blocklist.add(site_id, f"{error} on {s.label}", today, block_dir)
            blocked[s.site] = error
            entry.update(status="blocked", error=error)
            continue
        if error:
            entry.update(status="error", error=error)
            errors.append({"site": s.site, "search": s.label, "error": error})
        entry["total"] = len(rows)
        scanned += len(rows)
        for row in rows:
            job = normalize_row(row, s.site, s)
            if job is None:
                rejected["no title/url"] += 1
                continue
            if company_key(job.company) in pool_keys:
                in_pool += 1
                continue
            reason = fetch_ats.reject_reason(job, filters)
            if reason == "title" and described_as_target(job, rescue):
                reason = fetch_ats.reject_reason(job, filters, check_title=False)
                if reason is None:
                    job.extra["matched_on"] = "description"   # generic title, target stack inside
                    by_description += 1
            if reason:
                rejected[reason] += 1
                continue
            kept.append(job)
            entry["kept"] += 1

    status = "ok"
    if out_of_time:
        status = "partial (time budget)"
    elif blocked and not any(e["status"] in ("ok", "error") for e in per_search):
        status = "blocked"
    report = {
        "status": status,
        "hours_old": hours_old,
        "window": wide[1] if wide else "since last digest",
        "searches": len(searches),
        "ok": sum(e["status"] == "ok" for e in per_search),
        "errors": errors,
        "blocked": [{"site": k, "error": v} for k, v in blocked.items()],
        "postings_scanned": scanned,
        "in_pool": in_pool,
        "matched_on_description": by_description,
        "rejected": dict(rejected),
        "kept": len(kept),
        "seconds": round(clock() - started),
        "per_search": per_search,
    }
    return kept, report


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sw = sub.add_parser("sweep", help="run the sweep live and print a per-search table")
    sw.add_argument("--sites", nargs="+", help="override sources.jobspy.sites")
    sw.add_argument("--queries", nargs="+", help="override sources.jobspy.queries")
    sw.add_argument("--out", type=pathlib.Path, help="write kept jobs as JSON here")
    args = ap.parse_args(argv)

    criteria = fetch_ats.load_criteria()
    cfg = jobspy_cfg(criteria)
    if args.sites:
        cfg["sites"] = args.sites
    if args.queries:
        cfg["queries"] = args.queries
    criteria.setdefault("sources", {})["jobspy"] = cfg
    jobs, report = sweep(criteria, fetch_ats.load_pool())
    for e in report["per_search"]:
        extra = f"  {e['error']}" if e.get("error") else ""
        print(f"{e['status']:<22} {e['total']:>3} found {e['kept']:>3} kept  {e['search']}{extra}")
    print(f"\n{report['status']}: {report['kept']} kept of {report['postings_scanned']} scanned "
          f"({report['in_pool']} from pool companies, {report['matched_on_description']} kept on description, "
          f"rejected {report['rejected']}), "
          f"hours_old={report['hours_old']}, {report['seconds']}s")
    if args.out:
        args.out.write_text(json.dumps([j.to_dict() for j in jobs], indent=2) + "\n")
        print(f"-> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
