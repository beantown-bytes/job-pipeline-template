"""Offline tests for src/dedupe.py and fetch_ats.update_last_match."""
from __future__ import annotations

import csv
import datetime as dt
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

import dedupe  # noqa: E402
import fetch_ats  # noqa: E402
from schema import Job  # noqa: E402

HEADER = "first_seen,company,title,location,url,source,status\n"


def read_rows(path: pathlib.Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def job(company="Acme", title="Senior Product Marketing Manager", location="Austin, TX", url="https://x/1"):
    return Job(company, title, location, url, "ats:greenhouse")


class Dedupe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = pathlib.Path(self.tmp.name) / "seen.csv"
        self.csv.write_text(HEADER + '2026-11-16,acme,senior product marketing manager,"austin, tx",https://x/0,indeed_connector,seen\n')

    def tearDown(self):
        self.tmp.cleanup()

    def test_filter_new_case_and_whitespace_insensitive(self):
        jobs = [job(company=" ACME ", title="Senior Product Marketing Manager "), job(title="Principal PMM")]
        self.assertEqual([j.title for j in dedupe.filter_new(jobs, self.csv)], ["Principal PMM"])

    def test_filter_new_drops_batch_duplicates(self):
        jobs = [job(title="Principal PMM", url="a"), job(title="principal pmm", url="b")]
        self.assertEqual([j.url for j in dedupe.filter_new(jobs, self.csv)], ["a"])

    def test_missing_csv_means_nothing_seen(self):
        self.assertEqual(len(dedupe.filter_new([job()], self.csv.with_name("nope.csv"))), 1)

    def test_mark_seen_appends_lowercased_and_skips_existing(self):
        n = dedupe.mark_seen([job(), job(company="Beta", location="Remote - US")], self.csv, dt.date(2026, 11, 18))
        self.assertEqual(n, 1)
        rows = read_rows(self.csv)
        self.assertEqual(rows[-1], {"first_seen": "2026-11-18", "company": "beta", "title": "senior product marketing manager",
                                    "location": "remote - us", "url": "https://x/1", "source": "ats:greenhouse",
                                    "status": "seen"})
        self.assertEqual(dedupe.mark_seen([job(company="Beta", location="Remote - US")], self.csv), 0)
        self.assertEqual(dedupe.filter_new([job(company="beta", location="remote - us")], self.csv), [])

    def test_mark_seen_handles_missing_trailing_newline(self):
        self.csv.write_text(HEADER.rstrip("\n"))
        dedupe.mark_seen([job()], self.csv)
        self.assertEqual(len(read_rows(self.csv)), 1)

    def test_load_jobs_round_trip(self):
        p = pathlib.Path(self.tmp.name) / "2026-11-18.json"
        import json
        p.write_text(json.dumps([job().to_dict()]))
        self.assertEqual(dedupe.load_jobs(p)[0].key(), job().key())


class LastMatch(unittest.TestCase):
    def test_updates_only_matching_lines_and_keeps_comments(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "companies.yaml"
            p.write_text(
                "# header comment\ncompanies:\n  # --- Austin area\n"
                '  - {company: "Initech", ats: "greenhouse:initech", added: 2026-11-17, verified: 2026-11-17, last_match: null, note: "a, b"}\n'
                '  - {company: "Globex", ats: "ashby:globex", added: 2026-11-17, verified: 2026-11-17, last_match: 2026-11-17, note: "c"}\n'
            )
            n = fetch_ats.update_last_match({"ashby:globex", "lever:none"}, dt.date(2026, 11, 18), p)
            self.assertEqual(n, 1)
            text = p.read_text()
            self.assertIn("# header comment", text)
            self.assertIn("# --- Austin area", text)
            self.assertIn('ats: "greenhouse:initech", added: 2026-11-17, verified: 2026-11-17, last_match: null, note: "a, b"', text)
            self.assertIn('ats: "ashby:globex", added: 2026-11-17, verified: 2026-11-17, last_match: 2026-11-18, note: "c"', text)
            pool = fetch_ats.load_pool(p)
            self.assertEqual(str(pool[1]["last_match"]), "2026-11-18")


if __name__ == "__main__":
    unittest.main()
