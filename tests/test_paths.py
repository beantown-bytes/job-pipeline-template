"""Tests for src/paths.py: where the per-user files live, and the message when one is missing."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import paths  # noqa: E402

PER_USER = ("criteria", "companies", "company_criteria", "resume", "search_profile", "seen_jobs",
            "new_dir", "shortlists_dir", "logs_dir")


def env_without_home() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != paths.ENV}


class Home(unittest.TestCase):
    def test_default_is_user_in_the_repo(self):
        with mock.patch.dict(os.environ, env_without_home(), clear=True):
            self.assertEqual(paths.home(), ROOT / "user")
        with mock.patch.dict(os.environ, {paths.ENV: "  "}):
            self.assertEqual(paths.home(), ROOT / "user")

    def test_absolute_relative_and_tilde(self):
        with mock.patch.dict(os.environ, {paths.ENV: "/tmp/someone"}):
            self.assertEqual(paths.home(), pathlib.Path("/tmp/someone"))
        with mock.patch.dict(os.environ, {paths.ENV: "other-user"}):
            self.assertEqual(paths.home(), ROOT / "other-user")
        with mock.patch.dict(os.environ, {paths.ENV: "~/job-search"}):
            self.assertEqual(paths.home(), pathlib.Path.home() / "job-search")

    def test_read_on_every_call(self):
        with mock.patch.dict(os.environ, {paths.ENV: "/tmp/a"}):
            first = paths.criteria()
        with mock.patch.dict(os.environ, {paths.ENV: "/tmp/b"}):
            self.assertNotEqual(paths.criteria(), first)

    def test_every_per_user_path_is_under_home(self):
        with mock.patch.dict(os.environ, {paths.ENV: "/tmp/someone"}):
            for name in PER_USER:
                self.assertEqual(getattr(paths, name)().parent, pathlib.Path("/tmp/someone"), name)

    def test_display(self):
        self.assertEqual(paths.display(ROOT / "user" / "criteria.yaml"), "user/criteria.yaml")
        self.assertEqual(paths.display(pathlib.Path("/elsewhere/x.yaml")), "/elsewhere/x.yaml")


class Missing(unittest.TestCase):
    def test_require(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "criteria.yaml"
            with self.assertRaises(paths.MissingUserFile) as cm:
                paths.require(p)
            self.assertIsInstance(cm.exception, SystemExit)
            self.assertIn("criteria.yaml", str(cm.exception.code))
            self.assertIn("onboarding", str(cm.exception.code))
            p.write_text("x")
            self.assertEqual(paths.require(p), p)

    def test_commands_exit_cleanly_without_user_files(self):
        """With an empty JOB_PIPELINE_HOME, each command says what's missing: no traceback."""
        commands = (
            ["src/run_daily.py", "--check"],
            ["src/shortlist.py", "build", "2026-01-01"],
            ["scripts/install-launchd.py", "--print"],
        )
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, paths.ENV: d}
            for cmd in commands:
                with self.subTest(cmd=cmd[0]):
                    out = subprocess.run([sys.executable, *cmd], cwd=ROOT, env=env, capture_output=True,
                                         text=True, timeout=60)
                    self.assertEqual(out.returncode, 1, out.stderr)
                    self.assertIn("criteria.yaml", out.stderr)
                    self.assertIn("onboarding", out.stderr)
                    self.assertNotIn("Traceback", out.stderr)

    def test_run_daily_stops_on_a_config_error_before_fetching(self):
        """criteria.yaml without search.home_area: exit 2 with the reason, no network, no traceback."""
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "criteria.yaml").write_text(
                "search:\n  ats_title_keywords: [engineer]\n  commutable_towns: [Austin]\n")
            pathlib.Path(d, "companies.yaml").write_text("companies: []\n")
            out = subprocess.run([sys.executable, "src/run_daily.py"], cwd=ROOT, env={**os.environ, paths.ENV: d},
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 2, out.stderr)
            self.assertIn("config error: search.home_area needs `state`", out.stderr)   # every problem is listed
            self.assertNotIn("Traceback", out.stderr)
            self.assertFalse(pathlib.Path(d, "new").exists())          # stopped before writing anything

    def test_cli_prints_home(self):
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run([sys.executable, "src/paths.py", "home"], cwd=ROOT,
                                 env={**os.environ, paths.ENV: d}, capture_output=True, text=True, timeout=30)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, d))


if __name__ == "__main__":
    unittest.main()
