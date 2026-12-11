"""Tests for src/validate_config.py and how run_daily.py uses it."""
from __future__ import annotations

import copy
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import paths  # noqa: E402
import validate_config as vc  # noqa: E402

VALID = {
    "search": {
        "titles": {"primary": ["Senior Data Engineer"]},
        "locations": [{"name": "Austin, TX", "distance_miles": 25, "mode": ["hybrid"]},
                      {"name": "Remote (US)", "mode": ["remote"]}],
        "home_area": {"state": "TX", "towns": ["Austin", "Round Rock"]},
        "ats_title_keywords": ["data engineer"],
        "salary_floor_usd": 150000,
        "salary_target_usd": 180000,
        "max_posting_age_days": 60,
    },
    "profile": {"field": "data engineering", "skills": {"primary": ["SQL", "Spark"]}},
    "scoring": {"title_fit": 25, "skills_match": 25, "seniority": 15, "location_mode": 15, "comp": 10,
                "company_fit": 10, "shortlist_min_score": 60, "shortlist_max": 15, "shortlist_max_per_company": 3},
    "delivery": {"email_to": "me@example.com", "launchd_label": "local.job-pipeline",
                 "run_window": {"timezone": "America/Chicago", "first_hour": 7, "last_hour": 14,
                                "weekdays_only": True}},
    "sources": {"jobspy": {"enabled": True, "sites": ["indeed"], "linkedin": False, "queries": ["data engineer"],
                           "max_requests_per_site": 20},
                "ats_feeds": {"providers": ["greenhouse", "lever", "ashby"]}},
}
POOL = [{"company": "Acme", "ats": "greenhouse:acme"}, {"company": "Beta", "ats": "ashby:beta"}]


def broken(path: str, value=None, delete: bool = False) -> dict:
    """VALID with one setting changed (dotted path) or removed."""
    c = copy.deepcopy(VALID)
    *parents, last = path.split(".")
    node = c
    for p in parents:
        node = node[p]
    if delete:
        node.pop(last)
    else:
        node[last] = value
    return c


class Valid(unittest.TestCase):
    def test_minimal_config_has_no_problems(self):
        self.assertEqual(vc.problems(VALID), [])

    @unittest.skipUnless(paths.criteria().exists(), "no user/criteria.yaml here")
    def test_this_instance_passes(self):
        from fetch_ats import load_criteria, load_pool
        self.assertEqual(vc.problems(load_criteria()), [])
        self.assertEqual(vc.warnings(load_pool()), [])


class EachCheck(unittest.TestCase):
    def assertProblem(self, criteria, pool, needle):
        found = vc.problems(criteria) + vc.warnings(pool)
        self.assertTrue(any(needle in p for p in found), f"{needle!r} not in {found}")

    def test_search(self):
        self.assertProblem(broken("search.titles", {"primary": []}), POOL, "search.titles.primary")
        self.assertProblem(broken("search.home_area", delete=True), POOL, "search.home_area needs `state`")
        self.assertProblem(broken("search.ats_title_keywords", []), POOL, "search.ats_title_keywords")
        self.assertProblem(broken("search.locations", []), POOL, "search.locations:")
        self.assertProblem(broken("search.locations", [{"mode": ["hybrid"]}]), POOL, "search.locations[0].name")
        self.assertProblem(broken("search.locations", [{"name": "X", "mode": ["office"]}]), POOL,
                           "search.locations[0].mode")
        self.assertProblem(broken("search.salary_floor_usd", "150k"), POOL, "search.salary_floor_usd")
        self.assertProblem(broken("search.salary_floor_usd", 200000), POOL, "is above salary_target_usd")
        self.assertProblem(broken("search.max_posting_age_days", 0), POOL, "search.max_posting_age_days")

    def test_profile(self):
        self.assertProblem(broken("profile.field", ""), POOL, "profile.field")
        self.assertProblem(broken("profile.skills", {"primary": []}), POOL, "profile.skills.primary")
        self.assertProblem(broken("profile.excluded_role_types", "sales"), POOL, "profile.excluded_role_types")
        self.assertProblem(broken("profile.excluded_role_types", ["sales", " "]), POOL, "profile.excluded_role_types")
        for ok in (["sales", "IT support"], []):
            self.assertEqual(vc.problems(broken("profile.excluded_role_types", ok)), [])

    def test_levels_above(self):
        levels = {"target": ["Senior", "Staff"], "stretch": ["Principal"]}
        self.assertProblem(broken("profile.levels", ["Senior"]), POOL, "profile.levels: a mapping")
        self.assertProblem(broken("profile.levels", {**levels, "above": "Director"}), POOL, "profile.levels.above")
        self.assertProblem(broken("profile.levels", {**levels, "above": ["Director", " "]}), POOL,
                           "profile.levels.above")
        self.assertProblem(broken("profile.levels", {**levels, "above": ["principal", "VP"]}), POOL,
                           "profile.levels.above: ['principal'] also in target or stretch")
        for ok in (["Director", "VP"], [], None):
            self.assertEqual(vc.problems(broken("profile.levels", {**levels, "above": ok})), [])
        self.assertEqual(vc.problems(broken("profile.levels", levels)), [])

    def test_scoring(self):
        self.assertProblem(broken("scoring.comp", 20), POOL, "weights add up to 110, not 100")
        self.assertProblem(broken("scoring.comp", -10), POOL, "whole numbers 0 or more")
        self.assertProblem(broken("scoring.skills_match", delete=True), POOL, "missing ['skills_match']")
        self.assertProblem(broken("scoring.shortlist_min_score", 101), POOL, "scoring.shortlist_min_score")
        self.assertProblem(broken("scoring.shortlist_max", 0), POOL, "scoring.shortlist_max:")
        self.assertProblem(broken("scoring.shortlist_max_per_company", 0), POOL, "scoring.shortlist_max_per_company")

    def test_delivery(self):
        self.assertProblem(broken("delivery.email_to", "me at example"), POOL, "delivery.email_to")
        self.assertProblem(broken("delivery.email_to", "a@example.com, b@example.org"), POOL, "delivery.email_to")
        self.assertProblem(broken("delivery.run_window.timezone", delete=True), POOL, "timezone: required")
        self.assertProblem(broken("delivery.run_window.timezone", "Eastern"), POOL, "not an IANA time zone")
        self.assertProblem(broken("delivery.run_window.first_hour", 15), POOL, "first_hour <= last_hour")
        self.assertProblem(broken("delivery.run_window.weekdays_only", "yes"), POOL, "weekdays_only")
        self.assertProblem(broken("delivery.launchd_label", "has space"), POOL, "delivery.launchd_label")
        self.assertProblem(broken("delivery.method", "fax"), POOL, "delivery.method 'fax': use one of")
        self.assertProblem(broken("delivery.project_doc_name", ""), POOL, "delivery.project_doc_name")

    def test_delivery_methods(self):
        for method in ("agent-email", "local-only"):
            self.assertEqual(vc.problems(broken("delivery.method", method)), [])
        smtp = broken("delivery.method", "smtp")
        full = {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587", "SMTP_USER": "me@example.com",
                "SMTP_PASSWORD": "app-password", "SMTP_SECURITY": "starttls"}
        with mock.patch.object(vc.deliver, "smtp_env", return_value=full):
            self.assertEqual(vc.problems(smtp), [])
        with mock.patch.object(vc.deliver, "smtp_env", return_value={"SMTP_HOST": "smtp.example.com"}):
            found = vc.problems(smtp)
        self.assertEqual(sorted(p.split(" is not set")[0] for p in found),
                         ["delivery.method smtp: SMTP_PASSWORD", "delivery.method smtp: SMTP_PORT",
                          "delivery.method smtp: SMTP_USER"])

    def test_git_commit_daily(self):
        for value in (True, False):
            self.assertEqual(vc.problems({**copy.deepcopy(VALID), "git": {"commit_daily": value}}), [])
        self.assertEqual(vc.problems({**copy.deepcopy(VALID), "git": {}}), [])      # left out = false
        self.assertProblem({**copy.deepcopy(VALID), "git": {"commit_daily": "yes"}}, POOL, "git.commit_daily")

    def test_sources(self):
        self.assertProblem(broken("sources.jobspy.sites", ["indeed", "monster"]), POOL, "unknown ['monster']")
        self.assertProblem(broken("sources.jobspy.sites", ["indeed", "linkedin"]), POOL, "linkedin is false")
        self.assertProblem(broken("sources.jobspy.max_requests_per_site", 0), POOL, "max_requests_per_site")
        self.assertProblem(broken("sources.ats_feeds.providers", ["greenhouse", "workday"]), POOL, "['workday']")
        no_queries = broken("sources.jobspy.queries", [])
        no_queries["search"]["titles"]["primary"] = []
        self.assertProblem(no_queries, POOL, "sources.jobspy.queries")
        off = broken("sources.jobspy.sites", ["monster"])
        off["sources"]["jobspy"]["enabled"] = False
        self.assertFalse(any("monster" in p for p in vc.problems(off)))   # disabled: not checked

    def test_pool_entries_are_warnings_not_problems(self):
        # The daily run edits companies.yaml itself; a bad entry only breaks that board, so never fatal.
        self.assertEqual(vc.problems(VALID), [])
        self.assertProblem(VALID, [{"company": "Acme", "ats": "workday:acme"}], "entry 1 (Acme): bad ats")
        self.assertProblem(VALID, [{"ats": "greenhouse:acme"}], "entry 1: company name missing")
        self.assertProblem(VALID, POOL + [{"company": "Acme again", "ats": "Greenhouse:acme"}],
                           "ats Greenhouse:acme is already entry 1")

    def test_renamed_keys(self):
        old = broken("search.commutable_towns", ["Austin"])
        old["scoring"]["stack_match"] = 25
        old["search"]["exclude_role_types"] = ["sales"]
        found = vc.problems(old)
        self.assertTrue(any("search.exclude_role_types is no longer used: use profile.excluded_role_types" in p
                            for p in found))
        self.assertTrue(any("search.commutable_towns is no longer used: use search.home_area" in p for p in found))
        self.assertTrue(any("scoring.stack_match is no longer used: use scoring.skills_match" in p for p in found))

    def test_every_problem_is_reported(self):
        c = broken("scoring.comp", 20)
        c["delivery"]["email_to"] = ""
        c["profile"]["field"] = ""
        self.assertGreaterEqual(len(vc.problems(c)), 3)
        self.assertEqual(len(vc.warnings(POOL + [{"company": "X", "ats": "nope"}])), 1)

    def test_not_a_mapping(self):
        self.assertEqual(len(vc.problems(["a", "list"])), 1)


class ExampleLeftovers(unittest.TestCase):
    """A user file that still has its template's EXAMPLE ONLY note: onboarding isn't finished."""

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = pathlib.Path(home.name)
        patcher = mock.patch.dict(os.environ, {paths.ENV: home.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_names_each_file_with_the_note(self):
        (self.home / "criteria.yaml").write_text("# EXAMPLE ONLY: a fictional person\nsearch: {}\n")
        (self.home / "resume.md").write_text("# Master Resume\n\n> EXAMPLE ONLY: a fictional person\n")
        (self.home / "search-profile.md").write_text("# Search Profile\n\nMy own words.\n")
        found = vc.example_leftovers()
        self.assertEqual(len(found), 2, found)
        self.assertIn("criteria.yaml still has the template's EXAMPLE ONLY note", found[0])
        self.assertIn("resume.md still has the template's EXAMPLE ONLY note", found[1])

    def test_missing_or_finished_files_are_fine(self):
        self.assertEqual(vc.example_leftovers(), [])
        (self.home / "company-criteria.md").write_text("# Company pool criteria\n\nAn example: mid-size.\n")
        self.assertEqual(vc.example_leftovers(), [])

    def test_cli_warns_without_failing(self):
        (self.home / "criteria.yaml").write_text(yaml.safe_dump(VALID))
        (self.home / "companies.yaml").write_text("# EXAMPLE ONLY: a small pool\n" + yaml.safe_dump({"companies": POOL}))
        out = subprocess.run([sys.executable, "src/validate_config.py"], cwd=ROOT, env=dict(os.environ),
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("warning: ", out.stdout)
        self.assertIn("companies.yaml still has the template's EXAMPLE ONLY note", out.stdout)
        self.assertIn("1 warning(s) above, not blocking", out.stdout)


class Commands(unittest.TestCase):
    """The CLI and run_daily.py, against a temp JOB_PIPELINE_HOME."""

    def run_cmd(self, criteria, *args, pool=None) -> subprocess.CompletedProcess:
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        d = pathlib.Path(self.home.name)
        (d / "criteria.yaml").write_text(yaml.safe_dump(criteria))
        (d / "companies.yaml").write_text(yaml.safe_dump({"companies": POOL if pool is None else pool}))
        return subprocess.run([sys.executable, *args], cwd=ROOT, env={**os.environ, paths.ENV: str(d)},
                              capture_output=True, text=True, timeout=60)

    def test_cli_ok_and_problems(self):
        ok = self.run_cmd(VALID, "src/validate_config.py")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("config ok", ok.stdout)
        bad = self.run_cmd(broken("scoring.comp", 20), "src/validate_config.py")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("weights add up to 110, not 100", bad.stdout)
        self.assertNotIn("Traceback", bad.stderr)

    def test_cli_pool_warnings_do_not_fail(self):
        out = self.run_cmd(VALID, "src/validate_config.py", pool=POOL + [{"company": "Dup", "ats": "greenhouse:acme"}])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("warning: companies.yaml entry 3 (Dup): ats greenhouse:acme is already entry 1", out.stdout)
        self.assertIn("1 warning(s) above, not blocking", out.stdout)

    def test_check_ignores_pool_warnings(self):
        always_due = broken("delivery.run_window", {"timezone": "UTC", "first_hour": 0, "last_hour": 23,
                                                    "weekdays_only": False})
        out = self.run_cmd(always_due, "src/run_daily.py", "--check", pool=[{"company": "Bad", "ats": "nope"}])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(out.stdout.strip(), ("run", "last-check"))

    def test_check_reports_invalid_config_when_a_run_is_due(self):
        always_due = broken("delivery.run_window", {"timezone": "UTC", "first_hour": 0, "last_hour": 23,
                                                    "weekdays_only": False})
        always_due["scoring"]["comp"] = 20
        out = self.run_cmd(always_due, "src/run_daily.py", "--check")
        self.assertEqual(out.returncode, 1, out.stderr)
        lines = out.stdout.splitlines()
        self.assertIn(lines[0], ("invalid-config", "invalid-config-last-check"))
        self.assertIn("scoring: weights add up to 110, not 100", lines[1:])
        self.assertNotIn("Traceback", out.stderr)

    def test_check_with_a_bad_timezone_is_invalid_config(self):
        out = self.run_cmd(broken("delivery.run_window.timezone", "Mars/Olympus"), "src/run_daily.py", "--check")
        self.assertEqual((out.returncode, out.stdout.splitlines()[0]), (1, "invalid-config"), out.stderr)

    def test_check_stays_quiet_when_nothing_is_due(self):
        never_due = broken("delivery.run_window", {"timezone": "UTC", "first_hour": 0, "last_hour": 0,
                                                   "weekdays_only": True})
        never_due["scoring"]["comp"] = 20
        out = self.run_cmd(never_due, "src/run_daily.py", "--check")
        # Due only in the 00:00 UTC hour of a weekday; any other time it's outside the window.
        if out.stdout.strip() != "outside-window":
            self.skipTest("running in the one hour this window is open")
        self.assertEqual(out.returncode, 0)

    def test_fetch_stops_before_fetching(self):
        out = self.run_cmd(broken("scoring.comp", 20), "src/run_daily.py", "--force")
        self.assertEqual(out.returncode, 2, out.stderr)
        self.assertIn("config error: scoring: weights add up to 110, not 100", out.stderr)
        self.assertFalse((pathlib.Path(self.home.name) / "new").exists())


if __name__ == "__main__":
    unittest.main()
