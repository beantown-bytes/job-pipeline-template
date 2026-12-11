"""Dedupe new jobs against user/seen_jobs.csv (paths.seen_jobs()).

Dedupe key = company|title|location, lowercased and trimmed (Job.key()).
`filter_new` runs every fetch; `mark_seen` runs only AFTER the shortlist is
delivered (AGENTS.md step 7), so a failed run never hides jobs.

CLI:
  python src/dedupe.py mark user/new/YYYY-MM-DD.json   # append that day's jobs to seen_jobs.csv
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import sys

import paths
from schema import Job

FIELDS = ["first_seen", "company", "title", "location", "url", "source", "status"]


def _row_key(row: dict) -> str:
    return Job(row.get("company") or "", row.get("title") or "", row.get("location") or "", "", "").key()


def load_seen_keys(seen_csv: str | pathlib.Path | None = None) -> set[str]:
    """Keys already surfaced. A missing file means nothing has been seen yet."""
    p = pathlib.Path(seen_csv or paths.seen_jobs())
    if not p.exists():
        return set()
    with p.open(newline="") as fh:
        return {_row_key(r) for r in csv.DictReader(fh)}


def filter_new(jobs: list[Job], seen_csv: str | pathlib.Path | None = None) -> list[Job]:
    """Jobs whose key isn't in seen_jobs.csv; within-batch duplicates dropped (first wins)."""
    seen = load_seen_keys(seen_csv)
    out: list[Job] = []
    for j in jobs:
        k = j.key()
        if k not in seen:
            seen.add(k)
            out.append(j)
    return out


def mark_seen(jobs: list[Job], seen_csv: str | pathlib.Path | None = None, day: dt.date | None = None) -> int:
    """Append jobs not already present. Returns the number of rows written."""
    p = pathlib.Path(seen_csv or paths.seen_jobs())
    seen = load_seen_keys(p)
    first_seen = (day or dt.date.today()).isoformat()
    rows = []
    for j in jobs:
        k = j.key()
        if k in seen:
            continue
        seen.add(k)
        rows.append({"first_seen": first_seen, "company": j.company.strip().lower(),
                     "title": j.title.strip().lower(), "location": j.location.strip().lower(),
                     "url": j.url, "source": j.source, "status": "seen"})
    if not rows:
        return 0
    new_file = not p.exists() or p.stat().st_size == 0
    if not new_file and not p.read_bytes().endswith(b"\n"):
        with p.open("a") as fh:
            fh.write("\n")
    with p.open("a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        if new_file:
            w.writeheader()
        w.writerows(rows)
    return len(rows)


def load_jobs(path: str | pathlib.Path) -> list[Job]:
    return [Job(**d) for d in json.loads(pathlib.Path(path).read_text())]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("mark", help="append a day's new jobs to seen_jobs.csv (after delivery)")
    m.add_argument("jobs_json")
    m.add_argument("--day", help="first_seen date (default: date in the filename, else today)")
    args = ap.parse_args(argv)
    path = pathlib.Path(args.jobs_json)
    day = args.day or path.stem[:10]
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        d = dt.date.today()
    n = mark_seen(load_jobs(path), paths.seen_jobs(), d)
    print(f"{n} jobs appended to {paths.display(paths.seen_jobs())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
