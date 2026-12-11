"""README.md and LICENSE: the template's front page stays accurate as files move.

Every engine path and relative link the README names must exist, so a renamed file can't leave a newcomer
with a dead pointer. The license is the one decided in docs/decisions/template.md.
"""
from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()


class Readme(unittest.TestCase):
    def test_every_engine_path_it_names_exists(self):
        named = set(re.findall(r"\b(?:src|scripts|docs|templates|tests)/[\w./-]*\w", README))
        self.assertIn("docs/onboarding.md", named)
        self.assertEqual(sorted(p for p in named if not (ROOT / p).exists()), [])

    def test_every_relative_link_resolves(self):
        links = [t.split("#")[0] for t in re.findall(r"\]\(([^)]+)\)", README) if "://" not in t and t[0] != "#"]
        self.assertTrue(links)
        self.assertEqual(sorted(t for t in links if not (ROOT / t).exists()), [])

    def test_anchors_point_at_headings(self):
        anchors = {re.sub(r"[^\w -]", "", h).strip().lower().replace(" ", "-")
                   for h in re.findall(r"^#+ (.+)$", README, re.MULTILINE)}
        used = set(re.findall(r"\]\(#([^)]+)\)", README))
        self.assertTrue(used)
        self.assertEqual(sorted(used - anchors), [])

    def test_quick_start_begins_with_a_private_copy_not_a_fork(self):
        """Forks of a public repo are public. The warning mentions forks to say why; the quick start never does."""
        quick_start = README[README.index("## Quick start"):README.index("## Your files")]
        step1 = quick_start[:quick_start.index("2. ")]
        self.assertIn("Use this template", step1)
        self.assertIn("**Private**", step1)
        self.assertNotIn("fork", quick_start.lower())

    def test_license_is_mit_with_the_recorded_holder(self):
        text = (ROOT / "LICENSE").read_text()
        self.assertTrue(text.startswith("MIT License\n"))
        holder = [line for line in text.splitlines() if line.startswith("Copyright (c) ")]
        self.assertEqual(len(holder), 1, holder)
        decision = (ROOT / "docs" / "decisions" / "template.md").read_text()
        self.assertIn(f"**MIT**, `{holder[0]}`", decision)   # the license row of the decision table


if __name__ == "__main__":
    unittest.main()
