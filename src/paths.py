"""Where the per-user files live: the only module that builds those paths.

Everything about one person's search (resume, criteria, company pool, seen jobs, daily output, logs)
lives in one directory, so engine updates never touch it:

  $JOB_PIPELINE_HOME   if set: an absolute path, `~/...`, or a path relative to the repo root
  <repo>/user          otherwise

The value is read on every call (never cached), so tests and scripts can point it elsewhere.

  python src/paths.py home    # print the resolved directory (used by scripts/run-headless.sh)
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENV = "JOB_PIPELINE_HOME"


def home() -> pathlib.Path:
    value = os.environ.get(ENV, "").strip()
    if not value:
        return ROOT / "user"
    p = pathlib.Path(value).expanduser()
    return p if p.is_absolute() else ROOT / p


def criteria() -> pathlib.Path:
    return home() / "criteria.yaml"


def companies() -> pathlib.Path:
    return home() / "companies.yaml"


def company_criteria() -> pathlib.Path:
    return home() / "company-criteria.md"


def resume() -> pathlib.Path:
    return home() / "resume.md"


def search_profile() -> pathlib.Path:
    return home() / "search-profile.md"


def seen_jobs() -> pathlib.Path:
    return home() / "seen_jobs.csv"


def new_dir() -> pathlib.Path:
    """Each day's fetched jobs, scores, report, email HTML, delivered marker and site blocklist."""
    return home() / "new"


def shortlists_dir() -> pathlib.Path:
    return home() / "shortlists"


def logs_dir() -> pathlib.Path:
    return home() / "logs"


def env_file() -> pathlib.Path:
    """Secrets (SMTP_* for delivery.method smtp): `.env` at the repo root, gitignored. See .env.example."""
    return ROOT / ".env"


def display(path: pathlib.Path) -> str:
    """`path` relative to the repo root when it's inside it, else absolute (for messages)."""
    try:
        return str(pathlib.Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


class MissingUserFile(SystemExit):
    """A required per-user file is missing. A SystemExit, so an uncaught one prints this one line
    to stderr and exits 1, with no traceback."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = path
        where = f" ({ENV}={os.environ[ENV]})" if os.environ.get(ENV, "").strip() else ""
        super().__init__(f"missing {display(path)}{where}: run onboarding first (docs/onboarding.md)")


def require(path: pathlib.Path) -> pathlib.Path:
    if not path.exists():
        raise MissingUserFile(path)
    return path


if __name__ == "__main__":
    if sys.argv[1:] == ["home"]:
        print(home())
        sys.exit(0)
    print("usage: python src/paths.py home", file=sys.stderr)
    sys.exit(64)
