"""Onboarding's two safety steps (docs/onboarding.md): may personal files go in this copy, and the first copy
of templates/ into the user directory (user/, or $JOB_PIPELINE_HOME).

  python src/onboard.py repo    # one status line, then why
  python src/onboard.py init    # copy templates/ into the user directory, never overwriting a file

`repo` checks where the user's files would be published. GitHub forks of a public repo are always public, so
a resume committed to a fork of the template is public; "Use this template" makes a copy that can be private.

  status        exit  meaning
  outside-repo  0     the user directory is outside this repo, so git never sees it (no network call)
  not-public    0     origin is a GitHub repo that isn't public
  public        1     origin is a public GitHub repo (a fork, or a clone of the template): stop
  no-remote     3     no origin remote, or not a git repo: ask the user to confirm before going on
  unknown       3     origin isn't on github.com, or GitHub couldn't answer: ask the user

Its one network call is an anonymous GET https://api.github.com/repos/<owner>/<repo>, which sends GitHub only
the repo's own path. GitHub answers 404 to an anonymous request for a private repo.

`init` prints `copied <path>` or `exists <path>` for each per-user file. Exit 0: every file was copied; 3: some
already existed and were kept as they are, so ask the user before changing them; 1: a template is missing.

Exit 64: usage. Standard library only, so both run before `pip install`.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import paths

TEMPLATES = paths.ROOT / "templates"
API = "https://api.github.com/repos/{owner}/{repo}"
TIMEOUT_SECONDS = 10
USER_AGENT = "job-pipeline-onboarding"
ASK = 3

# Each per-user file and its example in templates/. seen_jobs.csv ships as itself: an empty file has nothing
# to show.
EXAMPLES = {
    "criteria.yaml": "criteria.example.yaml",
    "companies.yaml": "companies.example.yaml",
    "company-criteria.md": "company-criteria.example.md",
    "resume.md": "resume.example.md",
    "search-profile.md": "search-profile.example.md",
    "seen_jobs.csv": "seen_jobs.csv",
}

GITHUB_URL = re.compile(
    r"^(?:(?:https?|ssh|git)://(?:[^@/]+@)?(?:www\.)?github\.com(?::\d+)?/"   # https://, ssh://, git://
    r"|(?:[^@/:]+@)?github\.com:)"                                            # git@github.com:
    r"(?P<owner>[A-Za-z0-9-]+)/(?P<repo>[A-Za-z0-9._-]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)

Fetch = Callable[[str], Tuple[int, Optional[dict]]]


@dataclass(frozen=True)
class Status:
    name: str     # outside-repo | not-public | public | no-remote | unknown
    detail: str

    @property
    def exit_code(self) -> int:
        return {"outside-repo": 0, "not-public": 0, "public": 1}.get(self.name, ASK)


def github_repo(url: str) -> Optional[Tuple[str, str]]:
    """(owner, repo) for a github.com remote URL in any form git takes, else None (another host, a path)."""
    m = GITHUB_URL.match(url.strip())
    return (m["owner"], m["repo"]) if m else None


def redact(url: str) -> str:
    """The URL without a user name or token (https://user:token@host/...), for messages."""
    return re.sub(r"//[^/@]+@", "//", url)


def origin_url(root: pathlib.Path) -> Optional[str]:
    """`git remote get-url origin`, or None: no origin, not a git repo, or no git."""
    try:
        out = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def github_get(url: str) -> Tuple[int, Optional[dict]]:
    """One anonymous GitHub API request: (HTTP status, JSON body or None)."""
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None


def visibility(owner: str, repo: str, fetch: Fetch = github_get) -> Status:
    where = f"github.com/{owner}/{repo}"
    try:
        code, data = fetch(API.format(owner=owner, repo=repo))
    except (OSError, ValueError) as e:   # offline, timeout, SSL, a body that isn't JSON
        return Status("unknown", f"couldn't ask GitHub about {where} ({type(e).__name__})")
    if code == 404:
        return Status("not-public", f"{where} is not public: GitHub shows it only to people signed in with access")
    if code == 200 and isinstance(data, dict) and isinstance(data.get("private"), bool):
        if data["private"]:
            return Status("not-public", f"{where} is private")
        fork = ""
        if data.get("fork"):
            parent = (data.get("parent") or {}).get("full_name")
            fork = f", a fork of {parent}" if parent else ", a fork"
        return Status("public", f"{where} is a public repo{fork}. Anything committed and pushed here is public")
    why = " (rate limited: try again in an hour)" if code in (403, 429) else ""
    return Status("unknown", f"GitHub answered {code} for {where}{why}")


def check(root: pathlib.Path = paths.ROOT, home: Optional[pathlib.Path] = None,
          origin: Callable[[pathlib.Path], Optional[str]] = origin_url, fetch: Fetch = github_get) -> Status:
    """May personal files go in the user directory? See the module docstring for the statuses."""
    home = (home if home is not None else paths.home()).resolve()
    root = root.resolve()
    if home != root and root not in home.parents:
        return Status("outside-repo", f"your files go in {home}, outside this repo, so git never sees them")
    url = origin(root)
    if not url:
        return Status("no-remote", "this repo has no origin remote (or isn't a git repo), so where it's pushed "
                                   "can't be checked")
    repo = github_repo(url)
    if repo is None:
        return Status("unknown", f"origin {redact(url)} isn't on github.com, so its visibility can't be checked")
    return visibility(*repo, fetch=fetch)


def init(home: Optional[pathlib.Path] = None,
         templates: pathlib.Path = TEMPLATES) -> Tuple[list[pathlib.Path], list[pathlib.Path]]:
    """Copy each example to the user directory under its real name. Never overwrites: a file that's already
    there is left as it is. Returns (copied, already there)."""
    home = home if home is not None else paths.home()
    home.mkdir(parents=True, exist_ok=True)
    copied, existing = [], []
    for name, example in EXAMPLES.items():
        dest = home / name
        with open(templates / example, "rb") as src:
            try:
                with open(dest, "xb") as out:   # "x": fails if anything is there, even a dangling link
                    shutil.copyfileobj(src, out)
            except FileExistsError:
                existing.append(dest)
                continue
        copied.append(dest)
    return copied, existing


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):   # exit 64 for usage, as src/deliver.py does: 3 means "ask the user"
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(64)


def _cmd_repo() -> int:
    status = check()
    print(status.name)
    print(status.detail + ".")
    if status.name == "public":
        print("Stop: write no personal files here. Start over from \"Use this template\" as a private repo "
              "(docs/onboarding.md, step 2).")
    elif status.exit_code == ASK:
        print("Ask the user to confirm this repo is private, or stays on this computer, before writing "
              "personal files.")
    return status.exit_code


def _cmd_init() -> int:
    try:
        copied, existing = init()
    except FileNotFoundError as e:
        print(f"missing template: {e.filename}", file=sys.stderr)
        return 1
    for p in sorted(copied + existing, key=lambda p: list(EXAMPLES).index(p.name)):
        print(f"{'copied' if p in copied else 'exists'} {paths.display(p)}")
    if existing:
        print(f"{len(existing)} file(s) were already there and were kept: ask the user before changing them.")
        return ASK
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["repo", "init"])
    args = ap.parse_args(argv)
    return _cmd_repo() if args.cmd == "repo" else _cmd_init()


if __name__ == "__main__":
    sys.exit(main())
