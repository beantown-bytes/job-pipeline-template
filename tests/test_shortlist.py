"""Offline tests for src/shortlist.py and src/render_pdf.py."""
from __future__ import annotations

import copy
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

import render_pdf  # noqa: E402
import shortlist as sh  # noqa: E402
from schema import Job  # noqa: E402

CRITERIA = {
    "search": {"salary_floor_usd": 130000},
    "scoring": {"title_fit": 25, "skills_match": 25, "seniority": 15, "location_mode": 15, "comp": 10,
                "company_fit": 10, "shortlist_min_score": 60, "shortlist_max": 2},
}
REPORT = {"l1": {"status": "ok", "searches": 24, "ok": 17, "postings_scanned": 1234,
                 "errors": [{"site": "google", "search": "google: product marketing manager / remote US",
                             "error": "no job data returned"}] * 2,
                 "blocked": [{"site": "glassdoor", "error": "response status code 429"}],
                 "per_search": [{"site": "google", "status": "error"}] * 2
                               + [{"site": "google", "status": "ok"}] * 4},
          "l2": {"ok": 2, "per_board": [{}, {}, {}], "postings_scanned": 500,
                 "errors": [{"company": "Gone", "ats": "lever:gone", "error": "HTTP 404"}], "blocked": []}}


def job(company, title, smin=None, smax=None, posted="2026-11-10"):
    return Job(company, title, "Remote - US", f"https://example.com/{company}/{title.replace(' ', '-')}",
               "ats:greenhouse", posted=posted, remote=True, salary_min=smin, salary_max=smax,
               extra={"workplace": "remote"})


def score(j, total, reason="Owns B2B launches; remote US.", flags=None):
    # Spread `total` across dimensions without exceeding any weight.
    weights = sh.weights_from(CRITERIA)
    bd, left = {}, total
    for d in sh.DIMENSIONS:
        bd[d] = min(weights[d], left)
        left -= bd[d]
    return {"key": j.key(), "breakdown": bd, "score": total, "reason": reason, "flags": flags or []}


class Validate(unittest.TestCase):
    def setUp(self):
        self.jobs = [job("Acme", "Senior Product Marketing Manager", 150000, 180000),
                     job("Beta", "Principal Product Marketing Manager")]
        self.scores = [score(self.jobs[0], 90), score(self.jobs[1], 80)]

    def test_valid(self):
        self.assertEqual(len(sh.validate_scores(self.jobs, self.scores, sh.weights_from(CRITERIA))), 2)

    def test_problems_are_all_reported(self):
        bad = copy.deepcopy(self.scores)
        bad[0]["breakdown"]["comp"] = 11          # over weight, and sum now mismatches
        bad[1]["reason"] = " "
        bad.append({**bad[1], "key": "nobody|nothing|nowhere"})
        with self.assertRaises(sh.ScoreError) as cm:
            sh.validate_scores(self.jobs, bad, sh.weights_from(CRITERIA))
        msg = str(cm.exception)
        for needle in ("comp=11", "!= breakdown sum", "reason is empty", "matches no job"):
            self.assertIn(needle, msg)

    def test_old_dimension_name_is_named(self):
        """A scores file written before the rename (2026-12-10) says what's wrong, not just 'invalid'."""
        old = copy.deepcopy(self.scores)
        for s in old:
            s["breakdown"]["stack_match"] = s["breakdown"].pop("skills_match")
        with self.assertRaises(sh.ScoreError) as cm:
            sh.validate_scores(self.jobs, old, sh.weights_from(CRITERIA))
        msg = str(cm.exception)
        self.assertIn("unknown keys ['stack_match'], is missing ['skills_match']", msg)
        self.assertIn("(stack_match was renamed skills_match)", msg)

    def test_old_criteria_key_gets_a_hint(self):
        crit = copy.deepcopy(CRITERIA)
        crit["scoring"]["stack_match"] = crit["scoring"].pop("skills_match")
        with self.assertRaises(sh.ScoreError) as cm:
            sh.weights_from(crit)
        self.assertIn("missing ['skills_match'] (stack_match was renamed skills_match)", str(cm.exception))

    def test_build_cli_reports_the_old_key_without_a_traceback(self):
        import os, subprocess, json as _json
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            (home / "new").mkdir()
            (home / "criteria.yaml").write_text(
                "scoring: {title_fit: 25, skills_match: 25, seniority: 15, location_mode: 15, comp: 10, "
                "company_fit: 10}\n")
            j = self.jobs[0]
            (home / "new" / "2026-11-18.json").write_text(_json.dumps([j.to_dict()]))
            s = score(j, 90)
            s["breakdown"]["stack_match"] = s["breakdown"].pop("skills_match")
            (home / "new" / "2026-11-18-scores.json").write_text(_json.dumps([s]))
            out = subprocess.run([sys.executable, "src/shortlist.py", "build", "2026-11-18"],
                                 cwd=pathlib.Path(__file__).resolve().parent.parent,
                                 env={**os.environ, "JOB_PIPELINE_HOME": d}, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("stack_match was renamed skills_match", out.stderr)
        self.assertNotIn("Traceback", out.stderr)

    def test_unscored_and_duplicate(self):
        with self.assertRaises(sh.ScoreError) as cm:
            sh.validate_scores(self.jobs, [self.scores[0], self.scores[0]], sh.weights_from(CRITERIA))
        self.assertIn("duplicate key", str(cm.exception))
        self.assertIn("1 job(s) not scored", str(cm.exception))


class Build(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            job("Acme", "Senior Product Marketing Manager", 150000, 180000),
            job("Beta", "Principal Product Marketing Manager"),          # pay unknown: kept
            job("Gamma", "Senior Product Marketer", 100000, 125000),     # max below floor
            job("Delta", "Product Marketing Manager", 140000, 170000),   # overflow (max 2)
            job("Eps", "Associate Product Marketer"),                    # below threshold
            job("Staffco", "Senior Product Marketing Manager"),          # excluded company
        ]
        self.scores = [score(self.jobs[0], 92), score(self.jobs[1], 85, flags=["pay unknown"]),
                       score(self.jobs[2], 88, flags=["below floor"]), score(self.jobs[3], 70),
                       score(self.jobs[4], 40), score(self.jobs[5], 95, flags=["excluded company"])]
        self.sl = sh.build(self.jobs, self.scores, CRITERIA, "2026-11-18", REPORT)

    def test_buckets_and_ranking(self):
        names = lambda es: [e.job.company for e in es]  # noqa: E731
        self.assertEqual(names(self.sl.shown), ["Acme", "Beta"])
        self.assertEqual(names(self.sl.overflow), ["Delta"])
        self.assertEqual(names(self.sl.below_floor), ["Gamma"])
        self.assertEqual(names(self.sl.below_threshold), ["Eps"])
        self.assertEqual(names(self.sl.excluded), ["Staffco"])

    def test_per_company_cap_backfills(self):
        crit = {**CRITERIA, "scoring": {**CRITERIA["scoring"], "shortlist_max": 4, "shortlist_max_per_company": 2}}
        jobs = [job("Big", f"Product Marketer {i}") for i in range(4)] + [job("Small", "Product Marketing Manager")]
        scores = [score(j, 90 - i) for i, j in enumerate(jobs[:4])] + [score(jobs[4], 70)]
        sl = sh.build(jobs, scores, crit, "2026-11-18")
        self.assertEqual([e.job.title for e in sl.shown], ["Product Marketer 0", "Product Marketer 1", "Product Marketing Manager"])
        self.assertEqual([e.job.title for e in sl.capped], ["Product Marketer 2", "Product Marketer 3"])
        self.assertEqual(sl.overflow, [])
        md = sh.render_markdown(sl)
        self.assertIn("**Over the 2-per-company cap (2):**", md)
        self.assertIn("2 over the per-company cap", sh.render_email_html(sl))
        with tempfile.TemporaryDirectory() as d:
            render_pdf.render(sl, pathlib.Path(d) / "cap.pdf")

    def test_no_cap_configured(self):
        jobs = [job("Big", f"Product Marketer {i}") for i in range(3)]
        sl = sh.build(jobs, [score(j, 80) for j in jobs], CRITERIA, "2026-11-18")   # max 2, no cap
        self.assertEqual((len(sl.shown), len(sl.overflow), len(sl.capped)), (2, 1, 0))

    def test_capped_case_insensitive_company(self):
        crit = {**CRITERIA, "scoring": {**CRITERIA["scoring"], "shortlist_max_per_company": 1}}
        jobs = [job("Globex", "Product Marketer"), job("globex ", "Product Marketing Manager")]
        sl = sh.build(jobs, [score(jobs[0], 90), score(jobs[1], 85)], crit, "2026-11-18")
        self.assertEqual((len(sl.shown), len(sl.capped)), (1, 1))

    def test_excluded_role_kept_off_whatever_its_score(self):
        jobs = [job("Acme", "Senior Product Marketing Manager"), job("Initech", "Regional Sales Manager")]
        sl = sh.build(jobs, [score(jobs[0], 80), score(jobs[1], 95, flags=["excluded role"])], CRITERIA, "2026-11-18")
        self.assertEqual([e.job.company for e in sl.shown], ["Acme"])
        self.assertEqual([e.job.company for e in sl.excluded_roles], ["Initech"])
        self.assertIn("**Excluded role types (1):**\n- Regional Sales Manager · Initech (95): Owns B2B launches; "
                      "remote US. _[excluded role]_ [link](https://example.com/Initech/Regional-Sales-Manager)",
                      sh.render_markdown(sl))
        self.assertIn("Not shortlisted: 1 excluded role types.", sh.render_email_html(sl))
        with tempfile.TemporaryDirectory() as d:
            render_pdf.render(sl, pathlib.Path(d) / "roles.pdf")

    def test_both_exclusion_flags_listed_once(self):
        jobs = [job("Staffco", "Sales Recruiter")]
        sl = sh.build(jobs, [score(jobs[0], 90, flags=["excluded company", "excluded role"])], CRITERIA, "2026-11-18")
        self.assertEqual(([e.job.company for e in sl.excluded], sl.excluded_roles, sl.shown), (["Staffco"], [], []))
        self.assertEqual(sh.render_markdown(sl).count("Sales Recruiter"), 1)

    def test_above_level_kept_off_whatever_its_score(self):
        jobs = [job("Acme", "Senior Product Marketing Manager"), job("Initech", "VP of Product Marketing")]
        sl = sh.build(jobs, [score(jobs[0], 80), score(jobs[1], 92, flags=["above level"])], CRITERIA, "2026-11-18")
        self.assertEqual([e.job.company for e in sl.shown], ["Acme"])
        self.assertEqual([e.job.company for e in sl.above_level], ["Initech"])
        self.assertIn("**Above your level (1):**\n- VP of Product Marketing · Initech (92): Owns B2B launches; "
                      "remote US. _[above level]_ [link](https://example.com/Initech/VP-of-Product-Marketing)",
                      sh.render_markdown(sl))
        self.assertIn("Not shortlisted: 1 above your level.", sh.render_email_html(sl))
        with tempfile.TemporaryDirectory() as d:
            render_pdf.render(sl, pathlib.Path(d) / "above.pdf")

    def test_above_level_listed_once(self):
        """An exclusion flag wins; above level wins over pay below the floor."""
        jobs = [job("Staffco", "VP of Sales"), job("Initech", "Director, Product Marketing", smax=90000)]
        sl = sh.build(jobs, [score(jobs[0], 90, flags=["excluded role", "above level"]),
                             score(jobs[1], 85, flags=["above level"])], CRITERIA, "2026-11-18")
        self.assertEqual([e.job.company for e in sl.excluded_roles], ["Staffco"])
        self.assertEqual(([e.job.company for e in sl.above_level], sl.below_floor, sl.shown), (["Initech"], [], []))
        md = sh.render_markdown(sl)
        self.assertEqual((md.count("VP of Sales"), md.count("Director, Product Marketing")), (1, 1))

    def test_tie_breaks_on_newer_posting(self):
        jobs = [job("Old", "Product Marketer", posted="2026-10-01"), job("New", "Product Marketer", posted="2026-11-15")]
        sl = sh.build(jobs, [score(jobs[0], 80), score(jobs[1], 80)], CRITERIA, "2026-11-18")
        self.assertEqual([e.job.company for e in sl.shown], ["New", "Old"])

    def test_markdown(self):
        md = sh.render_markdown(self.sl)
        self.assertTrue(md.startswith("# Job matches: 2026-11-18"))
        self.assertIn("2 shortlisted from 6 new jobs; company boards: 2/3 ok, 500 postings scanned", md)
        self.assertIn("## 1. Senior Product Marketing Manager · Acme (92)", md)
        self.assertIn("- **Pay:** $150k–$180k", md)
        self.assertIn("- **Pay:** pay unknown", md)
        self.assertIn("- **Flags:** pay unknown", md)
        self.assertIn("**Pay max below $130k floor (1):**", md)
        self.assertIn("Senior Product Marketer · Gamma (88, $100k–$125k): Owns B2B launches; remote US. "
                      "_[below floor]_ [link](https://example.com/Gamma/Senior-Product-Marketer)", md)
        self.assertIn("- Associate Product Marketer · Eps (40): Owns B2B launches; remote US. "
                      "[link](https://example.com/Eps/Associate-Product-Marketer)", md)
        self.assertIn("Board error: Gone (lever:gone): HTTP 404", md)
        self.assertIn("500 postings scanned; broad sweep: 1,234 postings from 17/24 searches.", md)
        self.assertIn("Broad sweep error: google failed 2 of 6 searches (no job data returned)", md)
        self.assertIn("Blocked for today: glassdoor (broad sweep): response status code 429", md)
        self.assertNotIn("Broad sweep (JobSpy)", md)                     # status ok: no status note
        self.assertNotIn("Staffco (95)\n- **Location", md)

    def test_score_line_names_skills(self):
        line = sh.fmt_breakdown(self.sl.shown[0])
        self.assertTrue(line.startswith("title "), line)
        self.assertIn(" · skills ", line)
        self.assertNotIn("stack", line)

    def test_email_html_escapes(self):
        jobs = [job("A&B <Co>", "Senior Product Marketer")]
        sl = sh.build(jobs, [score(jobs[0], 90, reason='Uses "Gong" & <Figma>')], CRITERIA, "2026-11-18")
        out = sh.render_email_html(sl)
        self.assertIn("A&amp;B &lt;Co&gt;", out)
        self.assertIn("&quot;Gong&quot; &amp; &lt;Figma&gt;", out)
        self.assertNotIn("<Co>", out)

    def test_source_warnings(self):
        report = copy.deepcopy(REPORT)
        report["l1"]["errors"] = [{"site": "zip_recruiter", "error": "response status code 403"}]
        report["l1"]["per_search"] = ([{"site": "indeed", "status": "ok"}] * 3
                                      + [{"site": "zip_recruiter", "status": "error"}]
                                      + [{"site": "zip_recruiter", "status": "blocked"}] * 2)
        sl = sh.build([], [], CRITERIA, "2026-11-18", report)
        want = "Broad sweep: zip_recruiter returned nothing (0 of 3 searches worked: response status code 403)"
        self.assertEqual(sh.source_warnings(sl), [want])
        md = sh.render_markdown(sl)
        self.assertLess(md.index(f"**Warning:** {want}"), md.index("No new matches today"))  # above the jobs
        self.assertIn(f"<b>Warning:</b> {want}", sh.render_email_html(sl))

    def test_source_warnings_none_when_every_site_works(self):
        self.assertEqual(sh.source_warnings(sh.build([], [], CRITERIA, "2026-11-18", REPORT)), [])  # google: 4 ok
        self.assertEqual(sh.source_warnings(sh.build([], [], CRITERIA, "2026-11-18")), [])          # no report
        self.assertNotIn("Warning:", sh.render_markdown(sh.build([], [], CRITERIA, "2026-11-18", REPORT)))

    def test_source_warnings_all_boards_failed(self):
        report = copy.deepcopy(REPORT)
        report["l2"]["ok"] = 0
        sl = sh.build([], [], CRITERIA, "2026-11-18", report)
        self.assertIn("Company boards: 0 of 3 boards worked", sh.source_warnings(sl))

    def test_pool_warnings_in_run_notes(self):
        sl = sh.build([], [], CRITERIA, "2026-11-18", {**REPORT, "pool_warnings": ["companies.yaml entry 3 (X): bad ats"]})
        self.assertIn("- Company list: companies.yaml entry 3 (X): bad ats", sh.render_markdown(sl))

    def test_extra_run_notes(self):
        sl = sh.build([], [], CRITERIA, "2026-11-18")
        self.assertNotIn("## Run notes", sh.render_markdown(sl))
        sl.notes = ["Project save skipped (headless run)"]
        self.assertIn("## Run notes\n\n- Project save skipped (headless run)", sh.render_markdown(sl))
        self.assertIn("<li>Project save skipped (headless run)</li>", sh.render_email_html(sl))

    def test_zero_matches(self):
        sl = sh.build([], [], CRITERIA, "2026-11-18", REPORT)
        self.assertIn("**No new matches today.**", sh.render_markdown(sl))
        self.assertIn("No new matches today.", sh.render_email_html(sl))

    def test_pdf(self):
        with tempfile.TemporaryDirectory() as d:
            for sl in (self.sl, sh.build([], [], CRITERIA, "2026-11-18")):
                out = pathlib.Path(d) / "x.pdf"
                render_pdf.render(sl, out)
                self.assertTrue(out.read_bytes().startswith(b"%PDF"))
            self.assertRegex(sh.file_reference(out), r"^sha256:[0-9a-f]{64}:/")


if __name__ == "__main__":
    unittest.main()
