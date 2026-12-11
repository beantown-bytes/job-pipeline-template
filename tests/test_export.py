"""scripts/export-template.sh and scripts/export_audit.py: nothing personal reaches the public template.

Planted personal data is built at runtime (an address from its parts, the surname from ALLOWED), so this file
passes the real export's audit itself. The allowed strings come from docs/decisions/template.md.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import export_audit as ea  # noqa: E402
import paths  # noqa: E402

SURNAME = ea.ALLOWED[0].split()[-1]          # a deny term that also sits inside an allowed string
ACCOUNT = ea.ALLOWED[1].split("/")[0]         # likewise
MAC_HOME = "/" + "Users" + "/"
EMAIL = "pat" + "@" + "mailhost.net"
AREA, EXCHANGE, LINE = "312", "555", "2368"   # not 555-01XX, so not reserved for fiction
TERMS = ("Zephyrine", "Quillfeather Labs", SURNAME, MAC_HOME)


def kinds(line: str, *terms: str) -> list[str]:
    return [kind for kind, _ in ea.check_line(line, [ea.deny_pattern(t) for t in terms or TERMS])]


class CheckLine(unittest.TestCase):
    def test_deny_terms_match_whole_words_in_any_case(self):
        self.assertEqual(kinds("ZEPHYRINE wrote this"), ["deny"])
        self.assertEqual(kinds("x_zephyrine-notes"), ["deny"])          # _ and - aren't letters or digits
        self.assertEqual(kinds("Zephyrines and Zephyrine2"), [])          # a letter or digit touches an end
        self.assertEqual(kinds("Quillfeather Labs, Inc."), ["deny"])
        self.assertEqual(kinds(f"cd {MAC_HOME}someone/src"), ["deny"])   # an end that isn't a letter: anywhere

    def test_allowed_strings_pass_but_their_neighbours_dont(self):
        for s in ea.ALLOWED:
            self.assertEqual(kinds(f"see {s}.", SURNAME, ACCOUNT), [], s)
        self.assertEqual(kinds(f"{ea.ALLOWED[0]}, and {SURNAME} again"), ["deny"])
        self.assertEqual(kinds(ea.ALLOWED[0].replace("2026", "2027")), ["deny"])   # whole and exact only

    def test_addresses(self):
        self.assertEqual(kinds(f"write to {EMAIL}"), ["email"])
        self.assertEqual(kinds(f"mailto:{EMAIL}"), ["email"])
        for ok in ("you@example.com", "a.b@mail.example.org", "x@host.test", "ops@github.example.com",
                   "git@github.com:acme/job-search.git", "https://someone@github.com/acme/job-search",
                   "ssh://git@gitlab.com:22/acme/job-search", "https://me:token@gitlab.com/a/b.git"):
            self.assertEqual(kinds(ok), [], ok)
        self.assertEqual(kinds(f"git@github.com:acme/x.git, or {EMAIL}"), ["email"])

    def test_phone_numbers(self):
        for number in (f"{AREA}-{EXCHANGE}-{LINE}", f"({AREA}) {EXCHANGE}-{LINE}", f"+1 {AREA}.{EXCHANGE}.{LINE}"):
            self.assertEqual(kinds(f"call {number}"), ["phone"], number)
        for ok in (f"({AREA}) {EXCHANGE}-0147", "2026-12-10", "numpy==2.3.4", "id 987654321", "12:30:45"):
            self.assertEqual(kinds(ok), [], ok)


class AuditTree(unittest.TestCase):
    def test_paths_lines_and_binaries(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "docs").mkdir()
            (root / "docs" / "zephyrine-notes.md").write_text("clean\n")
            (root / "a.md").write_text("line one\nZephyrine on line two\n")
            (root / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
            (root / "ok.md").write_text(f"{ea.ALLOWED[1]}\n")
            found, count = ea.audit(root, TERMS)
        self.assertEqual(count, 4)
        self.assertEqual(sorted(str(f) for f in found), [
            'a.md:2: deny "Zephyrine"',
            'docs/zephyrine-notes.md: deny in path "zephyrine"',
            "logo.png: binary or not UTF-8: can't audit",
        ])

    def test_deny_list_comments(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d, "deny.txt")
            p.write_text("# names\nZephyrine\n\n  Quillfeather Labs   # employer\n#gone\n")
            self.assertEqual(ea.load_deny(p), ["Zephyrine", "Quillfeather Labs"])

    def test_allowed_strings_come_from_the_decision_record(self):
        self.assertEqual(len(ea.ALLOWED), 3, ea.ALLOWED)
        copyright_line, repo, author = ea.ALLOWED
        self.assertTrue(copyright_line.startswith("Copyright (c) 2026 "))
        self.assertIn(copyright_line, (ROOT / "LICENSE").read_text())
        self.assertTrue(repo.endswith("/job-pipeline-template"))
        self.assertTrue(author.endswith("@users.noreply.github.com"))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ea.load_allowed(pathlib.Path(d, "missing.md")), ())


class Export(unittest.TestCase):
    """The whole script, on a throwaway git repo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        self.repo, self.dest = base / "repo", base / "out"
        for rel in ("scripts/export-template.sh", "scripts/export_audit.py", "src/paths.py",
                    "docs/decisions/template.md"):
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, self.repo / rel)
        self.write("README.md", f"{ea.ALLOWED[0]}\nClone git@github.com:acme/x.git; mail you@example.com.\n")
        self.write("docs/notes.md", "nothing personal\n")
        self.write("docs/history/plan.md", "Zephyrine planned this\n")     # left out of the export
        self.write("user/resume.md", "Zephyrine, Quillfeather Labs\n")      # left out of the export
        self.write("user/export-deny.txt", "# test terms\n" + "\n".join(TERMS) + "\n")
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
            self.git("config", key, value)
        self.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / rel).write_text(text)

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def export(self, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != paths.ENV}
        env["PYTHON"] = sys.executable
        return subprocess.run(["bash", "scripts/export-template.sh", *(args or (str(self.dest),))], cwd=self.repo,
                              env=env, capture_output=True, text=True, timeout=120)

    def exported(self) -> list[str]:
        return sorted(p.relative_to(self.dest).as_posix() for p in self.dest.rglob("*") if p.is_file())

    def test_clean_tree_exports_without_the_personal_folders(self):
        out = self.export()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("audit ok: 6 files", out.stdout)
        self.assertIn("(6 files)", out.stdout)
        self.assertEqual(self.exported(), ["README.md", "docs/decisions/template.md", "docs/notes.md",
                                           "scripts/export-template.sh",
                                           "scripts/export_audit.py", "src/paths.py"])
        self.assertFalse((self.dest / ".git").exists())

    def test_a_planted_term_fails_writes_nothing_and_a_rerun_passes(self):
        self.write("docs/notes.md", "nothing personal\nmet Zephyrine today\n")
        self.commit()
        out = self.export()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn('docs/notes.md:2: deny "Zephyrine"', out.stdout)
        self.assertIn("nothing exported", out.stderr)
        self.assertFalse(self.dest.exists())
        self.write("docs/notes.md", "nothing personal\n")
        self.commit()
        self.assertEqual(self.export().returncode, 0)

    def test_addresses_phones_and_home_paths_fail(self):
        self.write("docs/notes.md", f"mail {EMAIL}\ncall {AREA}-{EXCHANGE}-{LINE}\nsee {MAC_HOME}pat/x\n")
        self.commit()
        out = self.export()
        self.assertEqual(out.returncode, 1)
        for expected in ("docs/notes.md:1: email", "docs/notes.md:2: phone", "docs/notes.md:3: deny"):
            self.assertIn(expected, out.stdout)

    def test_refuses_a_dirty_tree(self):
        self.write("README.md", "edited\n")
        out = self.export()
        self.assertEqual(out.returncode, 1)
        self.assertIn("working tree has changes", out.stderr)
        self.git("checkout", "README.md")
        self.write("new.md", "untracked\n")
        self.assertEqual(self.export().returncode, 1)
        self.assertFalse(self.dest.exists())

    def test_refuses_a_non_empty_dest_but_takes_an_empty_one(self):
        self.dest.mkdir()
        (self.dest / "old.txt").write_text("x")
        out = self.export()
        self.assertEqual(out.returncode, 1)
        self.assertIn("isn't empty", out.stderr)
        (self.dest / "old.txt").unlink()
        self.assertEqual(self.export().returncode, 0)
        self.assertEqual(self.export().returncode, 1)      # now it isn't empty: run again into a new folder

    def test_refuses_dest_inside_the_repo(self):
        out = self.export(str(self.repo / "out"))
        self.assertEqual(out.returncode, 1)
        self.assertIn("inside the repo", out.stderr)

    def test_refuses_without_a_deny_list(self):
        self.git("rm", "-q", "user/export-deny.txt")
        self.commit()
        out = self.export()
        self.assertEqual(out.returncode, 1)
        self.assertIn("missing deny list", out.stderr)

    def test_usage(self):
        for args in ((), ("a", "b"), ("--help",)):
            env = {**os.environ, "PYTHON": sys.executable}
            out = subprocess.run(["bash", "scripts/export-template.sh", *args], cwd=self.repo, env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 64, args)


if __name__ == "__main__":
    unittest.main()
