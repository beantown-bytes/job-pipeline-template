"""docs/install.md: the install guide stays accurate as files move and pins change.

Every engine path, relative link and anchor it names must exist, and so must every link into it from the other
docs. The Python floor it states, like the README's and onboarding's, must be the strictest Requires-Python
among the packages pinned in constraints.txt: a pin bump that raises the floor can't leave the docs promising a
Python that `pip install` rejects.
"""
from __future__ import annotations

import importlib.metadata
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
INSTALL = (DOCS / "install.md").read_text()


def anchor(heading: str) -> str:
    """A heading's GitHub anchor, as tests/test_readme.py computes it."""
    return re.sub(r"[^\w -]", "", heading).strip().lower().replace(" ", "-")


def pinned_packages() -> list[str]:
    lines = (ROOT / "constraints.txt").read_text().splitlines()
    return [line.split("==")[0].strip() for line in lines if "==" in line and not line.lstrip().startswith("#")]


def python_floor() -> tuple[int, int]:
    """The highest `>=X.Y` in the pinned packages' Requires-Python (read from the installed metadata, offline)."""
    floor = (0, 0)
    for name in pinned_packages():
        spec = importlib.metadata.metadata(name).get("Requires-Python") or ""
        for major, minor in re.findall(r">=\s*(\d+)\.(\d+)", spec):
            floor = max(floor, (int(major), int(minor)))
    return floor


class InstallDoc(unittest.TestCase):
    def test_every_engine_path_it_names_exists(self):
        text = re.sub(r"https?://\S+", "", INSTALL)   # a URL's own path (".../docs/install_linux.md") isn't ours
        named = set(re.findall(r"\b(?:src|scripts|docs|templates|tests)/[\w./-]*\w", text))
        self.assertIn("scripts/run-headless.sh", named)
        self.assertEqual(sorted(p for p in named if not (ROOT / p).exists()), [])

    def test_every_relative_link_resolves(self):
        links = [t.split("#")[0] for t in re.findall(r"\]\(([^)]+)\)", INSTALL) if "://" not in t and t[0] != "#"]
        self.assertTrue(links)
        self.assertEqual(sorted(t for t in links if not (DOCS / t).exists()), [])

    def test_links_into_it_point_at_headings(self):
        """Its own #anchors, and README.md's and docs/*.md's links to install.md#anchor."""
        headings = {anchor(h) for h in re.findall(r"^#+ (.+)$", INSTALL, re.MULTILINE)}
        used = set(re.findall(r"\]\(#([^)]+)\)", INSTALL))
        for doc in [ROOT / "README.md", *DOCS.glob("*.md")]:
            used |= set(re.findall(r"\]\((?:docs/)?install\.md#([^)]+)\)", doc.read_text()))
        self.assertGreaterEqual(len(used), 4)
        self.assertEqual(sorted(used - headings), [])

    def test_python_floor_matches_the_pins(self):
        major, minor = python_floor()
        self.assertGreaterEqual((major, minor), (3, 12))
        stated = f"Python {major}.{minor} or later"
        for doc in [DOCS / "install.md", ROOT / "README.md", DOCS / "onboarding.md"]:
            with self.subTest(doc=doc.name):
                self.assertIn(stated, doc.read_text())


if __name__ == "__main__":
    unittest.main()
