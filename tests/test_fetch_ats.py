"""Offline tests for src/fetch_ats.py. Run: python -m unittest discover -s tests"""
from __future__ import annotations

import datetime as dt
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import blocklist  # noqa: E402
import fetch_ats as fa  # noqa: E402

EXAMPLE_CRITERIA = ROOT / "templates" / "criteria.example.yaml"

TODAY = dt.date(2026, 11, 17)
# The fictional persona of templates/: a product marketing manager in Austin, TX.
TOWNS = ("Austin", "Round Rock", "Cedar Park", "Pflugerville", "Georgetown", "San Marcos", "Leander", "Kyle")
HOME = fa.HomeArea("TX", TOWNS, ("Greater Austin",))
COLUMBUS = fa.HomeArea("OH", ("Columbus", "Dublin", "Westerville"), ("Greater Columbus",))
CRITERIA = {
    "search": {
        # "pr" is a whole word: it never matches "Product" or "Procurement".
        "ats_title_keywords": ["product marketing", "pmm", "go to market", "pr", "full stack marketer"],
        "exclude_title_terms": ["intern", "internship", "junior", "entry level", "new grad", "part-time"],
        "home_area": {"state": "TX", "metro_aliases": ["Greater Austin"], "towns": list(TOWNS)},
        "max_posting_age_days": 60,
    },
    "sources": {"ats_feeds": {"providers": ["greenhouse", "lever", "ashby"], "pause_seconds": 0}},
}

GH_POSTING = {
    "id": 101, "title": "Senior Product Marketing Manager", "company_name": "Acme",
    "absolute_url": "https://boards.greenhouse.io/acme/jobs/101",
    "location": {"name": "Austin, TX"},
    "offices": [{"name": "Austin"}],
    "metadata": [{"name": "Workplace Type", "value": "Hybrid", "value_type": "single_select"}],
    "first_published": "2026-11-10T09:00:00-05:00",
    "departments": [{"name": "Marketing"}],
    "content": "&lt;p&gt;Own launches and messaging.&lt;/p&gt;&lt;div class=&quot;pay-range&quot;&gt;"
               "&lt;span&gt;$180,000&lt;/span&gt;&lt;span class=&quot;divider&quot;&gt;&amp;mdash;"
               "&lt;/span&gt;&lt;span&gt;$220,000 USD&lt;/span&gt;&lt;/div&gt;",
}
LEVER_POSTING = {
    "id": "abc", "text": "Principal Product Marketing Manager", "hostedUrl": "https://jobs.lever.co/acme/abc",
    "createdAt": 1792767640768, "workplaceType": "remote",
    "categories": {"location": "Remote - US", "allLocations": ["Remote - US"], "commitment": "Full-time",
                   "team": "Marketing"},
    "descriptionPlain": "Acme sells payroll software to small businesses.",
    "lists": [{"text": "What you'll do", "content": "<li>Ship</li>"}],
    "additionalPlain": "The US base range is $87,069-$124,385 plus equity.",
    "salaryRange": {"min": 190000, "max": 240000, "currency": "USD", "interval": "per-year-salary"},
}
ASHBY_POSTING = {
    "id": "x1", "title": " Senior Product Marketing Manager, Payments ", "location": "New York, NY (HQ)",
    "secondaryLocations": [{"location": "Remote (Canada)"}, {"location": "Remote (US)"}],
    "isRemote": True, "workplaceType": "Hybrid", "isListed": True, "employmentType": "FullTime",
    "jobUrl": "https://jobs.ashbyhq.com/acme/x1", "publishedAt": "2026-11-01T17:12:35.753+00:00",
    "descriptionPlain": "Acme moves $275B in annualized spend.",
    "compensation": {
        "compensationTierSummary": "$211.4K – $290.6K • Offers Equity",
        "summaryComponents": [
            {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "USD",
             "minValue": 211400, "maxValue": 290600},
            {"compensationType": "EquityPercentage", "interval": "NONE", "minValue": None, "maxValue": None},
        ],
    },
}


class FakeResponse:
    def __init__(self, status: int, payload=None, bad_json: bool = False):
        self.status_code, self._payload, self._bad = status, payload, bad_json

    def json(self):
        if self._bad:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    """Maps a substring of the URL to a FakeResponse; records calls."""

    def __init__(self, routes: dict[str, FakeResponse]):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return FakeResponse(404, {"error": "not found"})


class ParseAts(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(fa.parse_ats("Greenhouse:airbnb"), ("greenhouse", "airbnb"))

    def test_invalid(self):
        for bad in ("airbnb", "workday:acme", "lever:", "lever:../x", "ashby:a b", "lever:a?x=1"):
            with self.assertRaises(ValueError, msg=bad):
                fa.parse_ats(bad)


class Network(unittest.TestCase):
    def test_verify_ok_including_empty_board(self):
        s = FakeSession({"boards/acme/": FakeResponse(200, {"jobs": [], "meta": {"total": 0}})})
        self.assertTrue(fa.verify_slug("greenhouse:acme", s))

    def test_verify_404(self):
        check, _ = fa.check_board("lever:nope", FakeSession({}))
        self.assertFalse(check.ok)
        self.assertEqual(check.status, 404)
        self.assertFalse(check.blocked)

    def test_verify_wrong_shape_and_non_json(self):
        s = FakeSession({"postings/acme": FakeResponse(200, {"ok": False})})
        self.assertFalse(fa.verify_slug("lever:acme", s))
        s = FakeSession({"job-board/acme": FakeResponse(200, bad_json=True)})
        self.assertFalse(fa.verify_slug("ashby:acme", s))

    def test_verify_blocked(self):
        check, _ = fa.check_board("ashby:acme", FakeSession({"acme": FakeResponse(429)}))
        self.assertTrue(check.blocked)
        self.assertFalse(check.ok)

    def test_greenhouse_company_name(self):
        s = FakeSession({"acme": FakeResponse(200, {"jobs": [GH_POSTING]})})
        check, postings = fa.check_board("greenhouse:acme", s)
        self.assertEqual((check.company_name, check.job_count, len(postings)), ("Acme", 1, 1))


class Normalize(unittest.TestCase):
    def test_greenhouse(self):
        j = fa.normalize_greenhouse("Acme", GH_POSTING, "greenhouse:acme")
        self.assertEqual((j.title, j.location, j.posted, j.remote),
                         ("Senior Product Marketing Manager", "Austin, TX", "2026-11-10", False))
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (180000, 220000, "description"))
        self.assertEqual(j.extra["workplace"], "hybrid")
        self.assertIn("Own launches and messaging.", j.description)
        self.assertNotIn("<", j.description)
        self.assertEqual(j.source, "ats:greenhouse")

    def test_greenhouse_offices_only_fill_vague_locations(self):
        f = fa.Filters.from_criteria(CRITERIA, TODAY)
        base = {**GH_POSTING, "metadata": [{"name": "Workplace Type", "value": "Remote"}]}
        canada_twin = {**base, "location": {"name": "Remote Canada"},
                       "offices": [{"name": "Remote Canada"}, {"name": "Remote US"}]}
        vague = {**base, "location": {"name": "Remote"}, "offices": [{"name": "Remote US"}]}
        j = fa.normalize_greenhouse("Acme", canada_twin, "greenhouse:acme")
        self.assertEqual(j.extra["locations"], ["Remote Canada"])
        self.assertEqual(fa.reject_reason(j, f), "location")
        j = fa.normalize_greenhouse("Acme", vague, "greenhouse:acme")
        self.assertEqual(j.extra["locations"], ["Remote", "Remote US"])
        self.assertIsNone(fa.reject_reason(j, f))

    def test_lever_structured_salary_wins(self):
        j = fa.normalize_lever("Acme", LEVER_POSTING, "lever:acme")
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (190000, 240000, "ats"))
        self.assertTrue(j.remote)
        self.assertEqual(j.posted, "2026-10-23")
        self.assertIn("Ship", j.description)

    def test_lever_text_salary_fallback(self):
        p = {**LEVER_POSTING, "salaryRange": None}
        j = fa.normalize_lever("Acme", p, "lever:acme")
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (87069, 124385, "description"))

    def test_ashby(self):
        j = fa.normalize_ashby("Acme", ASHBY_POSTING, "ashby:acme")
        self.assertEqual(j.title, "Senior Product Marketing Manager, Payments")
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (211400, 290600, "ats"))
        self.assertFalse(j.remote)            # workplaceType Hybrid wins over isRemote
        self.assertEqual(j.extra["locations"], ["New York, NY (HQ)", "Remote (Canada)", "Remote (US)"])

    def test_ashby_office_labels_use_address(self):
        # Real Ashby board shapes: office labels with no place in them, and isRemote true even on hybrid jobs.
        f = fa.Filters.from_criteria(CRITERIA, TODAY)
        kaunas = {**ASHBY_POSTING, "title": "Senior Product Marketing Manager", "location": "Kaunas Office",
                  "secondaryLocations": [], "isRemote": True, "workplaceType": "Hybrid",
                  "address": {"postalAddress": {"addressCountry": "Lithuania", "addressLocality": "Kaunas"}}}
        sf = {**kaunas, "location": "Acme SF", "address": {"postalAddress": {
              "addressLocality": "San Francisco", "addressRegion": "California", "addressCountry": "United States"}}}
        hq = {**kaunas, "location": "HQ", "address": {"postalAddress": {
              "addressLocality": "Austin", "addressRegion": "Texas", "addressCountry": "United States"}}}
        j = fa.normalize_ashby("Acme", kaunas, "ashby:acme")
        self.assertEqual((j.location, j.extra["locations"], j.extra["workplace"]),
                         ("Kaunas Office", ["Kaunas Office (Lithuania)"], "hybrid"))
        self.assertEqual(fa.reject_reason(j, f), "location")
        self.assertEqual(fa.reject_reason(fa.normalize_ashby("Acme", sf, "ashby:acme"), f), "location")
        self.assertIsNone(fa.reject_reason(fa.normalize_ashby("Acme", hq, "ashby:acme"), f))
        # Hybrid NY HQ with a "Remote (US)" secondary location is still kept.
        self.assertIsNone(fa.reject_reason(fa.normalize_ashby("Acme", ASHBY_POSTING, "ashby:acme"), f))

    def test_pay_unknown_is_flagged_not_invented(self):
        p = {**GH_POSTING, "content": "&lt;p&gt;Competitive pay.&lt;/p&gt;"}
        j = fa.normalize_greenhouse("Acme", p, "greenhouse:acme")
        self.assertEqual((j.salary_min, j.salary_max, j.extra["pay_source"]), (None, None, "unknown"))

    def test_fetch_board_skips_unlisted_ashby(self):
        hidden = {**ASHBY_POSTING, "id": "x2", "isListed": False}
        s = FakeSession({"acme": FakeResponse(200, {"jobs": [ASHBY_POSTING, hidden]})})
        self.assertEqual(len(fa.fetch_board("ashby:acme", "Acme", s)), 1)


class Pay(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(fa.parse_pay_text("$211.4K – $290.6K")[:2], (211400, 290600))
        self.assertEqual(fa.parse_pay_text("between $150,000 and $180,000")[:2], (150000, 180000))
        self.assertEqual(fa.parse_pay_text("$150,000 to $180,000 per year")[:2], (150000, 180000))
        self.assertEqual(fa.parse_pay_text("$160k-$200k")[:2], (160000, 200000))

    def test_zones_merge(self):
        text = "Zone 1: $180,000 - $220,000\nZone 2: $160,000 - $200,000"
        self.assertEqual(fa.parse_pay_text(text)[:2], (160000, 220000))

    def test_rejects(self):
        for text in ("$275B in spend", "$45 - $60 per hour", "$150,000 - $180,000 CAD",
                     "C$150,000 - C$180,000", "$5,000 - $10,000 signing bonus", "Competitive"):
            self.assertIsNone(fa.parse_pay_text(text), text)


class Titles(unittest.TestCase):
    f = fa.Filters.from_criteria(CRITERIA, TODAY)

    def test_keep(self):
        for t in ("Senior Product Marketing Manager", "Sr. PMM - Payments", "Go-To-Market Lead",
                  "Director, Product-Marketing", "Senior Fullstack Marketer", "Senior Full-Stack Marketer",
                  "PR Manager (Corporate Communications)", "Lead PMM, Platform"):
            self.assertTrue(fa.title_ok(t, self.f), t)

    def test_drop(self):
        for t in ("Account Executive", "Product Designer", "Procurement Manager", "Product Marketing Intern",
                  "Go-To-Market Internship", "Junior Product Marketing Manager", "New Grad PMM",
                  "Part-Time PR Manager", "Senior Brand Designer"):
            self.assertFalse(fa.title_ok(t, self.f), t)

    def test_internal_is_not_intern(self):
        self.assertTrue(fa.title_ok("Senior Product Marketing Manager, Internal Tools", self.f))

    def test_keywords_required(self):
        with self.assertRaises(ValueError):
            fa.Filters.from_criteria({"search": {}})


class ExampleCriteriaTitles(unittest.TestCase):
    """templates/criteria.example.yaml: its keywords keep the persona's titles and drop the noise around them."""

    @classmethod
    def setUpClass(cls):
        cls.f = fa.Filters.from_criteria(fa.load_criteria(EXAMPLE_CRITERIA), TODAY)

    def test_target_titles_kept(self):
        for t in ("Senior Product Marketing Manager", "Sr. Product Marketing Manager, Payments",
                  "Product Marketer, Growth", "Lead PMM", "Go-To-Market Lead", "Launch Marketing Manager",
                  "Competitive Intelligence Manager", "Senior Manager, Partner Marketing"):
            self.assertTrue(fa.title_ok(t, self.f), t)

    def test_noise_dropped(self):
        for t in ("Account Executive", "Product Manager", "Senior Software Engineer", "Product Marketing Intern",
                  "Junior Product Marketing Manager", "Marketing Coordinator", "Demand Generation Manager"):
            self.assertFalse(fa.title_ok(t, self.f), t)


class Locations(unittest.TestCase):
    def ok(self, locs, workplace=None):
        return fa.location_ok(locs, workplace, HOME)

    def test_home_area_any_mode(self):
        self.assertTrue(self.ok(["Austin, TX"], "hybrid"))
        self.assertTrue(self.ok(["Round Rock, Texas, United States"], "onsite"))
        self.assertTrue(self.ok(["San Francisco, CA", "Cedar Park, TX"], "hybrid"))
        self.assertTrue(self.ok(["Greater Austin Area"], "hybrid"))

    def test_same_town_name_elsewhere(self):
        for loc in ("Austin, MN", "Georgetown, KY", "San Marcos, CA", "Round Rock, AZ", "Georgetown, Ontario"):
            self.assertFalse(self.ok([loc], "hybrid"), loc)

    def test_onsite_hybrid_elsewhere_dropped(self):
        self.assertFalse(self.ok(["New York, NY"], "hybrid"))
        self.assertFalse(self.ok(["Singapore"], "onsite"))

    def test_remote_us_vs_foreign(self):
        self.assertTrue(self.ok(["Remote - US"], "remote"))
        self.assertTrue(self.ok(["Remote"], None))
        self.assertTrue(self.ok(["New York, NY (HQ)", "Remote (Canada)", "Remote (US)"], "remote"))
        self.assertTrue(self.ok(["New York, NY"], "remote"))
        self.assertTrue(self.ok(["Remote - US & Canada"], "remote"))
        self.assertFalse(self.ok(["Remote (Canada)"], "remote"))
        self.assertFalse(self.ok(["Remote - UK"], None))
        self.assertFalse(self.ok(["London, UK", "Remote, EMEA"], "remote"))
        self.assertFalse(self.ok(["Remote - Latin America"], "remote"))

    def test_unknown_mode(self):
        self.assertTrue(self.ok([], None))
        self.assertTrue(self.ok(["United States"], None))
        self.assertFalse(self.ok(["San Francisco, CA"], None))


class OtherMetro(unittest.TestCase):
    """The same rules for a second home area (Columbus, OH)."""

    def ok(self, locs, workplace=None, exclude_elsewhere=True):
        return fa.location_ok(locs, workplace, COLUMBUS, exclude_elsewhere)

    def test_home_towns_and_metro_alias(self):
        self.assertTrue(self.ok(["Dublin, OH"], "hybrid"))
        self.assertTrue(self.ok(["Columbus, Ohio, United States"], "onsite"))
        self.assertTrue(self.ok(["Greater Columbus Area"], "hybrid"))

    def test_same_name_in_another_state_or_country(self):
        self.assertFalse(self.ok(["Columbus, GA"], "hybrid"))
        self.assertFalse(self.ok(["Dublin, CA"], "onsite"))
        self.assertFalse(self.ok(["Dublin, Ireland"], "hybrid"))

    def test_the_first_home_area_is_not_home_here(self):
        self.assertFalse(self.ok(["Austin, TX"], "hybrid"))
        self.assertFalse(self.ok(["Greater Austin"], "hybrid"))
        self.assertTrue(self.ok(["Remote - US"], "remote"))

    def test_keep_onsite_elsewhere_when_not_excluded(self):
        self.assertTrue(self.ok(["Austin, TX"], "hybrid", exclude_elsewhere=False))
        self.assertTrue(self.ok(["Denver, CO"], None, exclude_elsewhere=False))
        self.assertFalse(self.ok(["London, UK"], "onsite", exclude_elsewhere=False))   # still US only


class HomeAreaConfig(unittest.TestCase):
    def crit(self, **search):
        return {"search": {"ats_title_keywords": ["engineer"], **search}}

    def test_reads_state_code_or_name(self):
        h = fa.HomeArea.from_criteria(self.crit(home_area={"state": "Texas", "towns": ["Austin", " "]}))
        self.assertEqual((h.state, h.towns, h.metro_aliases), ("TX", ("Austin",), ()))
        self.assertEqual(fa.HomeArea.from_criteria(self.crit(home_area={"state": "oh", "towns": ["Columbus"]})).state, "OH")

    def test_missing_or_invalid_is_a_config_error(self):
        for search in ({}, {"home_area": {"towns": ["Austin"]}}, {"home_area": {"state": "TX"}},
                       {"home_area": {"state": "XX", "towns": ["Austin"]}}):
            with self.subTest(search=search), self.assertRaises(fa.ConfigError):
                fa.Filters.from_criteria(self.crit(**search))

    def test_old_key_gets_a_hint_not_a_default_area(self):
        with self.assertRaises(fa.ConfigError) as cm:
            fa.Filters.from_criteria(self.crit(commutable_towns=["Austin"]))
        self.assertIn("commutable_towns was replaced by home_area", str(cm.exception))

    def test_exclude_setting(self):
        crit = self.crit(home_area={"state": "TX", "towns": ["Austin"]})
        self.assertTrue(fa.Filters.from_criteria(crit).exclude_elsewhere)
        crit["search"]["exclude_onsite_outside_home_area"] = False
        self.assertFalse(fa.Filters.from_criteria(crit).exclude_elsewhere)


class AgeAndEmployment(unittest.TestCase):
    f = fa.Filters.from_criteria(CRITERIA, TODAY)

    def test_age(self):
        old = fa.normalize_greenhouse("Acme", {**GH_POSTING, "first_published": "2026-08-01T00:00:00Z"}, "greenhouse:acme")
        new = fa.normalize_greenhouse("Acme", GH_POSTING, "greenhouse:acme")
        self.assertEqual(fa.reject_reason(old, self.f), "age")
        self.assertIsNone(fa.reject_reason(new, self.f))

    def test_intern_employment_type(self):
        j = fa.normalize_ashby("Acme", {**ASHBY_POSTING, "employmentType": "Intern"}, "ashby:acme")
        self.assertEqual(fa.reject_reason(j, self.f), "employment_type")


class Pool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.block_dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_pool(self, companies, session):
        return fa.fetch_pool(companies, CRITERIA, session=session, today=TODAY,
                             block_dir=self.block_dir, sleep=lambda s: None)

    def test_filters_and_reports(self):
        gh = {"jobs": [GH_POSTING, {**GH_POSTING, "id": 2, "title": "Account Executive"}]}
        s = FakeSession({"boards/acme/": FakeResponse(200, gh), "job-board/beta": FakeResponse(200, {"jobs": [ASHBY_POSTING]})})
        jobs, report = self.run_pool([{"company": "Acme", "ats": "greenhouse:acme"},
                                      {"company": "Beta", "ats": "ashby:beta"},
                                      {"company": "Gone", "ats": "lever:gone"}], s)
        self.assertEqual([j.company for j in jobs], ["Acme", "Beta"])
        self.assertEqual([(r["status"], r["total"], r["kept"]) for r in report],
                         [("ok", 2, 1), ("ok", 1, 1), ("error", 0, 0)])

    def test_429_blocks_provider_for_the_day(self):
        s = FakeSession({"boards/a/": FakeResponse(429), "boards/b/": FakeResponse(200, {"jobs": []}),
                         "job-board/c": FakeResponse(200, {"jobs": [ASHBY_POSTING]})})
        pool = [{"company": "A", "ats": "greenhouse:a"}, {"company": "B", "ats": "greenhouse:b"},
                {"company": "C", "ats": "ashby:c"}]
        jobs, report = self.run_pool(pool, s)
        self.assertEqual([r["status"] for r in report], ["blocked", "blocked", "ok"])
        self.assertFalse(any("boards/b/" in u for u in s.calls))   # never requested
        self.assertEqual(len(jobs), 1)
        self.assertTrue(blocklist.is_blocked("ats:greenhouse", TODAY, self.block_dir))
        # A second run the same day doesn't touch Greenhouse at all.
        s2 = FakeSession({})
        self.run_pool(pool[:2], s2)
        self.assertEqual(s2.calls, [])
        # Tomorrow it's allowed again.
        self.assertFalse(blocklist.is_blocked("ats:greenhouse", TODAY + dt.timedelta(days=1), self.block_dir))



class CheckTitle(unittest.TestCase):
    def test_check_title_false_still_applies_excluded_terms(self):
        f = fa.Filters.from_criteria(CRITERIA, TODAY)
        generic = fa.Job("Acme", "Senior Manager, Launches", "Austin, TX", "u", "jobspy:indeed",
                         extra={"workplace": "hybrid"})
        junior = fa.Job("Acme", "Junior Manager, Launches", "Austin, TX", "u", "jobspy:indeed",
                        extra={"workplace": "hybrid"})
        self.assertEqual(fa.reject_reason(generic, f), "title")
        self.assertIsNone(fa.reject_reason(generic, f, check_title=False))
        self.assertEqual(fa.reject_reason(junior, f, check_title=False), "title")

if __name__ == "__main__":
    unittest.main()
