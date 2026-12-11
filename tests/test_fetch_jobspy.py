"""Offline tests for src/fetch_jobspy.py (JobSpy is never called: `scrape` is faked)."""
from __future__ import annotations

import datetime as dt
import json
import math
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

import blocklist  # noqa: E402
import fetch_jobspy as fj  # noqa: E402

TODAY = dt.date(2026, 11, 20)
NOW = dt.datetime(2026, 11, 20, 12, 5, tzinfo=dt.timezone.utc)          # Friday 7:05 AM ET
CRITERIA = {
    "search": {
        "locations": [{"name": "Austin, TX", "distance_miles": 30, "mode": ["hybrid"]},
                      {"name": "Remote (US)", "mode": ["remote"]}],
        "home_area": {"state": "TX", "towns": ["Austin", "Round Rock", "Cedar Park", "Georgetown"]},
        "ats_title_keywords": ["product marketing", "pmm", "go to market"],
        "exclude_title_terms": ["intern", "junior"],
        "max_posting_age_days": 60,
        "hours_old": 24,
    },
    "sources": {"jobspy": {
        "enabled": True, "sites": ["indeed", "glassdoor", "zip_recruiter", "google", "linkedin"],
        "linkedin": False, "queries": ["product marketing manager", "go-to-market manager", "PMM"],
        "results_per_query": 25, "jitter_seconds": [5, 15], "max_requests_per_site": 20,
        "time_budget_seconds": 360, "fetch_description_sites": ["glassdoor"],
    }},
}
SEARCH = fj.Search("indeed", "product marketing manager", "Austin, TX", 30, False)


def row(**kw):
    base = {"id": "in-1", "site": "indeed", "job_url": "https://www.indeed.com/viewjob?jk=1",
            "job_url_direct": "https://acme.com/jobs/1", "title": "Senior Product Marketing Manager",
            "company": "Acme, Inc.", "location": "Austin, TX, USA",
            "date_posted": dt.date(2026, 11, 19), "job_type": None, "interval": "yearly",
            "min_amount": 180000.0, "max_amount": 220000.0, "currency": "USD", "is_remote": False,
            "work_from_home_type": "Hybrid work", "description": "Own launches and messaging."}
    base.update(kw)
    return base


class FakeDF:
    """The two bits of pandas.DataFrame that sweep() uses."""
    def __init__(self, rows, errors=None):
        self.rows, self.attrs = rows, {"errors": errors or {}}

    def __len__(self):
        return len(self.rows)

    def to_dict(self, orient):
        assert orient == "records"
        return list(self.rows)


class BuildSearches(unittest.TestCase):
    def test_shape_and_order(self):
        s = fj.build_searches(CRITERIA)
        self.assertEqual(len(s), 3 * 2 * 4)                           # linkedin dropped
        self.assertNotIn("linkedin", {x.site for x in s})
        self.assertEqual([x.site for x in s[:5]], ["indeed", "glassdoor", "zip_recruiter", "google", "indeed"])
        self.assertEqual((s[0].location, s[0].distance, s[0].is_remote), ("Austin, TX", 30, False))
        self.assertEqual((s[4].location, s[4].is_remote), ("United States", True))

    def test_linkedin_only_when_enabled(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["linkedin"] = True
        self.assertIn("linkedin", fj.sites_from(crit))


class Lookback(unittest.TestCase):
    def marker(self, d, day, sent_at):
        (pathlib.Path(d) / f"{day}-delivered.json").write_text(json.dumps({"sent_at": sent_at}))

    def test_backfill_applies_on_its_date_only(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["backfill"] = {"date": dt.date(2026, 11, 24), "hours": 336}   # YAML gives a date
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(fj.lookback_hours(NOW, crit, pathlib.Path(d), dt.date(2026, 11, 24)), 336)
            self.assertEqual(fj.lookback_hours(NOW, crit, pathlib.Path(d), dt.date(2026, 11, 25)), 24)
            self.assertEqual(fj.lookback_hours(NOW, crit, pathlib.Path(d)), 24)

    def test_weekly_lookback_on_its_weekday(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["weekly_lookback"] = {"weekday": "Thursday", "hours": 336}
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(fj.lookback_hours(NOW, crit, pathlib.Path(d), dt.date(2026, 12, 10)), 336)  # Thu
            self.assertEqual(fj.lookback_hours(NOW, crit, pathlib.Path(d), dt.date(2026, 12, 11)), 24)   # Fri
            self.assertEqual(fj.wide_window(crit, dt.date(2026, 12, 10)), (336, "weekly"))
            self.assertIsNone(fj.wide_window(crit, None))

    def test_backfill_wins_over_weekly(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["weekly_lookback"] = {"weekday": "thursday", "hours": 336}
        crit["sources"]["jobspy"]["backfill"] = {"date": "2026-12-03", "hours": 1440}
        self.assertEqual(fj.wide_window(crit, dt.date(2026, 12, 3)), (1440, "backfill"))

    def test_max_lookback_configurable(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["max_lookback_hours"] = 48
        with tempfile.TemporaryDirectory() as d:
            self.marker(d, "2026-11-01", "2026-11-01T14:00:00Z")
            self.assertEqual(fj.lookback_hours(NOW, crit, pathlib.Path(d)), 48)

    def test_no_marker_uses_hours_old(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(fj.lookback_hours(NOW, CRITERIA, pathlib.Path(d)), 24)

    def test_monday_covers_weekend(self):
        monday = dt.datetime(2026, 11, 23, 12, 5, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            self.marker(d, "2026-11-20", "2026-11-20T12:20:00Z")
            self.assertEqual(fj.lookback_hours(monday, CRITERIA, pathlib.Path(d)), 73)   # 71.75h -> 72 + 1

    def test_clamped(self):
        with tempfile.TemporaryDirectory() as d:
            self.marker(d, "2026-11-19", "2026-11-19T14:51:53Z")           # 21h before NOW
            self.marker(d, "2026-11-01", "2026-11-01T14:00:00Z")
            self.assertEqual(fj.lookback_hours(NOW, CRITERIA, pathlib.Path(d)), 24)
            later = NOW + dt.timedelta(days=10)
            self.assertEqual(fj.lookback_hours(later, CRITERIA, pathlib.Path(d)), 96)


class NormalizeRow(unittest.TestCase):
    def test_yearly_pay_hybrid_home_area(self):
        j = fj.normalize_row(row(), "indeed", SEARCH)
        self.assertEqual((j.company, j.location, j.source), ("Acme", "Austin, TX", "jobspy:indeed"))
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (180000, 220000, "jobspy"))
        self.assertEqual((j.extra["workplace"], j.remote, j.posted), ("hybrid", False, "2026-11-19"))
        self.assertEqual(j.extra["locations"], ["Austin, TX"])

    def test_hourly_pay_is_not_converted(self):
        j = fj.normalize_row(row(interval="hourly", min_amount=80.0, max_amount=95.0, description="x"),
                             "indeed", SEARCH)
        self.assertIsNone(j.salary_max)
        self.assertEqual(j.extra["listed_pay"], "$80–$95 hourly")
        self.assertEqual(j.extra["pay_source"], "unknown")

    def test_pay_from_description_when_unlisted(self):
        j = fj.normalize_row(row(interval=None, min_amount=math.nan, max_amount=math.nan,
                                 description="Base pay: $190,000 - $230,000 per year"), "indeed", SEARCH)
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (190000, 230000, "description"))

    def test_remote_without_city(self):
        j = fj.normalize_row(row(location="USA", is_remote=True,
                                 work_from_home_type=math.nan), "glassdoor", SEARCH)
        self.assertEqual((j.location, j.extra["workplace"], j.remote), ("Remote", "remote", True))

    def test_foreign_country_kept_in_location(self):
        j = fj.normalize_row(row(location="Toronto, ON, Canada"), "indeed", SEARCH)
        self.assertEqual(j.location, "Toronto, ON, Canada")
        j = fj.normalize_row(row(location={"city": "Toronto", "state": "ON", "country": "canada"}),
                             "indeed", SEARCH)                               # dict form also accepted
        self.assertEqual(j.location, "Toronto, ON, Canada")

    def test_remote_multi_city_listings_share_a_key(self):
        a = fj.normalize_row(row(location="Raleigh, NC, USA", is_remote=True, work_from_home_type=None),
                             "indeed", SEARCH)
        b = fj.normalize_row(row(location="Washington, DC, USA", is_remote=True, work_from_home_type=None),
                             "indeed", SEARCH)
        self.assertEqual((a.location, a.key()), ("Remote", b.key()))
        self.assertEqual(a.extra["locations"], ["Raleigh, NC"])

    def test_remote_abroad_still_filtered(self):
        j = fj.normalize_row(row(location="Toronto, ON, Canada", is_remote=True, work_from_home_type=None),
                             "indeed", SEARCH)
        f = fj.fetch_ats.Filters.from_criteria(CRITERIA, TODAY)
        self.assertEqual(fj.fetch_ats.reject_reason(j, f), "location")

    def test_remote_city_string(self):
        j = fj.normalize_row(row(location="Remote, USA", is_remote=True, work_from_home_type=None),
                             "indeed", SEARCH)
        self.assertEqual((j.location, j.extra["workplace"]), ("Remote", "remote"))

    def test_google_ignores_is_remote(self):
        j = fj.normalize_row(row(location="Austin, TX", is_remote=True, work_from_home_type=None),
                             "google", SEARCH)
        self.assertIsNone(j.extra["workplace"])
        j = fj.normalize_row(row(location="Anywhere", is_remote=True, work_from_home_type=None), "google", SEARCH)
        self.assertEqual(j.extra["workplace"], "remote")

    def test_missing_url_or_title(self):
        self.assertIsNone(fj.normalize_row(row(job_url=math.nan), "indeed", SEARCH))
        self.assertIsNone(fj.normalize_row(row(title=""), "indeed", SEARCH))

    def test_single_figure_is_not_a_range(self):
        # 2026-11-20: Meta on ZipRecruiter showed "$153k" (min == max); the real range was $184k-$257k.
        j = fj.normalize_row(row(min_amount=153000.0, max_amount=153000.0, description=None),
                             "zip_recruiter", SEARCH)
        self.assertEqual((j.salary_min, j.salary_max), (None, None))
        self.assertEqual(j.extra["listed_pay"], "$153k yearly (single figure)")
        self.assertEqual(j.extra["pay_source"], "unknown")

    def test_single_figure_falls_back_to_description_range(self):
        j = fj.normalize_row(row(min_amount=153000.0, max_amount=153000.0,
                                 description="The range is $183,997 - $257,000 per year."), "indeed", SEARCH)
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (183997, 257000, "description"))
        self.assertIn("single figure", j.extra["listed_pay"])

    def test_decode_bigints(self):
        raw = {"status": {"postedAtUtc": {"seconds": "$n1788944657", "nanos": 0}},
               "cards": [{"x": "$n-5"}], "text": "$nope", "price": "$n12 off"}
        out = fj.decode_bigints(raw)
        self.assertEqual(out["status"]["postedAtUtc"]["seconds"], 1788944657)
        self.assertEqual(out["cards"][0]["x"], -5)
        self.assertEqual((out["text"], out["price"]), ("$nope", "$n12 off"))

    def test_company_cleanup(self):
        self.assertEqual(fj.clean_company("Upbound - Job Posting"), "Upbound")
        self.assertEqual(fj.clean_company("Block, Inc."), "Block")
        self.assertEqual(fj.clean_company("Foo Bar LLC"), "Foo Bar")
        self.assertEqual(fj.company_key("Crate & Barrel Holdings, Inc."), "crate and barrel holdings")


class IndeedEstimates(unittest.TestCase):
    def test_estimates_dropped_employer_pay_kept(self):
        import jobspy.indeed as ind
        from jobspy.indeed.model import Estimate, IndeedCompensation, Range, Salary
        original = ind.get_compensation
        try:
            fj.patch_indeed_estimates()
            patched = ind.get_compensation
            fj.patch_indeed_estimates()
            self.assertIs(ind.get_compensation, patched)                    # idempotent: not wrapped twice
            yearly = Salary(unitOfWork="YEAR", range=Range(min=150000, max=170000))
            estimate_only = IndeedCompensation(baseSalary=None, currencyCode=None,
                                               estimated=Estimate(baseSalary=yearly, currencyCode="USD"))
            pay = ind.get_compensation(estimate_only)
            self.assertEqual((pay.min_amount, pay.max_amount, pay.interval), (None, None, None))
            employer = IndeedCompensation(baseSalary=yearly, currencyCode="USD", estimated=None)
            pay = ind.get_compensation(employer)
            self.assertEqual((pay.min_amount, pay.max_amount, pay.currency), (150000, 170000, "USD"))
            self.assertEqual(original(estimate_only).min_amount, 150000)     # unpatched: the estimate leaks
        finally:
            ind.get_compensation = original


class Sweep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.sleeps: list[float] = []
        self.calls: list[dict] = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_sweep(self, responses, pool=None, clock=None, searches=None, criteria=None):
        def scrape(**kw):
            self.calls.append(kw)
            r = responses(kw)
            if isinstance(r, Exception):
                raise r
            return r
        return fj.sweep(criteria or CRITERIA, pool, scrape=scrape, sleep=self.sleeps.append, jitter=lambda a, b: a,
                        clock=clock or (lambda: 0.0), now=NOW, today=TODAY, new_dir=self.dir,
                        block_dir=self.dir, searches=searches)

    def test_description_rescues_generic_titles_only(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["search"]["description_keywords"] = ["product marketing", "go to market"]
        pmm = "You will lead product marketing / go-to-market for our payments platform."
        rows = [row(title="Senior Manager - Launch Strategy", description=pmm),                  # rescued
                row(id="2", job_url="u2", title="Senior Manager", description="Run the warehouse team."),
                row(id="3", job_url="u3", title="Junior Manager, Launches", description=pmm),    # excluded term
                row(id="4", job_url="u4", title="Senior Manager", description=pmm,
                    location="Denver, CO, USA", work_from_home_type="Onsite")]                    # location
        jobs, rep = self.run_sweep(lambda kw: FakeDF(rows), searches=[SEARCH], criteria=crit)
        self.assertEqual([j.title for j in jobs], ["Senior Manager - Launch Strategy"])
        self.assertEqual(jobs[0].extra["matched_on"], "description")
        self.assertEqual(rep["matched_on_description"], 1)
        self.assertEqual(rep["rejected"], {"title": 2, "location": 1})

    def test_wide_window_asks_indeed_for_more(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["backfill"] = {"date": TODAY.isoformat(), "hours": 1440}
        crit["sources"]["jobspy"]["wide_results_per_query"] = 100
        zr = fj.Search("zip_recruiter", "product marketing manager", "Austin, TX", 30, False)
        _, rep = self.run_sweep(lambda kw: FakeDF([]), searches=[SEARCH, zr], criteria=crit)
        self.assertEqual([(c["site_name"], c["results_wanted"], c["hours_old"]) for c in self.calls],
                         [(["indeed"], 100, 1440), (["zip_recruiter"], 25, 1440)])
        self.assertEqual(rep["window"], "backfill")

    def test_normal_day_keeps_results_per_query(self):
        crit = json.loads(json.dumps(CRITERIA))
        crit["sources"]["jobspy"]["wide_results_per_query"] = 100
        _, rep = self.run_sweep(lambda kw: FakeDF([]), searches=[SEARCH], criteria=crit)
        self.assertEqual(self.calls[0]["results_wanted"], 25)
        self.assertEqual(rep["window"], "since last digest")

    def test_no_description_keywords_means_title_only(self):
        rows = [row(title="Senior Manager, Launches", description="Product marketing everywhere.")]
        jobs, rep = self.run_sweep(lambda kw: FakeDF(rows), searches=[SEARCH])
        self.assertEqual((jobs, rep["rejected"]), ([], {"title": 1}))

    def test_filters_pool_and_pacing(self):
        rows = [row(),                                                              # kept
                row(id="2", job_url="u2", title="Account Executive"),               # title
                row(id="3", job_url="u3", location="Denver, CO, USA",
                    work_from_home_type="Hybrid"),                                  # location
                row(id="4", job_url="u4", company="Initech Inc"),                   # pool company
                row(id="5", job_url="u5", job_type=["internship"])]                 # employment type
        searches = fj.build_searches(CRITERIA)[:2]
        jobs, rep = self.run_sweep(lambda kw: FakeDF(rows), pool=[{"company": "Initech"}], searches=searches)
        self.assertEqual(len(jobs), 2)                                              # once per search
        self.assertEqual(rep["in_pool"], 2)
        self.assertEqual(rep["rejected"], {"title": 2, "location": 2, "employment_type": 2})
        self.assertEqual((rep["status"], rep["ok"], rep["postings_scanned"]), ("ok", 2, 10))
        self.assertEqual(self.sleeps, [5.0])                                        # between calls only
        self.assertEqual(self.calls[0]["site_name"], ["indeed"])
        self.assertEqual(self.calls[0]["hours_old"], 24)
        self.assertFalse(self.calls[0]["fetch_description"])
        self.assertTrue(self.calls[1]["fetch_description"])                         # glassdoor

    def test_429_blocks_site_for_the_day(self):
        def responses(kw):
            if kw["site_name"] == ["glassdoor"]:
                return FakeDF([], {"glassdoor": "response status code 429 (blocked: use a proxy)"})
            return FakeDF([row()])
        jobs, rep = self.run_sweep(responses)
        glassdoor_calls = [c for c in self.calls if c["site_name"] == ["glassdoor"]]
        self.assertEqual(len(glassdoor_calls), 1)                                   # never retried
        self.assertTrue(blocklist.is_blocked("jobspy:glassdoor", TODAY, self.dir))
        self.assertEqual([b["site"] for b in rep["blocked"]], ["glassdoor"])
        self.assertEqual(sum(e["status"] == "blocked" for e in rep["per_search"]), 6)
        self.assertEqual(len([c for c in self.calls if c["site_name"] == ["indeed"]]), 6)

    def test_already_blocked_site_is_skipped(self):
        blocklist.add("jobspy:indeed", "429 earlier", TODAY, self.dir)
        self.run_sweep(lambda kw: FakeDF([]))
        self.assertNotIn(["indeed"], [c["site_name"] for c in self.calls])

    def test_other_errors_are_reported_and_sweep_continues(self):
        def responses(kw):
            if kw["site_name"] == ["google"]:
                return FakeDF([], {"google": "no job data returned"})
            if kw["site_name"] == ["zip_recruiter"]:
                return RuntimeError("parser broke")
            return FakeDF([])
        _, rep = self.run_sweep(responses)
        self.assertEqual(len(self.calls), 24)
        self.assertEqual(len(rep["errors"]), 12)
        self.assertIn("RuntimeError: parser broke", {e["error"] for e in rep["errors"]})
        self.assertEqual(rep["blocked"], [])

    def test_time_budget(self):
        ticks = iter([0, 0, 100, 400] + [400] * 50)
        _, rep = self.run_sweep(lambda kw: FakeDF([]), clock=lambda: next(ticks))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(rep["status"], "partial (time budget)")

    def test_request_cap(self):
        crit_searches = [SEARCH] * 25
        _, rep = self.run_sweep(lambda kw: FakeDF([]), searches=crit_searches)
        self.assertEqual(len(self.calls), 20)
        self.assertEqual(sum(e["status"] == "capped" for e in rep["per_search"]), 5)


if __name__ == "__main__":
    unittest.main()
