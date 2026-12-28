"""Tests for src/prune_logs.py: keeping user/logs/ to the last N days."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import prune_logs  # noqa: E402

TODAY = dt.date(2026, 12, 28)          # 7 days: lines and run logs dated 2026-12-21 or later stay


class KeptLines(unittest.TestCase):
    OLDEST = dt.date(2026, 12, 21)

    def test_old_lines_go_and_recent_ones_stay(self):
        lines = ["2026-12-18 09:05:05 check=done\n", "2026-12-21 07:05:04 check=run\n",
                 "2026-12-28 09:16:24 agent exited 0\n"]
        self.assertEqual(prune_logs.kept_lines(lines, self.OLDEST), lines[1:])

    def test_undated_lines_go_with_the_dated_line_above(self):
        lines = ["2026-12-18 09:05:05 check failed:\n", "Traceback (most recent call last):\n",
                 "2026-12-22 07:05:04 check=run\n", "  extra output\n"]
        self.assertEqual(prune_logs.kept_lines(lines, self.OLDEST), lines[2:])

    def test_leading_undated_lines_take_the_first_date(self):
        lines = ["launchd: starting\n", "2026-12-18 09:05:05 check=done\n", "2026-12-22 07:05:04 check=run\n"]
        self.assertEqual(prune_logs.kept_lines(lines, self.OLDEST), lines[2:])

    def test_a_file_with_no_dates_is_kept_whole(self):
        lines = ["some tool's output\n", "more\n"]
        self.assertEqual(prune_logs.kept_lines(lines, self.OLDEST), lines)

    def test_a_date_like_but_invalid_line_is_undated(self):
        lines = ["2026-12-18 09:05:05 check=done\n", "2026-13-45 not a date\n", "2026-12-22 07:05:04 run\n"]
        self.assertEqual(prune_logs.kept_lines(lines, self.OLDEST), lines[2:])


class Prune(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.logs = pathlib.Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name: str, text: str = "x\n") -> pathlib.Path:
        path = self.logs / name
        path.write_text(text)
        return path

    def names(self) -> list[str]:
        return sorted(p.name for p in self.logs.iterdir())

    def test_old_run_logs_are_deleted_by_the_date_in_their_name(self):
        self.write("2026-12-20-0905.log")
        self.write("2026-12-21-0705.log")
        self.write("2026-12-28-0905.log")
        result = prune_logs.prune(self.logs, TODAY, 7)
        self.assertEqual(result.deleted, ["2026-12-20-0905.log"])
        self.assertEqual(self.names(), ["2026-12-21-0705.log", "2026-12-28-0905.log"])

    def test_line_logs_are_trimmed_in_place(self):
        runs = self.write("runs.log", "2026-12-18 09:05:05 check=done\n2026-12-22 07:05:04 check=run\n")
        result = prune_logs.prune(self.logs, TODAY, 7)
        self.assertEqual(runs.read_text(), "2026-12-22 07:05:04 check=run\n")
        self.assertEqual(result.trimmed, {"runs.log": (1, 2)})
        self.assertEqual(self.names(), ["runs.log"])            # no temp file left behind

    def test_launchd_and_cron_logs_are_line_logs_too(self):
        for name in ("launchd.log", "cron.log"):
            self.write(name, "2026-12-01 07:05:00 check=run\n2026-12-28 07:05:00 check=run\n")
        result = prune_logs.prune(self.logs, TODAY, 7)
        self.assertEqual(sorted(result.trimmed), ["cron.log", "launchd.log"])

    def test_other_files_are_never_touched(self):
        (self.logs / ".run.lock").mkdir()
        self.write("notes.txt", "2026-11-01 old\n")
        self.write("2026-11-01-0905.txt")
        prune_logs.prune(self.logs, TODAY, 7)
        self.assertEqual(self.names(), [".run.lock", "2026-11-01-0905.txt", "notes.txt"])

    def test_nothing_old_changes_nothing(self):
        runs = self.write("runs.log", "2026-12-27 07:05:04 check=run\n")
        before = runs.stat().st_mtime_ns
        result = prune_logs.prune(self.logs, TODAY, 7)
        self.assertEqual((result.deleted, result.trimmed), ([], {}))
        self.assertEqual(runs.stat().st_mtime_ns, before)

    def test_zero_days_keeps_everything(self):
        self.write("2020-01-01-0905.log")
        self.write("runs.log", "2020-01-01 07:05:04 check=run\n")
        result = prune_logs.prune(self.logs, TODAY, 0)
        self.assertEqual((result.deleted, result.trimmed), ([], {}))
        self.assertEqual(self.names(), ["2020-01-01-0905.log", "runs.log"])

    def test_dry_run_reports_without_changing(self):
        self.write("2026-12-01-0905.log")
        self.write("runs.log", "2026-12-01 07:05:04 check=run\n2026-12-28 07:05:04 check=run\n")
        result = prune_logs.prune(self.logs, TODAY, 7, dry_run=True)
        self.assertEqual(result.lines(dry_run=True), [
            "would delete 2026-12-01-0905.log",
            "would trim runs.log: 1 of 2 lines older than 2026-12-21"])
        self.assertEqual(self.names(), ["2026-12-01-0905.log", "runs.log"])
        self.assertIn("2026-12-01", (self.logs / "runs.log").read_text())

    def test_missing_logs_folder_is_fine(self):
        result = prune_logs.prune(self.logs / "nope", TODAY, 7)
        self.assertEqual((result.deleted, result.trimmed), ([], {}))


class Summary(unittest.TestCase):
    def test_one_line_for_runs_log(self):
        result = prune_logs.Pruned(oldest=dt.date(2026, 12, 21), deleted=["a.log", "b.log"],
                                   trimmed={"runs.log": (12, 40)})
        self.assertEqual(result.summary(7), "logs older than 7 days: 2 run logs deleted; runs.log trimmed (12 lines)")

    def test_one_run_log_is_singular(self):
        result = prune_logs.Pruned(oldest=dt.date(2026, 12, 21), deleted=["a.log"])
        self.assertEqual(result.summary(7), "logs older than 7 days: 1 run log deleted")

    def test_nothing_pruned_is_an_empty_summary(self):
        self.assertEqual(prune_logs.Pruned(oldest=dt.date(2026, 12, 21)).summary(7), "")


class Main(unittest.TestCase):
    def run_main(self, *args: str, home: pathlib.Path) -> str:
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"JOB_PIPELINE_HOME": str(home)}), contextlib.redirect_stdout(out):
            self.assertEqual(prune_logs.main(list(args)), 0)
        return out.getvalue()

    def test_uses_the_user_logs_folder_and_prints_the_summary(self):
        with tempfile.TemporaryDirectory() as d:
            logs = pathlib.Path(d) / "logs"
            logs.mkdir()
            old = (dt.date.today() - dt.timedelta(days=30)).isoformat()
            (logs / f"{old}-0905.log").write_text("x\n")
            self.assertEqual(self.run_main("--summary", home=pathlib.Path(d)),
                             "logs older than 7 days: 1 run log deleted\n")
            self.assertEqual(list(logs.iterdir()), [])

    def test_summary_prints_nothing_when_nothing_changes(self):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "logs").mkdir()
            self.assertEqual(self.run_main("--summary", home=pathlib.Path(d)), "")

    def test_negative_days_is_an_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            prune_logs.main(["--days", "-1"])


if __name__ == "__main__":
    unittest.main()
