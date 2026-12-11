"""The daily commit (AGENTS.md step 7): commit and push the run's files, only when `git.commit_daily` is true.

  python src/commit_daily.py YYYY-MM-DD

It commits exactly three files, unsigned (no one is there for a signing prompt), as "Daily run YYYY-MM-DD":
user/seen_jobs.csv, user/companies.yaml and that day's user/shortlists/YYYY-MM-DD-job-matches.md. They are
named on the commit, so nothing else that happens to be staged goes with them. Then `git push`.

`git.commit_daily` is false when it's missing: the template default, because a daily push to a public fork
would publish the user's search. With false, this commits nothing; the files stay changed in the
working tree (scripts/checkout-guard.sh ignores them).

Exit codes: 0 committed and pushed, nothing to commit, or commit_daily is false; 1 the commit or the push
failed (a failed push leaves the commit for the user; the digest has already gone out, so the run still
counts as delivered); 64 usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import subprocess
import sys

import yaml

import paths
import shortlist

MESSAGE = "Daily run {day}"


def enabled(criteria: dict) -> bool:
    """`git.commit_daily`, false unless it's exactly true."""
    git = criteria.get("git") if isinstance(criteria, dict) else None
    return isinstance(git, dict) and git.get("commit_daily") is True


def run_files(day: str) -> list[pathlib.Path]:
    """The files the run commits: the seen list, the company pool and the day's shortlist .md."""
    return [paths.seen_jobs(), paths.companies(), shortlist.paths_for(day)["md"]]


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def _error(cp: subprocess.CompletedProcess) -> str:
    text = (cp.stderr or cp.stdout or "").strip()
    return text.splitlines()[-1] if text else f"exit {cp.returncode}"


def committable(root: pathlib.Path, files: list[pathlib.Path]) -> tuple[list[str], list[str]]:
    """(paths relative to `root` to commit, reasons the others are left out)."""
    keep, skipped = [], []
    for f in files:
        try:
            rel = f.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            skipped.append(f"{f}: outside the repo")
            continue
        if not f.exists():
            skipped.append(f"{rel}: missing")
        elif _git(root, "check-ignore", "-q", "--", rel).returncode == 0:
            skipped.append(f"{rel}: gitignored")
        else:
            keep.append(rel)
    return keep, skipped


def commit_daily(day: str, criteria: dict, root: pathlib.Path = paths.ROOT) -> int:
    if not enabled(criteria):
        print("git.commit_daily is false: not committing")
        return 0
    if _git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        print(f"not committing: {root} is not a git repo", file=sys.stderr)
        return 1
    rels, skipped = committable(root, run_files(day))
    for s in skipped:
        print(f"not committing {s}")
    if not rels:
        print("nothing to commit")
        return 0
    added = _git(root, "add", "--", *rels)
    if added.returncode != 0:
        print(f"git add failed: {_error(added)}", file=sys.stderr)
        return 1
    changed = _git(root, "diff", "--cached", "--name-only", "--", *rels).stdout.split()
    if not changed:
        print("nothing to commit: the run's files are unchanged")
        return 0
    message = MESSAGE.format(day=day)
    done = _git(root, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message, "--", *changed)
    if done.returncode != 0:
        print(f"git commit failed: {_error(done)}", file=sys.stderr)
        return 1
    sha = _git(root, "rev-parse", "--short", "HEAD").stdout.strip()
    print(f"committed {sha} {message}: {', '.join(changed)}")
    pushed = _git(root, "push", "-q")
    if pushed.returncode != 0:
        print(f"git push failed: {_error(pushed)}; commit {sha} is left for the user", file=sys.stderr)
        return 1
    print("pushed")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):   # exit 64 for usage, as src/deliver.py does
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(64)


def _day(value: str) -> str:
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {value!r}") from None


def main(argv: list[str] | None = None) -> int:
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("day", type=_day, help="the run's date, YYYY-MM-DD")
    args = ap.parse_args(argv)
    criteria = yaml.safe_load(paths.require(paths.criteria()).read_text()) or {}
    return commit_daily(args.day, criteria)


if __name__ == "__main__":
    sys.exit(main())
