"""The agent rules file and the headless prompts: one rules file for any tool, nothing personal in them.

AGENTS.md holds the rules; CLAUDE.md only imports it. The engine's rules and prompts name no recipient:
scripts/run-headless.sh fills {{EMAIL_TO}} from delivery.email_to at run time.
"""
from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PROMPTS = ("scripts/headless-prompt.md", "scripts/headless-not-started-prompt.md")


def engine_text_files() -> list[pathlib.Path]:
    files = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md", ROOT / "docs" / "scoring.md"]
    files += [p for p in sorted((ROOT / "scripts").rglob("*")) if p.is_file() and p.suffix in (".md", ".sh", ".py", ".json")]
    return files


class AgentRules(unittest.TestCase):
    def test_claude_md_only_imports_agents_md(self):
        self.assertEqual((ROOT / "CLAUDE.md").read_text().strip(), "@AGENTS.md")

    def test_agents_md_has_every_section(self):
        text = (ROOT / "AGENTS.md").read_text()
        for heading in ("## Hard rules", "## Source of truth", "## Daily run (scheduled)", "## Code conventions"):
            self.assertIn(heading, text)
        for step in range(1, 8):
            self.assertRegex(text, rf"(?m)^{step}\. ", f"daily step {step}")

    def test_hard_rules_keep_their_meaning(self):
        rules = (ROOT / "AGENTS.md").read_text().split("## Hard rules", 1)[1].split("\n## ", 1)[0]
        for needle in ("Never submit applications", "delivery.email_to", "[TBD]", "linkedin: true", "429",
                       "Verify every company ATS slug", "pay unknown"):
            self.assertIn(needle, rules)

    def test_no_email_address_in_engine_rules_or_scripts(self):
        for path in engine_text_files():
            found = EMAIL.search(path.read_text())
            self.assertIsNone(found, f"{path.relative_to(ROOT)} names an address: use delivery.email_to")

    def test_prompts_get_the_recipient_from_the_runner(self):
        runner = (ROOT / "scripts" / "run-headless.sh").read_text()
        self.assertIn("src/deliver.py recipient", runner)
        for rel in PROMPTS:
            self.assertIn("{{EMAIL_TO}}", (ROOT / rel).read_text(), rel)
        self.assertEqual(runner.count(r"\{\{EMAIL_TO\}\}"), len(PROMPTS))


if __name__ == "__main__":
    unittest.main()
