"""Build the daily shortlist outputs from scored jobs (AGENTS.md step 5).

Inputs (user/new/, gitignored; user/ = paths.home()):
  YYYY-MM-DD.json          new jobs from run_daily.py
  YYYY-MM-DD-scores.json   Claude's scores per docs/scoring.md
  YYYY-MM-DD-report.json   fetch report (optional, for run stats)
Outputs:
  user/shortlists/YYYY-MM-DD-job-matches.md
  user/shortlists/YYYY-MM-DD-job-matches.pdf
  user/new/YYYY-MM-DD-email.html

CLI:
  python src/shortlist.py keys  YYYY-MM-DD    # list job keys to score
  python src/shortlist.py build YYYY-MM-DD    # validate scores, write .md/.pdf/.html
  python src/shortlist.py build YYYY-MM-DD --note "..."   # add a line to the run notes (repeatable)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import pathlib
import sys
from dataclasses import dataclass, field

import yaml

import paths
from schema import Job

DIMENSIONS = ("title_fit", "skills_match", "seniority", "location_mode", "comp", "company_fit")
DIM_LABELS = {"title_fit": "title", "skills_match": "skills", "seniority": "seniority",
              "location_mode": "location", "comp": "comp", "company_fit": "company"}
RENAMED = {"stack_match": "skills_match"}   # 2026-12-10 (#9): old key -> new key, for clear errors
# Flags (docs/scoring.md) that keep a job off the shortlist whatever its score.
EXCLUDED_COMPANY_FLAG = "excluded company"   # profile.excluded_employers, staffing agencies
EXCLUDED_ROLE_FLAG = "excluded role"         # profile.excluded_role_types (#36)
ABOVE_LEVEL_FLAG = "above level"             # profile.levels.above (#41)


class ScoreError(ValueError):
    """The score file doesn't match the jobs or the rubric."""


@dataclass
class Entry:
    job: Job
    score: int
    breakdown: dict[str, int]
    reason: str
    flags: list[str]


@dataclass
class Shortlist:
    date: str
    shown: list[Entry]
    overflow: list[Entry] = field(default_factory=list)          # >= min score but past shortlist_max
    capped: list[Entry] = field(default_factory=list)            # >= min score but company already at cap
    below_threshold: list[Entry] = field(default_factory=list)
    below_floor: list[Entry] = field(default_factory=list)
    excluded: list[Entry] = field(default_factory=list)          # excluded company
    excluded_roles: list[Entry] = field(default_factory=list)    # excluded role (listed once: company wins)
    above_level: list[Entry] = field(default_factory=list)       # above level (listed once: exclusions win)
    total_new: int = 0
    min_score: int = 60
    max_shown: int = 15
    max_per_company: int | None = None
    floor_usd: int | None = None
    report: dict | None = None
    notes: list[str] = field(default_factory=list)          # extra run notes (build --note)


# --------------------------------------------------------------------------- load + validate

def load_jobs(path: pathlib.Path) -> list[Job]:
    return [Job(**d) for d in json.loads(path.read_text())]


def _rename_hint(keys) -> str:
    old = [k for k in keys if k in RENAMED]
    return "".join(f" ({k} was renamed {RENAMED[k]})" for k in old)


def weights_from(criteria: dict) -> dict[str, int]:
    scoring = criteria.get("scoring") or {}
    missing = [d for d in DIMENSIONS if d not in scoring]
    if missing:
        raise ScoreError(f"criteria.yaml scoring is missing {missing}{_rename_hint(scoring)}")
    return {d: int(scoring[d]) for d in DIMENSIONS}


def validate_scores(jobs: list[Job], scores: list[dict], weights: dict[str, int]) -> dict[str, dict]:
    """Return {key: score entry}; raise ScoreError listing every problem found."""
    problems: list[str] = []
    job_keys = {j.key() for j in jobs}
    by_key: dict[str, dict] = {}
    for i, s in enumerate(scores):
        key = s.get("key")
        where = f"entry {i} ({key!r})"
        if key not in job_keys:
            problems.append(f"{where}: key matches no job")
            continue
        if key in by_key:
            problems.append(f"{where}: duplicate key")
            continue
        bd = s.get("breakdown") or {}
        if set(bd) != set(DIMENSIONS):
            extra = sorted(set(bd) - set(DIMENSIONS))
            missing = [d for d in DIMENSIONS if d not in bd]
            problems.append(f"{where}: breakdown has unknown keys {extra}, is missing {missing}"
                            f"{_rename_hint(extra)}")
        else:
            for d in DIMENSIONS:
                v = bd[d]
                if not isinstance(v, int) or not 0 <= v <= weights[d]:
                    problems.append(f"{where}: {d}={v!r} must be an int 0..{weights[d]}")
            if s.get("score") != sum(v for v in bd.values() if isinstance(v, int)):
                problems.append(f"{where}: score {s.get('score')!r} != breakdown sum")
        if not str(s.get("reason") or "").strip():
            problems.append(f"{where}: reason is empty")
        if not isinstance(s.get("flags", []), list):
            problems.append(f"{where}: flags must be a list")
        by_key[key] = s
    unscored = job_keys - set(by_key)
    if unscored:
        problems.append(f"{len(unscored)} job(s) not scored: {sorted(unscored)[:5]}")
    if problems:
        raise ScoreError("score file invalid:\n  " + "\n  ".join(problems))
    return by_key


def build(jobs: list[Job], scores: list[dict], criteria: dict, day: str, report: dict | None = None) -> Shortlist:
    weights = weights_from(criteria)
    by_key = validate_scores(jobs, scores, weights)
    scoring = criteria.get("scoring") or {}
    min_score = int(scoring.get("shortlist_min_score", 60))
    max_shown = int(scoring.get("shortlist_max", 15))
    cap = scoring.get("shortlist_max_per_company")
    cap = int(cap) if cap else None
    floor = (criteria.get("search") or {}).get("salary_floor_usd")

    entries = []
    for j in jobs:
        s = by_key[j.key()]
        entries.append(Entry(j, s["score"], dict(s["breakdown"]), s["reason"].strip(), list(s.get("flags") or [])))
    entries.sort(key=lambda e: (-e.score, -_date_ord(e.job.posted), e.job.company.lower()))

    sl = Shortlist(date=day, shown=[], total_new=len(jobs), min_score=min_score, max_shown=max_shown,
                   max_per_company=cap, floor_usd=floor, report=report)
    per_company: dict[str, int] = {}
    for e in entries:
        company = e.job.company.strip().lower()
        if EXCLUDED_COMPANY_FLAG in e.flags:
            sl.excluded.append(e)
        elif EXCLUDED_ROLE_FLAG in e.flags:
            sl.excluded_roles.append(e)
        elif ABOVE_LEVEL_FLAG in e.flags:
            sl.above_level.append(e)
        elif floor and e.job.salary_max is not None and e.job.salary_max < floor:
            sl.below_floor.append(e)      # criteria: exclude only if the listed MAX is below the floor
        elif e.score < min_score:
            sl.below_threshold.append(e)
        elif cap and per_company.get(company, 0) >= cap:
            sl.capped.append(e)           # slot goes to the next-best job from another company
        elif len(sl.shown) < max_shown:
            sl.shown.append(e)
            per_company[company] = per_company.get(company, 0) + 1
        else:
            sl.overflow.append(e)
    return sl


def not_shortlisted_sections(sl: Shortlist) -> list[tuple[str, list[Entry], bool]]:
    """(label, entries, show pay) for the "Not shortlisted" part of every output."""
    return [
        (f"Scored {sl.min_score}+ but past the top {sl.max_shown}", sl.overflow, False),
        (f"Over the {sl.max_per_company}-per-company cap", sl.capped, False),
        (f"Pay max below ${(sl.floor_usd or 0) // 1000}k floor", sl.below_floor, True),
        (f"Below score {sl.min_score}", sl.below_threshold, False),
        ("Excluded companies", sl.excluded, False),
        ("Excluded role types", sl.excluded_roles, False),
        ("Above your level", sl.above_level, False),
    ]


def _date_ord(iso: str | None) -> int:
    try:
        return dt.date.fromisoformat(iso).toordinal() if iso else 0
    except ValueError:
        return 0


# --------------------------------------------------------------------------- formatting helpers

def fmt_pay(j: Job) -> str:
    if j.salary_min is None and j.salary_max is None:
        return "pay unknown"
    lo, hi = j.salary_min, j.salary_max

    def k(v: int | None) -> str:
        return f"${round(v / 1000)}k" if v is not None else "?"
    return k(lo) if lo == hi else f"{k(lo)}–{k(hi)}"


def fmt_mode(j: Job) -> str:
    wp = (j.extra or {}).get("workplace")
    if wp:
        return wp
    return {True: "remote", False: "not remote"}.get(j.remote, "mode unknown")


def fmt_breakdown(e: Entry) -> str:
    return " · ".join(f"{DIM_LABELS[d]} {e.breakdown[d]}" for d in DIMENSIONS)


def run_summary(sl: Shortlist) -> str:
    parts = [f"{len(sl.shown)} shortlisted from {sl.total_new} new jobs"]
    r = sl.report or {}
    l2 = r.get("l2") or {}
    if l2:
        parts.append(f"company boards: {l2.get('ok', 0)}/{len(l2.get('per_board') or [])} ok, "
                     f"{l2.get('postings_scanned', 0):,} postings scanned")
    l1 = r.get("l1") or {}
    if l1.get("searches"):
        parts.append(f"broad sweep: {l1.get('postings_scanned', 0):,} postings from "
                     f"{l1.get('ok', 0)}/{l1['searches']} searches")
    return "; ".join(parts) + f". Min score {sl.min_score}, top {sl.max_shown}."


def source_warnings(sl: Shortlist) -> list[str]:
    """Sources that returned nothing at all today. Shown under the summary line, not only in the run notes:
    a site that fails every search (ZipRecruiter's 403 from Nov 20 to Dec 8) otherwise looks like a normal run."""
    r = sl.report or {}
    warnings = []
    l1 = r.get("l1") or {}
    reasons: dict[str, str] = {}
    for e in list(l1.get("errors") or []) + list(l1.get("blocked") or []):
        reasons.setdefault(str(e.get("site")), str(e.get("error")))
    sites: dict[str, list[str]] = {}
    for s in l1.get("per_search") or []:
        sites.setdefault(str(s.get("site")), []).append(str(s.get("status")))
    for site, statuses in sites.items():
        if statuses and "ok" not in statuses:
            why = reasons.get(site) or ", ".join(sorted(set(statuses)))
            warnings.append(f"Broad sweep: {site} returned nothing (0 of {len(statuses)} searches worked: {why})")
    l2 = r.get("l2") or {}
    boards = len(l2.get("per_board") or [])
    if boards and not l2.get("ok"):
        warnings.append(f"Company boards: 0 of {boards} boards worked")
    return warnings


def run_notes(sl: Shortlist) -> list[str]:
    r = sl.report or {}
    notes = []
    l1 = r.get("l1") or {}
    if l1.get("status") and l1["status"] != "ok":
        notes.append(f"Broad sweep (JobSpy): {l1['status']}")
    by_site: dict[str, list[str]] = {}
    for e in l1.get("errors") or []:
        by_site.setdefault(str(e.get("site")), []).append(str(e.get("error")))
    for site, errs in by_site.items():
        tries = sum(1 for s in l1.get("per_search") or [] if s.get("site") == site
                    and s.get("status") in ("ok", "error"))
        notes.append(f"Broad sweep error: {site} failed {len(errs)} of {tries or len(errs)} searches ({errs[0]})")
    for b in l1.get("blocked") or []:
        notes.append(f"Blocked for today: {b.get('site')} (broad sweep): {b.get('error')}")
    l2 = r.get("l2") or {}
    for b in l2.get("errors") or []:
        notes.append(f"Board error: {b.get('company')} ({b.get('ats')}): {b.get('error')}")
    for b in l2.get("blocked") or []:
        notes.append(f"Blocked for today: {b.get('company')} ({b.get('ats')})")
    for w in r.get("pool_warnings") or []:
        notes.append(f"Company list: {w}")
    return notes + list(sl.notes)


def _one_liner(e: Entry, with_pay: bool = False) -> str:
    pay = f", {fmt_pay(e.job)}" if with_pay else ""
    return f"{e.job.title} · {e.job.company} ({e.score}{pay})"


def _detail_line(e: Entry, with_pay: bool = False) -> str:
    """Markdown line for a job that wasn't shortlisted: enough to follow up without user/new/."""
    flags = f" _[{', '.join(e.flags)}]_" if e.flags else ""
    link = f" [link]({e.job.url})" if e.job.url else ""
    return f"{_one_liner(e, with_pay)}: {e.reason}{flags}{link}"


# --------------------------------------------------------------------------- markdown

def render_markdown(sl: Shortlist) -> str:
    out = [f"# Job matches: {sl.date}", "", run_summary(sl), ""]
    warnings = source_warnings(sl)
    if warnings:
        out += [f"**Warning:** {w}" for w in warnings] + [""]
    if not sl.shown:
        out += ["**No new matches today.**", ""]
    for i, e in enumerate(sl.shown, 1):
        j = e.job
        out += [
            f"## {i}. {j.title} · {j.company} ({e.score})",
            f"- **Location:** {j.location or 'not listed'} ({fmt_mode(j)})",
            f"- **Pay:** {fmt_pay(j)}",
            f"- **Posted:** {j.posted or 'unknown'} · **Source:** {j.source}",
            f"- **Why:** {e.reason}",
            f"- **Score:** {fmt_breakdown(e)}",
        ]
        if e.flags:
            out.append(f"- **Flags:** {', '.join(e.flags)}")
        out += [f"- **Link:** {j.url}", ""]
    out += ["## Not shortlisted", ""]
    any_listed = False
    for label, items, with_pay in not_shortlisted_sections(sl):
        if items:
            any_listed = True
            out.append(f"**{label} ({len(items)}):**")
            out += [f"- {_detail_line(e, with_pay)}" for e in items]
            out.append("")
    if not any_listed:
        out += ["None.", ""]
    notes = run_notes(sl)
    if notes:
        out += ["## Run notes", ""] + [f"- {n}" for n in notes] + [""]
    return "\n".join(out)


# --------------------------------------------------------------------------- email html

def render_email_html(sl: Shortlist) -> str:
    esc = html.escape
    cell = "padding:8px 10px;border-bottom:1px solid #e5e5e5;vertical-align:top;font-size:14px;"
    head = "padding:8px 10px;border-bottom:2px solid #333;text-align:left;font-size:13px;color:#555;"
    rows = []
    for i, e in enumerate(sl.shown, 1):
        j = e.job
        flags = f'<div style="color:#a15c00;font-size:12px;">{esc(", ".join(e.flags))}</div>' if e.flags else ""
        rows.append(
            f'<tr><td style="{cell}">{i}</td><td style="{cell}"><b>{e.score}</b></td>'
            f'<td style="{cell}"><a href="{esc(j.url, quote=True)}" style="color:#0b57d0;">{esc(j.title)}</a>'
            f'<div style="color:#555;">{esc(j.company)}</div></td>'
            f'<td style="{cell}">{esc(j.location or "not listed")}<div style="color:#555;">{esc(fmt_mode(j))}</div></td>'
            f'<td style="{cell}white-space:nowrap;">{esc(fmt_pay(j))}</td>'
            f'<td style="{cell}">{esc(e.reason)}{flags}</td></tr>'
        )
    table = (
        f'<table style="border-collapse:collapse;width:100%;"><tr><th style="{head}">#</th><th style="{head}">Score</th>'
        f'<th style="{head}">Role</th><th style="{head}">Location</th><th style="{head}">Pay</th>'
        f'<th style="{head}">Why</th></tr>{"".join(rows)}</table>'
        if rows else "<p><b>No new matches today.</b></p>"
    )
    counts = [(f"scored {sl.min_score}+ past the top {sl.max_shown}", len(sl.overflow)),
              ("over the per-company cap", len(sl.capped)),
              ("pay below floor", len(sl.below_floor)), (f"below {sl.min_score}", len(sl.below_threshold)),
              ("excluded companies", len(sl.excluded)), ("excluded role types", len(sl.excluded_roles)),
              ("above your level", len(sl.above_level))]
    not_shown = ", ".join(f"{n} {label}" for label, n in counts if n) or "none"
    notes = "".join(f"<li>{esc(n)}</li>" for n in run_notes(sl))
    notes_html = f'<p style="font-size:13px;color:#555;margin-bottom:4px;">Run notes:</p><ul style="font-size:13px;color:#555;">{notes}</ul>' if notes else ""
    return (
        '<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#1a1a1a;max-width:900px;">'
        f'<h2 style="margin:0 0 6px;">Job matches: {esc(sl.date)}</h2>'
        f'<p style="margin:0 0 14px;color:#555;font-size:14px;">{esc(run_summary(sl))}</p>'
        + "".join(f'<p style="margin:0 0 10px;color:#a15c00;font-size:14px;"><b>Warning:</b> {esc(w)}</p>'
                  for w in source_warnings(sl)) +
        f"{table}"
        f'<p style="font-size:13px;color:#555;margin-top:14px;">Not shortlisted: {esc(not_shown)}. Full list in the attached PDF.</p>'
        f"{notes_html}</div>"
    )


# --------------------------------------------------------------------------- CLI

def file_reference(path: pathlib.Path) -> str:
    """'sha256:<hex>:<abs path>', the form the Gmail connector accepts for attachments."""
    return f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}:{path.resolve()}"


def paths_for(day: str) -> dict[str, pathlib.Path]:
    new, out = paths.new_dir(), paths.shortlists_dir()
    return {
        "jobs": new / f"{day}.json",
        "scores": new / f"{day}-scores.json",
        "report": new / f"{day}-report.json",
        "md": out / f"{day}-job-matches.md",
        "pdf": out / f"{day}-job-matches.pdf",
        "html": new / f"{day}-email.html",
    }


def _cmd_keys(day: str) -> int:
    for j in load_jobs(paths_for(day)["jobs"]):
        print(f"{j.key()}\t{fmt_mode(j)}\t{fmt_pay(j)}")
    return 0


def _cmd_build(day: str, notes: list[str] | None = None) -> int:
    import render_pdf  # reportlab import only when building

    p = paths_for(day)
    criteria = yaml.safe_load(paths.require(paths.criteria()).read_text()) or {}
    report = json.loads(p["report"].read_text()) if p["report"].exists() else None
    jobs = load_jobs(p["jobs"])
    scores = json.loads(p["scores"].read_text()) if p["scores"].exists() else []
    try:
        sl = build(jobs, scores, criteria, day, report)
    except ScoreError as e:
        print(e, file=sys.stderr)
        return 1
    sl.notes = list(notes or [])
    p["md"].parent.mkdir(parents=True, exist_ok=True)
    p["md"].write_text(render_markdown(sl))
    p["html"].write_text(render_email_html(sl))
    render_pdf.render(sl, p["pdf"])
    for k in ("md", "pdf", "html"):
        print(f"wrote {paths.display(p[k])}")
    print(f"{len(sl.shown)} shortlisted; overflow {len(sl.overflow)}, capped {len(sl.capped)}, "
          f"below floor {len(sl.below_floor)}, "
          f"below threshold {len(sl.below_threshold)}, excluded {len(sl.excluded)}, "
          f"excluded roles {len(sl.excluded_roles)}, above level {len(sl.above_level)}")
    print(f"pdf attachment: {file_reference(p['pdf'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["keys", "build"])
    ap.add_argument("day", nargs="?", default=dt.date.today().isoformat(), help="YYYY-MM-DD (default today)")
    ap.add_argument("--note", action="append", default=[], help="build: extra line for the digest's run notes (repeatable)")
    args = ap.parse_args(argv)
    return _cmd_keys(args.day) if args.cmd == "keys" else _cmd_build(args.day, args.note)


if __name__ == "__main__":
    sys.exit(main())
