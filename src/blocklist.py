"""Per-day site blocklist.

AGENTS.md: on HTTP 429 / block, stop that site for the day. A block is written to
user/new/blocked-YYYY-MM-DD.json (gitignored) so later runs the same day honor it.
Site names: "ats:greenhouse", "jobspy:indeed", ...
"""
from __future__ import annotations
import datetime as dt
import json
import pathlib

import paths


def _path(day: dt.date, block_dir: pathlib.Path) -> pathlib.Path:
    return block_dir / f"blocked-{day.isoformat()}.json"


def load(day: dt.date | None = None, block_dir: pathlib.Path | None = None) -> dict[str, str]:
    """Return {site: reason} for sites blocked on `day` (default today). block_dir: default paths.new_dir()."""
    p = _path(day or dt.date.today(), block_dir or paths.new_dir())
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def is_blocked(site: str, day: dt.date | None = None, block_dir: pathlib.Path | None = None) -> bool:
    return site in load(day, block_dir)


def add(site: str, reason: str, day: dt.date | None = None, block_dir: pathlib.Path | None = None) -> None:
    day = day or dt.date.today()
    block_dir = block_dir or paths.new_dir()
    blocked = load(day, block_dir)
    blocked[site] = reason
    block_dir.mkdir(parents=True, exist_ok=True)
    _path(day, block_dir).write_text(json.dumps(blocked, indent=2) + "\n")
