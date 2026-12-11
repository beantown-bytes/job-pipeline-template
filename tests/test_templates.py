"""templates/: an example of every per-user file, for a fictional persona, valid as shipped.

Onboarding (docs/onboarding.md) copies these into user/ (dropping ".example" from the names) and rewrites them.
They are a starting point, not a config to run unchanged, but they must pass the same checks a real one does.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import dedupe  # noqa: E402
import onboard  # noqa: E402
import paths  # noqa: E402
import validate_config as vc  # noqa: E402

TEMPLATES = ROOT / "templates"
PER_USER_FILES = (paths.criteria, paths.companies, paths.company_criteria, paths.resume, paths.search_profile,
                  paths.seen_jobs)


def load(name: str):
    return yaml.safe_load((TEMPLATES / name).read_text())


class Templates(unittest.TestCase):
    def test_every_per_user_file_has_an_example(self):
        self.assertEqual(sorted(onboard.EXAMPLES), sorted(fn().name for fn in PER_USER_FILES))
        for name in onboard.EXAMPLES.values():
            self.assertTrue((TEMPLATES / name).is_file(), f"templates/{name} is missing")

    def test_criteria_example_passes_validation(self):
        self.assertEqual(vc.problems(load("criteria.example.yaml")), [])

    def test_criteria_example_sweeps_indeed_only_and_sends_nothing(self):
        criteria = load("criteria.example.yaml")
        jobspy = criteria["sources"]["jobspy"]
        self.assertEqual(jobspy["sites"], ["indeed"])
        self.assertIs(jobspy["linkedin"], False)
        self.assertEqual(criteria["delivery"]["method"], "local-only")
        self.assertIs(criteria["git"]["commit_daily"], False)

    def test_criteria_example_shows_excluded_role_types(self):
        self.assertTrue(load("criteria.example.yaml")["profile"]["excluded_role_types"])

    def test_criteria_example_shows_levels_above(self):
        levels = load("criteria.example.yaml")["profile"]["levels"]
        self.assertTrue(levels["above"])
        self.assertFalse({v.lower() for v in levels["above"]} & {v.lower() for v in levels["target"] + levels["stretch"]})

    def test_companies_example_is_a_small_verified_pool(self):
        pool = load("companies.example.yaml")["companies"]
        self.assertTrue(5 <= len(pool) <= 10, len(pool))
        self.assertEqual(vc.warnings(pool), [])
        for c in pool:
            self.assertTrue(c.get("verified"), f"{c['company']}: no verified date (fetch_ats.py verify)")
            self.assertIsNone(c.get("last_match"), c["company"])

    def test_seen_jobs_is_only_the_header(self):
        self.assertEqual((TEMPLATES / "seen_jobs.csv").read_text(), ",".join(dedupe.FIELDS) + "\n")

    def test_copied_into_a_home_it_validates(self):
        """What onboarding does first (`onboard.py init`): copy templates/ into the user directory. The copies are
        valid; the only warnings are their EXAMPLE ONLY notes, which onboarding deletes (steps 4-8)."""
        with tempfile.TemporaryDirectory() as d:
            onboard.init(pathlib.Path(d))
            out = subprocess.run([sys.executable, "src/validate_config.py"], cwd=ROOT,
                                 env={**os.environ, paths.ENV: d}, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("config ok", out.stdout)
        warned = [line for line in out.stdout.splitlines() if line.strip().startswith("warning:")]
        self.assertEqual(len(warned), len(self.with_example_note()), out.stdout)
        self.assertTrue(all(f"{vc.EXAMPLE_NOTE} note" in line for line in warned), out.stdout)

    def with_example_note(self) -> list[str]:
        return [name for name in onboard.EXAMPLES.values() if vc.EXAMPLE_NOTE in (TEMPLATES / name).read_text()]

    def test_every_example_but_seen_jobs_has_the_note(self):
        """The note is what validate_config.py looks for; seen_jobs.csv is only a header, with nothing to replace."""
        self.assertEqual(sorted(self.with_example_note()),
                         sorted(n for n in onboard.EXAMPLES.values() if n != "seen_jobs.csv"))


if __name__ == "__main__":
    unittest.main()
