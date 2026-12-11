"""src/onboard.py: the privacy check before any personal file is written, and the first copy of templates/.

No network: every GitHub answer comes from a fake getter.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import onboard  # noqa: E402
import paths  # noqa: E402

API_URL = "https://api.github.com/repos/acme/job-search"


def answer(code: int, data: dict | None = None, calls: list | None = None):
    def fetch(url: str):
        if calls is not None:
            calls.append(url)
        return code, data
    return fetch


def raises(exc: Exception):
    def fetch(url: str):
        raise exc
    return fetch


def never(*_):
    raise AssertionError("no git or network call expected")


class GithubRepo(unittest.TestCase):
    def test_every_form_git_takes(self):
        for url in ("https://github.com/acme/job-search.git", "https://github.com/acme/job-search",
                    "https://github.com/acme/job-search/", "http://github.com/acme/job-search",
                    "https://someone@github.com/acme/job-search.git", "https://www.github.com/acme/job-search",
                    "git@github.com:acme/job-search.git", "git@github.com:acme/job-search",
                    "ssh://git@github.com/acme/job-search.git", "ssh://git@github.com:22/acme/job-search",
                    "git://github.com/acme/job-search.git", "  https://GitHub.com/acme/job-search.git\n"):
            with self.subTest(url=url):
                self.assertEqual(onboard.github_repo(url), ("acme", "job-search"))

    def test_dots_in_a_repo_name(self):
        self.assertEqual(onboard.github_repo("git@github.com:acme/my.search.git"), ("acme", "my.search"))

    def test_other_hosts_and_paths_are_not_github(self):
        for url in ("https://gitlab.com/acme/job-search.git", "git@gitlab.com:acme/job-search.git",
                    "https://github.example.com/acme/job-search.git", "git@github.example.com:acme/job-search.git",
                    "https://notgithub.com/acme/job-search", "/srv/git/job-search.git", "../job-search", "",
                    "https://github.com/acme"):
            with self.subTest(url=url):
                self.assertIsNone(onboard.github_repo(url))

    def test_redact_drops_a_token(self):
        self.assertEqual(onboard.redact("https://me:ghp_secret@gitlab.com/a/b.git"), "https://gitlab.com/a/b.git")
        self.assertEqual(onboard.redact("git@gitlab.com:a/b.git"), "git@gitlab.com:a/b.git")


class Visibility(unittest.TestCase):
    def test_public_stops(self):
        calls = []
        s = onboard.visibility("acme", "job-search", answer(200, {"private": False, "fork": False}, calls))
        self.assertEqual((s.name, s.exit_code), ("public", 1))
        self.assertEqual(calls, [API_URL])
        self.assertNotIn("fork", s.detail)

    def test_public_fork_names_its_parent(self):
        data = {"private": False, "fork": True, "parent": {"full_name": "someone/job-pipeline-template"}}
        s = onboard.visibility("acme", "job-search", answer(200, data))
        self.assertEqual((s.name, s.exit_code), ("public", 1))
        self.assertIn("a fork of someone/job-pipeline-template", s.detail)

    def test_private_and_hidden_continue(self):
        for fetch in (answer(200, {"private": True}), answer(404)):
            s = onboard.visibility("acme", "job-search", fetch)
            self.assertEqual((s.name, s.exit_code), ("not-public", 0))

    def test_anything_else_asks(self):
        for code in (403, 429, 500, 301):
            with self.subTest(code=code):
                s = onboard.visibility("acme", "job-search", answer(code))
                self.assertEqual((s.name, s.exit_code), ("unknown", onboard.ASK))
                self.assertEqual("rate limited" in s.detail, code in (403, 429))
        for fetch in (answer(200, None), answer(200, {"name": "job-search"}),
                      raises(urllib.error.URLError("offline")), raises(TimeoutError()), raises(ValueError("not json"))):
            self.assertEqual(onboard.visibility("acme", "job-search", fetch).name, "unknown")


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "copy"
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.home = self.root / "user"

    def tearDown(self):
        self.tmp.cleanup()

    def remote(self, url: str) -> None:
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "origin", url], check=True)

    def test_files_outside_the_repo_need_no_check(self):
        outside = pathlib.Path(self.tmp.name) / "elsewhere"
        s = onboard.check(self.root, outside, origin=never, fetch=never)
        self.assertEqual((s.name, s.exit_code), ("outside-repo", 0))

    def test_no_origin_asks(self):
        s = onboard.check(self.root, self.home, fetch=never)
        self.assertEqual((s.name, s.exit_code), ("no-remote", onboard.ASK))

    def test_not_a_git_repo_asks(self):
        plain = pathlib.Path(self.tmp.name) / "zip-download"
        plain.mkdir()
        self.assertEqual(onboard.check(plain, plain / "user", fetch=never).name, "no-remote")

    def test_another_host_asks_without_leaking_a_token(self):
        self.remote("https://me:ghp_secret@gitlab.com/acme/job-search.git")
        s = onboard.check(self.root, self.home, fetch=never)
        self.assertEqual((s.name, s.exit_code), ("unknown", onboard.ASK))
        self.assertNotIn("ghp_secret", s.detail)

    def test_github_origin_is_asked_about(self):
        self.remote("git@github.com:acme/job-search.git")
        calls = []
        s = onboard.check(self.root, self.home, fetch=answer(404, calls=calls))
        self.assertEqual((s.name, calls), ("not-public", [API_URL]))
        self.assertEqual(onboard.check(self.root, self.home, fetch=answer(200, {"private": False})).name, "public")


class Init(unittest.TestCase):
    def test_copies_every_example_under_its_real_name(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d) / "new" / "home"
            copied, existing = onboard.init(home)
            self.assertEqual(([p.name for p in copied], existing), (list(onboard.EXAMPLES), []))
            for name, example in onboard.EXAMPLES.items():
                self.assertEqual((home / name).read_bytes(), (onboard.TEMPLATES / example).read_bytes(), name)

    def test_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            (home / "resume.md").write_text("my own resume\n")
            copied, existing = onboard.init(home)
            self.assertEqual([p.name for p in existing], ["resume.md"])
            self.assertEqual(len(copied), len(onboard.EXAMPLES) - 1)
            self.assertEqual((home / "resume.md").read_text(), "my own resume\n")
            copied, existing = onboard.init(home)
            self.assertEqual((copied, len(existing)), ([], len(onboard.EXAMPLES)))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, paths.ENV: d}

            def run(*args):
                return subprocess.run([sys.executable, "src/onboard.py", *args], cwd=ROOT, env=env,
                                      capture_output=True, text=True, timeout=60)
            first, second, usage = run("init"), run("init"), run("setup")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual([line.split()[0] for line in first.stdout.splitlines()], ["copied"] * len(onboard.EXAMPLES))
        self.assertEqual(second.returncode, onboard.ASK, second.stderr)
        self.assertIn("exists", second.stdout)
        self.assertIn("ask the user", second.stdout)
        self.assertEqual(usage.returncode, 64)

    def test_cli_repo_outside_the_repo_makes_no_call(self):
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run([sys.executable, "src/onboard.py", "repo"], cwd=ROOT,
                                 env={**os.environ, paths.ENV: d}, capture_output=True, text=True, timeout=60)
        self.assertEqual((out.returncode, out.stdout.splitlines()[0]), (0, "outside-repo"))


class OnboardingDoc(unittest.TestCase):
    def test_every_engine_path_it_names_exists(self):
        doc = (ROOT / "docs" / "onboarding.md").read_text()
        named = set(re.findall(r"\b(?:src|scripts|templates|docs)/[\w./-]*\w", doc))
        self.assertIn("src/onboard.py", named)
        missing = sorted(p for p in named if not (ROOT / p).exists())
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
