"""Tests for the headless run's shell helpers: scripts/run-with-limit.sh (time limit, real processes, ~3 s),
scripts/checkout-guard.sh (the scheduled-checkout guard, in a temporary git repo),
scripts/lid-guard.sh (skip while a Mac's lid is closed, with a stand-in ioreg) and
scripts/agent-command.sh (the agent's command line from AGENT_CMD)."""
from __future__ import annotations

import os
import pathlib
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIB = ROOT / "scripts/run-with-limit.sh"
GUARD = ROOT / "scripts/checkout-guard.sh"
AGENT = ROOT / "scripts/agent-command.sh"
LID = ROOT / "scripts/lid-guard.sh"
CLAUDE_OPTS = ["--settings", "scripts/headless-settings.json", "--permission-mode", "dontAsk",
               "--permission-prompts", "none", "--output-format", "text"]


# Linux's mktemp (GNU coreutils) needs 3+ consecutive X's in the template's last part; macOS's (BSD) also
# takes `mktemp -t name`. This stand-in enforces the GNU rule, so a test run on a Mac catches BSD-only use.
GNU_MKTEMP = r'''mktemp() {
  local t="${@: -1}"
  [[ "${t##*/}" == *XXX* ]] || { echo "mktemp: too few X's in template '$t'" >&2; return 1; }
  command mktemp "$@"
}'''


def run(limit: int, command: str, prelude: str = "") -> tuple[int, float, str]:
    script = f'{prelude}\nsource "{LIB}"; run_with_limit {limit} {command}; echo "rc=$?"'
    start = time.monotonic()
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60).stdout
    rc = int(out.strip().splitlines()[-1].removeprefix("rc="))
    return rc, time.monotonic() - start, out


class RunWithLimit(unittest.TestCase):
    def test_fast_command_keeps_its_exit_code(self):
        rc, took, out = run(5, "bash -c 'echo hi; exit 3'")
        self.assertEqual(rc, 3)
        self.assertIn("hi", out)
        self.assertLess(took, 3)                 # doesn't wait for the limit

    def test_works_with_linux_mktemp(self):
        # A BSD-only mktemp call fails on Linux before the command starts, so every scheduled run would exit 1.
        rc, _, out = run(5, "bash -c 'echo hi; exit 3'", prelude=GNU_MKTEMP)
        self.assertEqual(rc, 3, out)
        self.assertIn("hi", out)

    def test_hung_command_is_stopped_with_124(self):
        rc, took, _ = run(1, "sleep 30")
        self.assertEqual(rc, 124)
        self.assertLess(took, 5)

    def test_children_are_stopped_too(self):
        # Like claude -p running `python src/run_daily.py`: the hung work is in a child process.
        with tempfile.TemporaryDirectory() as d:
            pidfile = pathlib.Path(d) / "child.pid"
            rc, _, _ = run(1, f"bash -c 'sleep 30 & echo $! > {pidfile}; wait'")
            self.assertEqual(rc, 124)
            child = int(pidfile.read_text())
            time.sleep(0.3)
            alive = subprocess.run(["kill", "-0", str(child)], capture_output=True).returncode == 0
            self.assertFalse(alive, f"child {child} survived the time limit")


class CheckoutGuard(unittest.TestCase):
    """checkout_guard in a throwaway repo laid out like this one."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self._tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        for rel in ("src/x.py", "CLAUDE.md", "user/companies.yaml", "user/criteria.yaml", "user/shortlists/a.md",
                    "user/seen_jobs.csv", "user/log.md"):
            self.write(rel, "v1\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def write(self, rel: str, text: str = "changed\n") -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def guard(self) -> tuple[int, str]:
        out = subprocess.run(["bash", "-c", f'source "{GUARD}"; checkout_guard'], cwd=self.repo,
                             capture_output=True, text=True, timeout=30)
        return out.returncode, out.stdout.strip()

    def test_clean_main_passes(self):
        self.assertEqual(self.guard(), (0, ""))

    def test_other_branch_stops(self):
        self.git("switch", "-q", "-c", "feature")
        self.assertEqual(self.guard(), (1, "wrong branch: feature"))

    def test_detached_head_stops(self):
        self.git("switch", "-q", "--detach")
        self.assertEqual(self.guard(), (1, "wrong branch: (detached HEAD)"))

    def test_code_change_stops(self):
        self.write("src/x.py")
        self.assertEqual(self.guard(), (1, "uncommitted changes: src/x.py"))

    def test_docs_change_stops(self):
        self.write("CLAUDE.md")
        self.assertEqual(self.guard(), (1, "uncommitted changes: CLAUDE.md"))

    def test_files_the_run_writes_are_ignored(self):
        # A run that failed after run_daily.py updated last_match must not block the next retry.
        for rel in ("user/companies.yaml", "user/shortlists/a.md", "user/seen_jobs.csv"):
            self.write(rel)
        self.assertEqual(self.guard(), (0, ""))

    def test_hand_edited_user_files_stop(self):
        # The run never commits these, so an uncommitted edit would sit there unbacked-up (2026-12-10:
        # an uncommitted resume.md edit was caught this way).
        self.write("user/criteria.yaml")
        self.assertEqual(self.guard(), (1, "uncommitted changes: user/criteria.yaml"))

    def test_session_log_edit_is_ignored(self):
        # Hand edits to the log are routine and no code reads it, so it must not cost a day's digest.
        self.write("user/log.md")
        self.git("add", "user/log.md")
        self.assertEqual(self.guard(), (0, ""))

    def test_only_code_changes_are_named(self):
        self.write("src/x.py")
        self.write("user/companies.yaml")
        self.assertEqual(self.guard(), (1, "uncommitted changes: src/x.py"))

    def test_staged_change_stops(self):
        self.write("src/x.py")
        self.git("add", "src/x.py")
        self.assertEqual(self.guard(), (1, "uncommitted changes: src/x.py"))

    def test_untracked_files_are_ignored(self):
        self.write("notes.md")
        self.write("src/new_module.py")
        self.assertEqual(self.guard(), (0, ""))

    def test_not_a_repo_stops(self):
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run(["bash", "-c", f'source "{GUARD}"; checkout_guard'], cwd=d,
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 1)
        self.assertTrue(out.stdout.startswith(("wrong branch:", "git status failed:")), out.stdout)


class LidGuard(unittest.TestCase):
    """lid_guard with a stand-in for `ioreg -r -k AppleClamshellState -d 1` (IOREG)."""
    CLOSED = '+-o IOPMrootDomain  <class IOPMrootDomain>\n    "AppleClamshellCausesSleep" = Yes\n' \
             '    "AppleClamshellState" = Yes\n'
    OPEN = CLOSED.replace('"AppleClamshellState" = Yes', '"AppleClamshellState" = No')

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def fake_ioreg(self, output: str, rc: int = 0) -> str:
        path = self.dir / "ioreg"
        (self.dir / "out.txt").write_text(output)
        path.write_text(f'#!/bin/bash\ncat "{self.dir / "out.txt"}"\nexit {rc}\n')
        path.chmod(0o755)
        return str(path)

    def guard(self, ioreg: str) -> tuple[int, str]:
        env = {**os.environ, "IOREG": ioreg}
        out = subprocess.run(["bash", "-c", f'source "{LID}"; lid_guard'], env=env, capture_output=True,
                             text=True, timeout=30)
        return out.returncode, out.stdout.strip()

    def test_closed_lid_stops(self):
        self.assertEqual(self.guard(self.fake_ioreg(self.CLOSED)), (1, "lid closed (the Mac sleeps)"))

    def test_open_lid_passes(self):
        self.assertEqual(self.guard(self.fake_ioreg(self.OPEN)), (0, ""))

    def test_mac_without_a_lid_passes(self):
        # A Mac mini or iMac: no AppleClamshellState at all.
        self.assertEqual(self.guard(self.fake_ioreg("")), (0, ""))

    def test_no_ioreg_passes(self):
        # Linux or WSL: there's no ioreg, so the guard must never stop the run.
        self.assertEqual(self.guard(str(self.dir / "missing-ioreg")), (0, ""))

    def test_failing_ioreg_passes(self):
        self.assertEqual(self.guard(self.fake_ioreg(self.CLOSED, rc=1)), (0, ""))


class AgentCommand(unittest.TestCase):
    """agent_command builds AGENT_ARGV from AGENT_CMD; the prompt is one argument, whatever it holds."""
    PROMPT = "Run the pipeline.\nStatus: \"run\" * $HOME `x`"

    def argv(self, agent_cmd: str | None) -> list[str]:
        env = {k: v for k, v in os.environ.items() if k != "AGENT_CMD"}
        if agent_cmd is not None:
            env["AGENT_CMD"] = agent_cmd
        script = f'source "{AGENT}"; agent_command "$1"; printf "%s\\0" "${{AGENT_ARGV[@]}}"'
        out = subprocess.run(["bash", "-c", script, "bash", self.PROMPT], env=env, capture_output=True,
                             text=True, timeout=30, check=True).stdout
        return out.split("\0")[:-1]

    def test_default_is_claude_with_the_unattended_options(self):
        self.assertEqual(self.argv(None), ["claude", "-p", self.PROMPT, *CLAUDE_OPTS])

    def test_blank_means_the_default(self):
        for blank in ("", "   "):
            with self.subTest(blank=blank):
                self.assertEqual(self.argv(blank), ["claude", "-p", self.PROMPT, *CLAUDE_OPTS])

    def test_claude_by_path_with_extra_flags_keeps_the_options(self):
        self.assertEqual(self.argv("/opt/bin/claude -p --model sonnet"),
                         ["/opt/bin/claude", "-p", "--model", "sonnet", self.PROMPT, *CLAUDE_OPTS])

    def test_other_agent_gets_the_prompt_last_and_no_claude_options(self):
        cmd = "codex exec --sandbox workspace-write --config sandbox_workspace_write.network_access=true"
        self.assertEqual(self.argv(cmd), [*cmd.split(), self.PROMPT])

    def test_a_name_that_only_contains_claude_is_another_agent(self):
        self.assertEqual(self.argv("claude-wrapper run"), ["claude-wrapper", "run", self.PROMPT])


if __name__ == "__main__":
    unittest.main()
