"""Install the launchd agent that fires scripts/run-headless.sh inside the run window.

The schedule comes from `delivery.run_window` in user/criteria.yaml: one calendar entry per
(weekday, hour) at :05, because launchd can't express ranges. Re-run after changing the window.
`run_daily.py --check` stays the authority on whether a firing actually runs.

macOS only: anywhere else it stops before writing anything, and points to docs/scheduled-task.md (cron,
a systemd timer or Task Scheduler).

The job's label comes from `delivery.launchd_label` (default `local.job-pipeline`). The plist is built
for this machine from the repo's own path and is never committed. To change the label, run
--uninstall first: it removes the agent under the label currently in the config.

AGENT_CMD, RUN_LIMIT_MINUTES, LOG_KEEP_DAYS and SKIP_IF_LID_CLOSED (scripts/run-headless.sh), if set when you
run this, are written into the plist, so every firing uses them. Re-run without them to go back to the defaults.

  .venv/bin/python scripts/install-launchd.py              # write plist + (re)load the agent
  .venv/bin/python scripts/install-launchd.py --print      # print the plist; install nothing
  .venv/bin/python scripts/install-launchd.py --uninstall  # unload + remove the agent
  AGENT_CMD="codex exec ..." .venv/bin/python scripts/install-launchd.py   # fire a different agent
"""
from __future__ import annotations

import argparse
import os
import pathlib
import plistlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import fetch_ats  # noqa: E402
import paths  # noqa: E402
import run_daily  # noqa: E402
from validate_config import LAUNCHD_LABEL_RE as LABEL_RE  # noqa: E402  (one definition of a valid label)

DEFAULT_LABEL = "local.job-pipeline"
MINUTE = 5
# run-headless.sh settings carried into the plist
RUNNER_ENV = ("AGENT_CMD", "RUN_LIMIT_MINUTES", "LOG_KEEP_DAYS", "SKIP_IF_LID_CLOSED")


def label_from(criteria: dict) -> str:
    """The launchd job label: `delivery.launchd_label`, or DEFAULT_LABEL when unset."""
    label = str((criteria.get("delivery") or {}).get("launchd_label") or DEFAULT_LABEL)
    if not LABEL_RE.fullmatch(label):
        raise ValueError(f"delivery.launchd_label {label!r}: use letters, digits, '.', '-' or '_' "
                         "(reverse-DNS style, e.g. local.job-pipeline)")
    return label


def agent_path(label: str) -> pathlib.Path:
    return pathlib.Path.home() / "Library/LaunchAgents" / f"{label}.plist"


def calendar_entries(criteria: dict) -> list[dict[str, int]]:
    """One StartCalendarInterval entry per (weekday, hour) in the run window.

    launchd weekdays: 0 = Sunday ... 6 = Saturday; Mon-Fri = 1..5.
    """
    cfg = {**run_daily.DEFAULT_WINDOW, **((criteria.get("delivery") or {}).get("run_window") or {})}
    days = range(1, 6) if cfg["weekdays_only"] else range(0, 7)
    hours = range(cfg["first_hour"], cfg["last_hour"] + 1)
    return [{"Weekday": d, "Hour": h, "Minute": MINUTE} for d in days for h in hours]


def runner_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The RUNNER_ENV variables set (non-blank) in `environ` (default: this process's environment)."""
    env = os.environ if environ is None else environ
    return {k: env[k] for k in RUNNER_ENV if env.get(k, "").strip()}


def build_plist(criteria: dict, root: pathlib.Path = ROOT, logs_dir: pathlib.Path | None = None,
                environ: dict[str, str] | None = None) -> dict:
    logs = logs_dir or paths.logs_dir()
    plist = {
        "Label": label_from(criteria),
        "ProgramArguments": ["/bin/bash", str(root / "scripts/run-headless.sh")],
        "WorkingDirectory": str(root),
        "StartCalendarInterval": calendar_entries(criteria),
        "RunAtLoad": False,
        "StandardOutPath": str(logs / "launchd.log"),
        "StandardErrorPath": str(logs / "launchd.log"),
    }
    env = runner_env(environ)
    if env:
        plist["EnvironmentVariables"] = env
    return plist


def window_timezone(criteria: dict) -> str:
    return {**run_daily.DEFAULT_WINDOW, **((criteria.get("delivery") or {}).get("run_window") or {})}["timezone"]


def system_timezone() -> str | None:
    """IANA name of the Mac's time zone, from the /etc/localtime symlink."""
    try:
        target = os.readlink("/etc/localtime")
    except OSError:
        return None
    marker = "zoneinfo/"
    return target.split(marker, 1)[1] if marker in target else None


def launchctl(*args: str) -> int:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--print", action="store_true", help="print the plist to stdout; don't install")
    ap.add_argument("--uninstall", action="store_true", help="unload the agent and remove its plist")
    args = ap.parse_args(argv)
    if sys.platform != "darwin":   # before anything is written: elsewhere there is no launchctl to load it
        print(f"error: launchd is macOS only (this is {sys.platform}). On Linux or Windows (WSL2), schedule "
              "scripts/run-headless.sh with cron, a systemd timer or Task Scheduler: see docs/scheduled-task.md",
              file=sys.stderr)
        return 2
    domain = f"gui/{os.getuid()}"

    criteria = fetch_ats.load_criteria()
    try:
        label = label_from(criteria)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    path = agent_path(label)

    if args.uninstall:
        launchctl("bootout", f"{domain}/{label}")
        path.unlink(missing_ok=True)
        print(f"uninstalled {label}")
        return 0

    data = plistlib.dumps(build_plist(criteria))
    tz, sys_tz = window_timezone(criteria), system_timezone()
    if sys_tz != tz:
        print(f"warning: launchd uses the Mac's clock ({sys_tz}), run_window is {tz}; "
              "--check still enforces the window, but some firings may land outside it", file=sys.stderr)
    if args.print:
        sys.stdout.buffer.write(data)
        return 0

    path.parent.mkdir(parents=True, exist_ok=True)
    paths.logs_dir().mkdir(parents=True, exist_ok=True)   # launchd won't create the log's folder
    path.write_bytes(data)
    launchctl("bootout", f"{domain}/{label}")  # fine if not loaded yet
    rc = launchctl("bootstrap", domain, str(path))
    if rc != 0:
        print(f"launchctl bootstrap failed ({rc}); plist is at {path}", file=sys.stderr)
        return rc
    entries = len(calendar_entries(criteria))
    print(f"installed {path} ({entries} calendar entries at :{MINUTE:02d}) and loaded {domain}/{label}")
    for k, v in runner_env().items():
        print(f"  with {k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
