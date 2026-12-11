"""Orchestrate L1 + L2 fetch and dedupe -> user/new/YYYY-MM-DD.json.

Also writes user/new/YYYY-MM-DD-report.json (per-board status + counts) and
updates `last_match` in user/companies.yaml for boards with matching roles.
(user/ = paths.home(): $JOB_PIPELINE_HOME, or <repo>/user.)

Scoring, the PDF, the Project doc and the email
are handled by the agent in the scheduled run (see AGENTS.md). Jobs are NOT
marked seen here: `python src/dedupe.py mark ...` runs after delivery.

  python src/run_daily.py            # exits early if today's digest was already delivered
  python src/run_daily.py --force
  python src/run_daily.py --check    # prints run | last-check | done | outside-window; fetches nothing
                                     # (invalid-config[-last-check] + problems, exit 1, when the config is
                                     # broken and a run is due: see validate_config.py)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
from zoneinfo import ZoneInfo

import dedupe
import deliver
import fetch_ats
import fetch_jobspy
import paths
import validate_config
from schema import Job


def delivered_marker(day: dt.date) -> pathlib.Path:
    """Written once the digest is delivered (AGENTS.md step 6; deliver.delivered_marker has the details)."""
    return deliver.delivered_marker(day.isoformat())


DEFAULT_WINDOW = {"timezone": "America/New_York", "first_hour": 7, "last_hour": 14, "weekdays_only": True}


def window_status(now: dt.datetime, criteria: dict, delivered: bool) -> str:
    """What the hourly scheduled check should do (the scheduler can't limit hours itself).

    `now` must be timezone-aware. Returns:
      done            today's digest was already delivered
      outside-window  weekend or outside first_hour..last_hour (ET): do nothing
      last-check      the last check of the day: run, and on failure send the "run failed" note
      run             run normally; on failure the next hourly check retries
    """
    cfg = {**DEFAULT_WINDOW, **((criteria.get("delivery") or {}).get("run_window") or {})}
    local = now.astimezone(ZoneInfo(cfg["timezone"]))
    if delivered:
        return "done"
    if cfg["weekdays_only"] and local.weekday() >= 5:
        return "outside-window"
    if not cfg["first_hour"] <= local.hour <= cfg["last_hour"]:
        return "outside-window"
    return "last-check" if local.hour == cfg["last_hour"] else "run"


def fetch_l1(criteria: dict, pool: list[dict], sweep=fetch_jobspy.sweep) -> tuple[list[Job], dict]:
    """The broad sweep is best-effort: any failure is reported and the run continues on L2 alone."""
    cfg = (criteria.get("sources") or {}).get("jobspy") or {}
    if not cfg.get("enabled"):
        return [], {"status": "disabled", "kept": 0}
    try:
        return sweep(criteria, pool)
    except Exception as e:
        return [], {"status": f"error: {type(e).__name__}: {e}", "kept": 0}


def fetch_l2(criteria: dict, pool: list[dict], day: dt.date) -> tuple[list[Job], list[dict]]:
    cfg = (criteria.get("sources") or {}).get("ats_feeds") or {}
    if not cfg.get("enabled"):
        return [], []
    return fetch_ats.fetch_pool(pool, criteria, today=day)


def merge(l2_jobs: list[Job], l1_jobs: list[Job]) -> list[Job]:
    """Company-board records first: on a dedupe-key tie (first wins) they keep the full
    description and structured pay."""
    return l2_jobs + l1_jobs


def check(now: dt.datetime, delivered: bool) -> int:
    """The hourly check: validate the config first, then print the window status (exit 0).

    A broken config only matters when a run is due: then print `invalid-config` (or
    `invalid-config-last-check`, so the runner can send the "run failed" note) and the problems, exit 1.
    If the window itself can't be worked out (e.g. a bad time zone), it's `invalid-config` too.
    """
    criteria = fetch_ats.load_criteria()
    fetch_ats.load_pool()                          # a missing companies.yaml still stops the check
    found = validate_config.problems(criteria)
    try:
        status = window_status(now, criteria if isinstance(criteria, dict) else {}, delivered)
    except Exception:  # noqa: BLE001 - an unusable run_window is itself a config problem (listed in `found`)
        status = "run"
    if not found or status in ("done", "outside-window"):
        print(status)
        return 0
    print("invalid-config-last-check" if status == "last-check" else "invalid-config")
    print("\n".join(found))
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="run even if today's shortlist exists")
    ap.add_argument("--check", action="store_true",
                    help="print run | last-check | done | outside-window (or invalid-config...) and exit (no fetching)")
    args = ap.parse_args(argv)

    day = dt.date.today()
    today = day.isoformat()
    marker = delivered_marker(day)
    if args.check:
        return check(dt.datetime.now(dt.timezone.utc), marker.exists())
    if marker.exists() and not args.force:
        print(f"already delivered today ({paths.display(marker)}); nothing to do (use --force)")
        return 0

    criteria = fetch_ats.load_criteria()
    pool = fetch_ats.load_pool()
    found = validate_config.problems(criteria)   # fail before any fetching, not halfway
    if found:
        print("\n".join(f"config error: {p}" for p in found), file=sys.stderr)
        return 2
    l2_jobs, l2_report = fetch_l2(criteria, pool, day)
    l1_jobs, l1_report = fetch_l1(criteria, pool)
    fetched = merge(l2_jobs, l1_jobs)
    new = dedupe.filter_new(fetched)

    matched_boards = {r["ats"] for r in l2_report if r.get("kept")}
    updated = fetch_ats.update_last_match(matched_boards, day) if matched_boards else 0

    out_dir = paths.new_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{today}.json"
    out.write_text(json.dumps([j.to_dict() for j in new], indent=2) + "\n")
    report = {
        "date": today,
        "l1": l1_report,
        "l2": {
            "boards": len(l2_report),
            "ok": sum(r["status"] == "ok" for r in l2_report),
            "errors": [r for r in l2_report if r["status"] == "error"],
            "blocked": [r for r in l2_report if r["status"] == "blocked"],
            "postings_scanned": sum(r["total"] for r in l2_report),
            "kept": len(l2_jobs),
            "per_board": l2_report,
        },
        "fetched": len(fetched),
        "new": len(new),
        "already_seen_or_duplicate": len(fetched) - len(new),
        "last_match_updated": updated,
        "pool_warnings": validate_config.warnings(pool),   # shown in the digest's run notes; never fatal
    }
    (out_dir / f"{today}-report.json").write_text(json.dumps(report, indent=2) + "\n")

    l1, l2 = report["l1"], report["l2"]
    print(f"L1: {l1['status']}: {l1.get('ok', 0)}/{l1.get('searches', 0)} searches ok, "
          f"{l1.get('postings_scanned', 0)} postings scanned, {l1.get('in_pool', 0)} from pool companies, "
          f"{len(l1_jobs)} kept, {len(l1.get('errors') or [])} errors, "
          f"{len(l1.get('blocked') or [])} sites blocked, {l1.get('seconds', 0)}s.")
    print(f"L2: {l2['ok']}/{len(l2_report)} boards ok, {l2['postings_scanned']} postings scanned, "
          f"{len(l2_jobs)} kept, {len(l2['errors'])} errors, {len(l2['blocked'])} blocked.")
    print(f"{len(new)} new jobs ({report['already_seen_or_duplicate']} already seen) -> {paths.display(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
