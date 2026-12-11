"""Offline tests for the hourly run-window check in src/run_daily.py."""
from __future__ import annotations

import datetime as dt
import pathlib
import sys
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

import dedupe  # noqa: E402
import run_daily  # noqa: E402
from schema import Job  # noqa: E402

ET = ZoneInfo("America/New_York")
CRITERIA = {"delivery": {"run_window": {"timezone": "America/New_York", "first_hour": 7, "last_hour": 14,
                                        "weekdays_only": True}}}


def at(day: str, hour: int, minute: int = 5) -> dt.datetime:
    d = dt.date.fromisoformat(day)
    return dt.datetime(d.year, d.month, d.day, hour, minute, tzinfo=ET)


class WindowStatus(unittest.TestCase):
    def check(self, now, delivered=False, criteria=CRITERIA):
        return run_daily.window_status(now, criteria, delivered)

    def test_weekday_hours(self):          # 2026-11-19 is a Thursday
        self.assertEqual(self.check(at("2026-11-19", 6, 59)), "outside-window")
        self.assertEqual(self.check(at("2026-11-19", 7, 0)), "run")
        self.assertEqual(self.check(at("2026-11-19", 13, 59)), "run")
        self.assertEqual(self.check(at("2026-11-19", 14, 0)), "last-check")
        self.assertEqual(self.check(at("2026-11-19", 14, 50)), "last-check")
        self.assertEqual(self.check(at("2026-11-19", 15, 0)), "outside-window")

    def test_weekend(self):
        self.assertEqual(self.check(at("2026-11-21", 9)), "outside-window")   # Saturday
        self.assertEqual(self.check(at("2026-11-22", 9)), "outside-window")   # Sunday
        no_weekday_rule = {"delivery": {"run_window": {"weekdays_only": False}}}
        self.assertEqual(self.check(at("2026-11-21", 9), criteria=no_weekday_rule), "run")

    def test_delivered_wins(self):
        self.assertEqual(self.check(at("2026-11-19", 9), delivered=True), "done")

    def test_converts_from_utc(self):
        utc_noon = dt.datetime(2026, 11, 19, 12, 30, tzinfo=dt.timezone.utc)   # 7:30 AM EST
        self.assertEqual(self.check(utc_noon), "run")
        utc_late = dt.datetime(2026, 11, 19, 20, 0, tzinfo=dt.timezone.utc)    # 3:00 PM EST
        self.assertEqual(self.check(utc_late), "outside-window")

    def test_defaults_when_unconfigured(self):
        self.assertEqual(self.check(at("2026-11-19", 14), criteria={}), "last-check")


class Sources(unittest.TestCase):
    ON = {"sources": {"jobspy": {"enabled": True}}}

    def test_l1_failure_does_not_fail_the_run(self):
        def broken(criteria, pool):
            raise RuntimeError("jobspy exploded")
        jobs, rep = run_daily.fetch_l1(self.ON, [], sweep=broken)
        self.assertEqual(jobs, [])
        self.assertEqual(rep["status"], "error: RuntimeError: jobspy exploded")

    def test_l1_disabled(self):
        self.assertEqual(run_daily.fetch_l1({}, [])[1]["status"], "disabled")

    def test_company_board_record_wins_dedupe_tie(self):
        l2 = Job("Acme", "Senior Product Marketing Manager", "Austin, TX", "https://acme/1", "ats:greenhouse")
        l1 = Job("Acme", "Senior Product Marketing Manager", "Austin, TX", "https://indeed/1", "jobspy:indeed")
        with self.subTest("merge order"):
            new = dedupe.filter_new(run_daily.merge([l2], [l1]), seen_csv="/nonexistent/seen.csv")
            self.assertEqual([j.source for j in new], ["ats:greenhouse"])


if __name__ == "__main__":
    unittest.main()
