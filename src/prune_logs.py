"""Keep the run logs (user/logs/) to the last N days, so they don't grow forever.

  python src/prune_logs.py              # keep 7 days; print one line per change
  python src/prune_logs.py --days 14    # keep 14 days; --days 0 keeps everything
  python src/prune_logs.py --dry-run    # print what would go; change nothing
  python src/prune_logs.py --summary    # one line for all the changes, or nothing (scripts/run-headless.sh)

Older than N days means dated before today minus N days.
- Per-run logs (`YYYY-MM-DD-HHMM.log`) are deleted, by the date in their name.
- Line logs (any other `*.log`: runs.log, launchd.log, cron.log) keep only the lines from that date on.
  A line that doesn't start with a date (a traceback, an agent's output) goes with the dated line above it.
Other files (the run lock, anything not ending in .log) are never touched.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import os
import pathlib
import re
import sys
import tempfile

import paths

DEFAULT_DAYS = 7
RUN_LOG = re.compile(r"^(\d{4}-\d{2}-\d{2})-\d{4}\.log$")
DATED_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]")


@dataclasses.dataclass
class Pruned:
    oldest: dt.date                                                      # the oldest date kept
    deleted: list[str] = dataclasses.field(default_factory=list)         # per-run log names
    trimmed: dict[str, tuple[int, int]] = dataclasses.field(default_factory=dict)  # name -> (dropped, total)

    def lines(self, dry_run: bool = False) -> list[str]:
        delete, trim = ("would delete", "would trim") if dry_run else ("deleted", "trimmed")
        out = [f"{delete} {name}" for name in self.deleted]
        out += [f"{trim} {name}: {dropped} of {total} lines older than {self.oldest}"
                for name, (dropped, total) in self.trimmed.items()]
        return out

    def summary(self, days: int) -> str:
        parts = []
        if self.deleted:
            n = len(self.deleted)
            parts.append(f"{n} run log{'' if n == 1 else 's'} deleted")
        parts += [f"{name} trimmed ({dropped} lines)" for name, (dropped, _) in self.trimmed.items()]
        return f"logs older than {days} days: " + "; ".join(parts) if parts else ""


def _date(text: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return None


def _line_date(line: str) -> dt.date | None:
    m = DATED_LINE.match(line)
    return _date(m.group(1)) if m else None


def kept_lines(lines: list[str], oldest: dt.date) -> list[str]:
    """The lines dated `oldest` or later. An undated line takes the date of the dated line above it; undated
    lines before the first dated one take its date. A file with no dated line is kept whole."""
    first = next((d for d in map(_line_date, lines) if d), None)
    if first is None:
        return lines
    kept, current = [], first
    for line in lines:
        current = _line_date(line) or current
        if current >= oldest:
            kept.append(line)
    return kept


def _replace(path: pathlib.Path, lines: list[str]) -> None:
    """Rewrite `path` through a temp file and a rename, so no reader sees half a file. Writers that open the
    file by name for each write (the runner's `tee -a`, launchd at each firing) carry on in the new one."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.writelines(lines)
    os.replace(tmp, path)


def prune(logs: pathlib.Path, today: dt.date, days: int, dry_run: bool = False) -> Pruned:
    """Delete or trim what's older than `days` days in `logs` (nothing when days <= 0)."""
    result = Pruned(oldest=today - dt.timedelta(days=days))
    if days <= 0 or not logs.is_dir():
        return result
    for path in sorted(logs.glob("*.log")):
        if not path.is_file():
            continue
        m = RUN_LOG.match(path.name)
        if m:
            date = _date(m.group(1))
            if date and date < result.oldest:
                if not dry_run:
                    path.unlink()
                result.deleted.append(path.name)
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        kept = kept_lines(lines, result.oldest)
        if len(kept) < len(lines):
            if not dry_run:
                _replace(path, kept)
            result.trimmed[path.name] = (len(lines) - len(kept), len(lines))
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help="days to keep (0 = keep everything)")
    ap.add_argument("--dry-run", action="store_true", help="print what would go; change nothing")
    ap.add_argument("--summary", action="store_true", help="one line for all the changes, or nothing")
    args = ap.parse_args(argv)
    if args.days < 0:
        ap.error("--days must be 0 or more")
    result = prune(paths.logs_dir(), dt.date.today(), args.days, args.dry_run)
    out = [result.summary(args.days)] if args.summary else result.lines(args.dry_run)
    for line in filter(None, out):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
