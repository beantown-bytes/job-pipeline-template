"""Tests for src/commit_daily.py (AGENTS.md step 7's commit), in a throwaway repo with a bare remote."""
from __future__ import annotations

import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import commit_daily  # noqa: E402

DAY = "2026-12-11"
ON = {"git": {"commit_daily": True}}
RUN_FILES = ["user/companies.yaml", "user/seen_jobs.csv", f"user/shortlists/{DAY}-job-matches.md"]


class CommitDaily(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self._tmp.name)
        self.remote, self.repo = base / "remote.git", base / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        for rel in ("src/x.py", "user/companies.yaml", "user/seen_jobs.csv", "user/criteria.yaml"):
            self.write(rel, "v1\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-q", "-u", "origin", "main")
        # Signing on, with a signer that fails at once: the daily commit must turn signing off itself.
        self.git("config", "commit.gpgsign", "true")
        self.git("config", "gpg.program", "false")
        self.git("config", "gpg.ssh.program", "false")
        self._env = mock.patch.dict(os.environ, {"JOB_PIPELINE_HOME": str(self.repo / "user")})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True,
                              text=True).stdout.strip()

    def write(self, rel: str, text: str = "changed\n") -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def day_run(self) -> None:
        """What a delivered run leaves: seen list and pool changed, the day's shortlist written."""
        for rel in RUN_FILES:
            self.write(rel)

    def commit(self, criteria: dict) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = commit_daily.commit_daily(DAY, criteria, root=self.repo)
        return rc, out.getvalue() + err.getvalue()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def test_off_or_unset_commits_nothing(self):
        self.day_run()
        before = self.head()
        for criteria in ({}, {"git": {}}, {"git": {"commit_daily": False}}, {"git": {"commit_daily": "yes"}}):
            with self.subTest(criteria=criteria):
                rc, out = self.commit(criteria)
                self.assertEqual(rc, 0)
                self.assertIn("git.commit_daily is false", out)
                self.assertEqual(self.head(), before)
        self.assertEqual(self.git("diff", "--name-only").splitlines(), RUN_FILES[:2])   # still changed
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")                # not even staged
        self.assertEqual(self.git("ls-files", "--others"), RUN_FILES[2])

    def test_on_commits_the_three_files_unsigned_and_pushes(self):
        self.day_run()
        self.write("src/x.py")
        self.git("add", "src/x.py")                     # staged by someone else: must not ride along
        rc, out = self.commit(ON)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git("log", "-1", "--format=%s"), f"Daily run {DAY}")
        self.assertEqual(sorted(self.git("show", "--name-only", "--format=", "HEAD").splitlines()), RUN_FILES)
        self.assertEqual(self.git("log", "-1", "--format=%G?"), "N")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "src/x.py")
        self.assertEqual(self.git("rev-parse", "origin/main"), self.head())
        self.assertIn("pushed", out)

    def test_nothing_changed_is_fine(self):
        before = self.head()
        rc, out = self.commit(ON)
        self.assertEqual(rc, 0)
        self.assertIn("nothing to commit", out)
        self.assertEqual(self.head(), before)

    def test_missing_shortlist_commits_the_rest(self):
        self.write("user/seen_jobs.csv")
        rc, out = self.commit(ON)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"user/shortlists/{DAY}-job-matches.md: missing", out)
        self.assertEqual(self.git("show", "--name-only", "--format=", "HEAD"), "user/seen_jobs.csv")
        self.assertIn(f"Daily run {DAY}: user/seen_jobs.csv\n", out)     # names only what it committed

    def test_gitignored_file_is_left_out(self):
        self.write(".gitignore", "user/shortlists/\n")
        self.git("add", ".gitignore")
        self.git("-c", "commit.gpgsign=false", "commit", "-q", "-m", "ignore shortlists")
        self.day_run()
        rc, out = self.commit(ON)
        self.assertEqual(rc, 0, out)
        self.assertIn("gitignored", out)
        self.assertEqual(sorted(self.git("show", "--name-only", "--format=", "HEAD").splitlines()),
                         RUN_FILES[:2])

    def test_failed_push_keeps_the_commit(self):
        self.day_run()
        self.git("remote", "set-url", "origin", str(self.repo.parent / "missing.git"))
        rc, out = self.commit(ON)
        self.assertEqual(rc, 1)
        self.assertIn("git push failed", out)
        self.assertIn("left for the user", out)
        self.assertEqual(self.git("log", "-1", "--format=%s"), f"Daily run {DAY}")

    def test_user_folder_outside_the_repo_commits_nothing(self):
        with tempfile.TemporaryDirectory() as elsewhere, \
                mock.patch.dict(os.environ, {"JOB_PIPELINE_HOME": elsewhere}):
            for rel in ("companies.yaml", "seen_jobs.csv"):
                (pathlib.Path(elsewhere) / rel).write_text("x\n")
            before = self.head()
            rc, out = self.commit(ON)
        self.assertEqual(rc, 0)
        self.assertIn("outside the repo", out)
        self.assertIn("nothing to commit", out)
        self.assertEqual(self.head(), before)

    def test_not_a_repo_fails(self):
        with tempfile.TemporaryDirectory() as d:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = commit_daily.commit_daily(DAY, ON, root=pathlib.Path(d))
        self.assertEqual(rc, 1)
        self.assertIn("not a git repo", err.getvalue())


class Cli(unittest.TestCase):
    def test_bad_date_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            commit_daily.main(["12/11/2026"])
        self.assertEqual(cm.exception.code, 64)

    def test_reads_the_setting_from_criteria(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"JOB_PIPELINE_HOME": home}):
            (pathlib.Path(home) / "criteria.yaml").write_text("git:\n  commit_daily: false\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = commit_daily.main([DAY])
        self.assertEqual(rc, 0)
        self.assertIn("git.commit_daily is false", out.getvalue())


if __name__ == "__main__":
    unittest.main()
