"""L2: public company job-board feeds (Greenhouse, Lever, Ashby).

Endpoints (public, no auth):
  greenhouse: https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
  lever:      https://api.lever.co/v0/postings/{slug}?mode=json
  ashby:      https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true

Pipeline: get_postings (network) -> normalize_* (raw posting -> Job) -> filter_jobs
(title / location / age rules from user/criteria.yaml). A board answers with
every opening the company has, so filtering here is what keeps L2 on-target.

Filtering is conservative: a job is dropped only when it clearly fails a rule.
Unknown location, unknown work mode, or missing pay never drops a job. Pay is read
from structured ATS fields first, otherwise only from an explicit "$X - $Y"
range in the posting text (extra["pay_source"] records which). Pay is never
guessed, and pay never drops a job here; scoring handles the salary floor.

CLI:
  python src/fetch_ats.py verify greenhouse:airbnb lever:spotify --name Spotify
  python src/fetch_ats.py fetch ashby:ramp            # filtered jobs as JSON
  python src/fetch_ats.py fetch --pool                # every board in companies.yaml
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import pathlib
import re
import sys
import time
from dataclasses import dataclass, asdict
from html.parser import HTMLParser
from typing import Any, Callable

import requests
import yaml

import blocklist
import paths
from schema import Job

PROVIDERS = ("greenhouse", "lever", "ashby")
ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
    "lever": "https://api.lever.co/v0/postings/{slug}",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
}
PARAMS = {
    "greenhouse": {"content": "true"},
    "lever": {"mode": "json"},
    "ashby": {"includeCompensation": "true"},
}
TIMEOUT_SECONDS = 20
DEFAULT_PAUSE_SECONDS = 1.0
USER_AGENT = "job-pipeline/0.1 (personal job search; python-requests)"
BLOCK_STATUSES = {403, 429}
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class BoardError(Exception):
    """Board missing, malformed, or unreachable. Affects only this board."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class BoardBlocked(BoardError):
    """Provider answered 429/403: stop calling this provider for the day."""


# --------------------------------------------------------------------------- network

def parse_ats(ats: str) -> tuple[str, str]:
    """'greenhouse:airbnb' -> ('greenhouse', 'airbnb'). Raises ValueError if malformed."""
    provider, sep, slug = ats.strip().partition(":")
    provider = provider.lower()
    if not sep or provider not in PROVIDERS:
        raise ValueError(f"bad ats {ats!r}: expected one of {PROVIDERS} as 'provider:slug'")
    if not SLUG_RE.match(slug):
        raise ValueError(f"bad ats {ats!r}: slug must match {SLUG_RE.pattern}")
    return provider, slug


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def _extract_postings(provider: str, data: Any) -> list[dict]:
    """Pull the postings list out of a provider payload; BoardError if the shape is wrong."""
    if provider == "lever":
        postings = data
    else:
        postings = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(postings, list) or not all(isinstance(p, dict) for p in postings):
        raise BoardError(f"unexpected {provider} payload shape", status=200)
    return postings


def get_postings(ats: str, session: requests.Session | None = None) -> list[dict]:
    """One GET against the board's public endpoint; returns raw postings."""
    provider, slug = parse_ats(ats)
    session = session or new_session()
    url = ENDPOINTS[provider].format(slug=slug)
    try:
        resp = session.get(url, params=PARAMS[provider], timeout=TIMEOUT_SECONDS)
    except requests.RequestException as e:
        raise BoardError(f"network error: {type(e).__name__}: {e}") from e
    if resp.status_code in BLOCK_STATUSES:
        raise BoardBlocked(f"HTTP {resp.status_code} from {provider}", status=resp.status_code)
    if resp.status_code != 200:
        raise BoardError(f"HTTP {resp.status_code}", status=resp.status_code)
    try:
        data = resp.json()
    except ValueError as e:
        raise BoardError("response is not JSON", status=200) from e
    return _extract_postings(provider, data)


@dataclass
class BoardCheck:
    ats: str
    ok: bool
    status: int | None = None
    job_count: int = 0
    company_name: str | None = None   # Greenhouse reports it; Lever/Ashby do not
    blocked: bool = False
    error: str | None = None


def check_board(ats: str, session: requests.Session | None = None) -> tuple[BoardCheck, list[dict]]:
    """Hit the live endpoint and report on it. Also returns the raw postings (empty on failure)."""
    try:
        postings = get_postings(ats, session)
    except ValueError as e:
        return BoardCheck(ats, ok=False, error=str(e)), []
    except BoardBlocked as e:
        return BoardCheck(ats, ok=False, status=e.status, blocked=True, error=str(e)), []
    except BoardError as e:
        return BoardCheck(ats, ok=False, status=e.status, error=str(e)), []
    name = next((p.get("company_name") for p in postings if p.get("company_name")), None)
    return BoardCheck(ats, ok=True, status=200, job_count=len(postings), company_name=name), postings


def verify_slug(ats: str, session: requests.Session | None = None) -> bool:
    """True if the board endpoint returns HTTP 200 with a valid jobs payload.

    A valid board with zero open jobs still verifies. Proving the slug belongs to
    the intended company is a separate check (see name_hits / the verify CLI).
    """
    return check_board(ats, session)[0].ok


# --------------------------------------------------------------------------- text helpers

class _TextExtractor(HTMLParser):
    BLOCK_TAGS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in {"span", "td", "strong", "b", "em", "a"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(markup: str | None) -> str:
    """HTML (possibly entity-escaped, as Greenhouse sends it) -> plain text."""
    if not markup:
        return ""
    parser = _TextExtractor()
    parser.feed(html.unescape(markup))
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = (re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _iso_date(value: Any) -> str | None:
    """ISO datetime string or epoch-milliseconds -> 'YYYY-MM-DD'."""
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        ts = int(value) / 1000
        return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date().isoformat()
    if isinstance(value, str):
        m = re.match(r"\d{4}-\d{2}-\d{2}", value)
        return m.group(0) if m else None
    return None


# --------------------------------------------------------------------------- pay

_AMOUNT = r"(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d{2,3}(?:\.\d+)?\s?[kK])"
_PAY_RANGE_RE = re.compile(
    r"\$\s?" + _AMOUNT + r"\s*(?:USD)?\s*(?:-|–|—|to|and)\s*\$?\s?" + _AMOUNT + r"(?P<tail>[^\n]{0,12})",
    re.IGNORECASE,
)
_NON_USD_RE = re.compile(r"\b(CAD|AUD|NZD|SGD|MXN|HKD)\b|C\$|A\$", re.IGNORECASE)
PAY_MIN_PLAUSIBLE, PAY_MAX_PLAUSIBLE = 30_000, 2_000_000


def _amount(s: str) -> int:
    s = s.replace(",", "").replace(" ", "")
    if s[-1] in "kK":
        return round(float(s[:-1]) * 1000)
    return round(float(s))


def parse_pay_text(text: str) -> tuple[int, int, list[str]] | None:
    """Find explicit annual USD ranges like '$180,000 - $220,000' or '$211.4K – $290.6K'.

    Multiple ranges (pay zones) are merged into the overall min/max. Amounts
    without thousands separators or a K suffix (hourly rates, '$275B') are ignored.
    Returns (min, max, matched snippets) or None.
    """
    lows: list[int] = []
    highs: list[int] = []
    snippets: list[str] = []
    for m in _PAY_RANGE_RE.finditer(text or ""):
        context = text[max(0, m.start() - 4): m.end()]
        if _NON_USD_RE.search(context):
            continue
        lo, hi = _amount(m.group(1)), _amount(m.group(2))
        if PAY_MIN_PLAUSIBLE <= lo <= hi <= PAY_MAX_PLAUSIBLE:
            lows.append(lo)
            highs.append(hi)
            snippets.append(m.group(0)[: m.start("tail") - m.start()].strip())
    if not lows:
        return None
    return min(lows), max(highs), snippets[:3]


def apply_pay(job: Job, structured: tuple[int, int] | None, text: str) -> None:
    if structured:
        job.salary_min, job.salary_max = structured
        job.extra["pay_source"] = "ats"
        return
    parsed = parse_pay_text(text)
    if parsed:
        job.salary_min, job.salary_max, job.extra["pay_text"] = parsed
        job.extra["pay_source"] = "description"
    else:
        job.extra["pay_source"] = "unknown"   # AGENTS.md: flag "pay unknown", do not drop


# --------------------------------------------------------------------------- normalize

def normalize_workplace(value: Any) -> str | None:
    """Map provider workplace strings to 'remote' | 'hybrid' | 'onsite' | None."""
    if not isinstance(value, str):
        return None
    v = value.lower().replace("-", " ").replace("_", " ")
    if "remote" in v:
        return "remote"
    if "hybrid" in v:
        return "hybrid"
    if any(t in v for t in ("onsite", "on site", "in office", "office", "in person")):
        return "onsite"
    return None


def _remote_flag(workplace: str | None) -> bool | None:
    return None if workplace is None else workplace == "remote"


_GH_WORKPLACE_FIELDS = ("workplace", "remote", "location type", "work type", "work model",
                        "work arrangement", "work location")


def _greenhouse_workplace(metadata: list | None) -> str | None:
    for item in metadata or []:
        name = str(item.get("name") or "").lower()
        if not any(f in name for f in _GH_WORKPLACE_FIELDS):
            continue
        value = item.get("value")
        if isinstance(value, list):
            value = " ".join(str(v) for v in value)
        if value is True and "remote" in name:
            return "remote"
        found = normalize_workplace(value)
        if found:
            return found
    return None


def normalize_greenhouse(company: str, p: dict, ats: str) -> Job:
    location = ((p.get("location") or {}).get("name") or "").strip()
    offices = [o.get("name") for o in p.get("offices") or [] if o.get("name")]
    # location.name is this posting's own location. Offices are broader org metadata
    # (Affirm's "Remote Canada" twin of a US req also lists the "Remote US" office),
    # so they only fill in when the location name is vague.
    vague = not location or _norm(location) in _PLACELESS | {"remote"}
    locations = [x for x in (location, *offices) if x] if vague else [location]
    workplace = _greenhouse_workplace(p.get("metadata")) or normalize_workplace(location)
    text = html_to_text(p.get("content"))
    job = Job(
        company=company,
        title=(p.get("title") or "").strip(),
        location=location,
        url=p.get("absolute_url") or "",
        source="ats:greenhouse",
        posted=_iso_date(p.get("first_published") or p.get("updated_at")),
        remote=_remote_flag(workplace),
        description=text or None,
        extra={
            "ats": ats,
            "job_id": p.get("id"),
            "workplace": workplace,
            "locations": locations,
            "offices": offices,
            "departments": [d.get("name") for d in p.get("departments") or [] if d.get("name")],
        },
    )
    apply_pay(job, None, text)
    return job


def _lever_salary(p: dict) -> tuple[int, int] | None:
    sr = p.get("salaryRange") or {}
    lo, hi = sr.get("min"), sr.get("max")
    if not (isinstance(lo, (int, float)) and isinstance(hi, (int, float))):
        return None
    if (sr.get("currency") or "USD").upper() != "USD" or "year" not in str(sr.get("interval") or "year"):
        return None
    return int(lo), int(hi)


def normalize_lever(company: str, p: dict, ats: str) -> Job:
    cats = p.get("categories") or {}
    location = cats.get("location") or ""
    all_locations = [loc for loc in cats.get("allLocations") or [] if loc] or ([location] if location else [])
    workplace = normalize_workplace(p.get("workplaceType")) or normalize_workplace(location)
    sections = [html_to_text(s.get("text")) + "\n" + html_to_text(s.get("content")) for s in p.get("lists") or []]
    text = "\n\n".join(t for t in (p.get("descriptionPlain"), *sections, p.get("additionalPlain")) if t and t.strip())
    job = Job(
        company=company,
        title=(p.get("text") or "").strip(),
        location=location.strip(),
        url=p.get("hostedUrl") or "",
        source="ats:lever",
        posted=_iso_date(p.get("createdAt")),
        remote=_remote_flag(workplace),
        description=text.strip() or None,
        extra={
            "ats": ats,
            "job_id": p.get("id"),
            "workplace": workplace,
            "locations": all_locations,
            "employment_type": cats.get("commitment"),
            "departments": [d for d in (cats.get("department"), cats.get("team")) if d],
        },
    )
    apply_pay(job, _lever_salary(p), text)
    return job


def _ashby_salary(p: dict) -> tuple[int, int] | None:
    for c in (p.get("compensation") or {}).get("summaryComponents") or []:
        if (c.get("compensationType") == "Salary" and c.get("interval") == "1 YEAR"
                and (c.get("currencyCode") or "USD") == "USD"
                and isinstance(c.get("minValue"), (int, float)) and isinstance(c.get("maxValue"), (int, float))):
            return int(c["minValue"]), int(c["maxValue"])
    return None


def _ashby_place(label: str, address: dict | None) -> str:
    """Ashby labels are often office names ('Kaunas Office', 'Acme SF'); append the
    structured address so location rules can see the real city/state/country."""
    pa = (address or {}).get("postalAddress") or {}
    parts = [pa.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
    extra = ", ".join(x for x in parts if isinstance(x, str) and x and x.lower() not in label.lower())
    return f"{label} ({extra})" if extra else label


def normalize_ashby(company: str, p: dict, ats: str) -> Job:
    location = p.get("location") or ""
    places = [_ashby_place(location, p.get("address"))] if location else []
    places += [_ashby_place(s["location"], s.get("address"))
               for s in p.get("secondaryLocations") or [] if s.get("location")]
    # workplaceType is authoritative; isRemote is a legacy flag that boards set
    # true on hybrid jobs too, so it's only a fallback.
    workplace = normalize_workplace(p.get("workplaceType")) or ("remote" if p.get("isRemote") else None)
    text = p.get("descriptionPlain") or html_to_text(p.get("descriptionHtml"))
    job = Job(
        company=company,
        title=(p.get("title") or "").strip(),
        location=location.strip(),
        url=p.get("jobUrl") or "",
        source="ats:ashby",
        posted=_iso_date(p.get("publishedAt")),
        remote=_remote_flag(workplace),
        description=(text or "").strip() or None,
        extra={
            "ats": ats,
            "job_id": p.get("id"),
            "workplace": workplace,
            "locations": places,
            "is_remote_flag": p.get("isRemote"),
            "employment_type": p.get("employmentType"),
            "departments": [d for d in (p.get("department"), p.get("team")) if d],
        },
    )
    summary = (p.get("compensation") or {}).get("compensationTierSummary") or ""
    apply_pay(job, _ashby_salary(p), summary + "\n" + (text or ""))
    return job


NORMALIZERS: dict[str, Callable[[str, dict, str], Job]] = {
    "greenhouse": normalize_greenhouse,
    "lever": normalize_lever,
    "ashby": normalize_ashby,
}


def fetch_board(ats: str, company: str | None = None, session: requests.Session | None = None) -> list[Job]:
    """ats is 'provider:slug'. Returns every listed job on the board, normalized, unfiltered."""
    provider, slug = parse_ats(ats)
    postings = get_postings(ats, session)
    if provider == "ashby":
        postings = [p for p in postings if p.get("isListed", True)]
    return [NORMALIZERS[provider](company or slug, p, ats) for p in postings]


# --------------------------------------------------------------------------- filters

def _norm(s: str) -> str:
    """Lowercase; unify 'full-stack'/'fullstack', 'react-native', 'sr.' etc. for matching."""
    s = s.lower()
    s = re.sub(r"\bsr\b\.?", "senior", s)
    s = s.replace("fullstack", "full stack")
    s = re.sub(r"[-_/|,()\[\]:]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _word_patterns(terms: list[str]) -> tuple[re.Pattern, ...]:
    return tuple(re.compile(r"\b" + re.escape(_norm(t)) + r"\b") for t in terms if t.strip())


_US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA",
    "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
    "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}
_STATE_CODES = set(_US_STATES.values())
_STATE_CODE_RE = re.compile(r"(?:,|\s-)\s*([A-Z]{2})\b")
_US_RE = re.compile(r"\b(us|usa|u\.s\.?|u\.s\.a\.?|united states|americas|north america)\b", re.I)
_FOREIGN = (
    "canada", "toronto", "vancouver", "montreal", "ontario", "quebec", "uk", "united kingdom", "england",
    "scotland", "london", "ireland", "dublin", "europe", "emea", "eu", "germany", "berlin", "munich",
    "france", "paris", "spain", "madrid", "barcelona", "portugal", "lisbon", "netherlands", "amsterdam",
    "poland", "warsaw", "krakow", "india", "bangalore", "bengaluru", "hyderabad", "pune", "apac", "asia",
    "singapore", "japan", "tokyo", "australia", "sydney", "melbourne", "new zealand", "brazil",
    "sao paulo", "mexico", "latam", "latin america", "argentina", "colombia", "chile", "israel",
    "tel aviv", "philippines", "china", "hong kong", "korea", "seoul", "sweden", "stockholm",
    "denmark", "copenhagen", "norway", "finland", "switzerland", "zurich", "italy", "milan", "czech",
    "prague", "romania", "ukraine", "estonia", "greece", "turkey", "south africa", "nigeria", "kenya",
    "egypt", "uae", "dubai", "saudi", "serbia", "belgium", "austria", "vienna", "taiwan", "vietnam",
    "indonesia", "malaysia", "thailand", "pakistan", "costa rica", "uruguay", "peru",
    "lithuania", "kaunas", "vilnius", "latvia", "riga", "tallinn", "hungary", "budapest", "bulgaria",
    "sofia", "croatia", "zagreb", "slovakia", "slovenia", "luxembourg", "iceland", "cyprus", "malta",
    "armenia", "russia", "kazakhstan", "morocco", "ghana", "rwanda", "bangladesh", "sri lanka",
    "ecuador", "guatemala", "panama", "qatar", "jordan", "belgrade", "bucharest", "athens", "istanbul",
    "cairo", "lagos", "nairobi", "cape town", "johannesburg", "manila", "jakarta", "kuala lumpur",
    "bangkok", "shanghai", "beijing", "shenzhen", "taipei", "osaka", "auckland", "brisbane",
    "buenos aires", "bogota", "medellin", "santiago", "montevideo", "guadalajara", "edinburgh",
    "manchester", "cork", "belfast", "lyon", "hamburg", "frankfurt", "cologne", "rotterdam", "brussels",
    "oslo", "helsinki", "gothenburg", "geneva", "porto", "valencia", "rome", "gdansk", "wroclaw",
    "brno", "kyiv", "lviv", "chennai", "mumbai", "delhi", "noida", "gurgaon", "gurugram", "calgary",
    "ottawa", "edmonton", "winnipeg", "mississauga", "british columbia", "alberta", "nova scotia",
)
_FOREIGN_RE = re.compile(r"\b(" + "|".join(re.escape(t) for t in _FOREIGN) + r")\b")
# Location strings that name no specific place: keep the job when work mode is unknown.
_PLACELESS = {"", "united states", "usa", "us", "u s", "north america", "americas", "anywhere",
              "multiple locations", "various", "various locations", "flexible", "distributed"}


def _states_in(raw: str) -> set[str]:
    codes = {c for c in _STATE_CODE_RE.findall(raw) if c in _STATE_CODES}
    low = raw.lower()
    codes |= {code for name, code in _US_STATES.items() if re.search(r"\b" + name + r"\b", low)}
    if re.search(r"\bwashington,? d\.?c\b", low):
        codes = (codes - {"WA"}) | {"DC"}
    return codes


def is_foreign(raw: str) -> bool:
    """Names a non-US place and no US place."""
    n = _norm(raw)
    return bool(_FOREIGN_RE.search(n)) and not _US_RE.search(raw) and not _states_in(raw)


class ConfigError(ValueError):
    """A required criteria.yaml setting is missing or invalid."""


@dataclass(frozen=True)
class HomeArea:
    """Where the user can commute: `search.home_area` in criteria.yaml (US only for now)."""
    state: str                          # two-letter code, e.g. "TX"
    towns: tuple[str, ...]              # places to commute to, e.g. Austin, Round Rock
    metro_aliases: tuple[str, ...] = ()  # names postings use for the whole area, e.g. "Greater Austin"

    @classmethod
    def from_criteria(cls, criteria: dict) -> HomeArea:
        search = criteria.get("search") or {}
        cfg = search.get("home_area")
        if not isinstance(cfg, dict) or not cfg.get("state") or not cfg.get("towns"):
            hint = " (search.commutable_towns was replaced by home_area)" if search.get("commutable_towns") else ""
            raise ConfigError("criteria.yaml: search.home_area needs `state` (e.g. MA) and `towns` "
                              f"(the places you'd commute to){hint}")
        raw = str(cfg["state"]).strip()
        state = raw.upper() if raw.upper() in _STATE_CODES else _US_STATES.get(raw.lower())
        if not state:
            raise ConfigError(f"criteria.yaml: search.home_area.state {raw!r} is not a US state")
        clean = lambda xs: tuple(s for s in (str(x).strip() for x in xs or []) if s)  # noqa: E731
        return cls(state, clean(cfg["towns"]), clean(cfg.get("metro_aliases")))


def is_home_area(raw: str, home: HomeArea) -> bool:
    """A home-area town or metro name, and not the same name in another state or country."""
    if is_foreign(raw):
        return False
    states = _states_in(raw)
    if states and home.state not in states:
        return False           # Austin MN, Georgetown KY, San Marcos CA, Dublin Ireland...
    n = _norm(raw)
    return any(re.search(r"\b" + re.escape(_norm(t)) + r"\b", n) for t in (*home.metro_aliases, *home.towns))


def location_ok(locations: list[str], workplace: str | None, home: HomeArea, exclude_elsewhere: bool = True) -> bool:
    """criteria: home area (any mode) or remote in the US. Onsite/hybrid elsewhere in the US is dropped
    unless `exclude_elsewhere` is False (search.exclude_onsite_outside_home_area). Outside the US: dropped.

    Keeps the job whenever the data is too thin to be sure.
    """
    locs = [loc for loc in locations if loc and loc.strip()]
    if any(is_home_area(loc, home) for loc in locs):
        return True
    remote_locs = [loc for loc in locs if re.search(r"\b(remote|anywhere|distributed)\b", loc, re.I)]
    if workplace == "remote" or remote_locs:
        candidates = remote_locs or locs
        return not candidates or any(not is_foreign(loc) for loc in candidates)
    if not exclude_elsewhere:
        return not locs or any(not is_foreign(loc) for loc in locs)
    if workplace in ("onsite", "hybrid"):
        return False
    # Work mode unknown: keep only if no location names a specific place outside the home area.
    return not locs or any(_norm(loc) in _PLACELESS for loc in locs)


@dataclass(frozen=True)
class Filters:
    include: tuple[re.Pattern, ...]
    exclude: tuple[re.Pattern, ...]
    home: HomeArea
    max_age_days: int | None
    today: dt.date
    exclude_elsewhere: bool = True

    @classmethod
    def from_criteria(cls, criteria: dict, today: dt.date | None = None) -> Filters:
        search = criteria.get("search") or {}
        keywords = search.get("ats_title_keywords")
        if not keywords:
            raise ConfigError("criteria.yaml: search.ats_title_keywords is required for ATS filtering")
        return cls(
            include=_word_patterns(keywords),
            exclude=_word_patterns(search.get("exclude_title_terms") or []),
            home=HomeArea.from_criteria(criteria),
            max_age_days=search.get("max_posting_age_days"),
            today=today or dt.date.today(),
            exclude_elsewhere=bool(search.get("exclude_onsite_outside_home_area", True)),
        )


def title_ok(title: str, f: Filters) -> bool:
    n = _norm(title)
    return any(p.search(n) for p in f.include) and not title_excluded(title, f)


def title_excluded(title: str, f: Filters) -> bool:
    """An exclude_title_terms hit (intern, junior, ...): always drops the job."""
    n = _norm(title)
    return any(p.search(n) for p in f.exclude)


_EXCLUDED_EMPLOYMENT = ("intern", "part time", "parttime", "temporary")


def reject_reason(job: Job, f: Filters, check_title: bool = True) -> str | None:
    """Why this job is filtered out, or None if it passes.

    check_title=False skips the title-keyword test (the broad sweep's description rescue) but
    still applies exclude_title_terms.
    """
    if not title_ok(job.title, f) if check_title else title_excluded(job.title, f):
        return "title"
    emp = _norm(str(job.extra.get("employment_type") or ""))
    if any(t in emp for t in _EXCLUDED_EMPLOYMENT):
        return "employment_type"
    if not location_ok(job.extra.get("locations") or [job.location], job.extra.get("workplace"), f.home,
                       f.exclude_elsewhere):
        return "location"
    if f.max_age_days and job.posted:
        try:
            age = (f.today - dt.date.fromisoformat(job.posted)).days
        except ValueError:
            age = 0
        if age > f.max_age_days:
            return "age"
    return None


def filter_jobs(jobs: list[Job], f: Filters) -> list[Job]:
    return [j for j in jobs if reject_reason(j, f) is None]


# --------------------------------------------------------------------------- pool

def load_pool(path: pathlib.Path | None = None) -> list[dict]:
    """The company pool (default user/companies.yaml); exits with a clear message if it's missing."""
    data = yaml.safe_load(paths.require(path or paths.companies()).read_text()) or {}
    return list(data.get("companies") or [])


def update_last_match(ats_ids: set[str], day: dt.date, path: pathlib.Path | None = None) -> int:
    """Set `last_match: day` on the single-line pool entries for `ats_ids`.

    Edits lines in place (no yaml.dump) so comments and grouping survive.
    Returns the number of entries changed.
    """
    path = paths.require(path or paths.companies())
    lines = path.read_text().splitlines(keepends=True)
    changed = 0
    for i, line in enumerate(lines):
        m = re.search(r'\bats:\s*"?([^",}\s]+)"?', line)
        if not m or m.group(1) not in ats_ids:
            continue
        new = re.sub(r"\blast_match:\s*[^,}]+", f"last_match: {day.isoformat()}", line)
        if new != line:
            lines[i] = new
            changed += 1
    if changed:
        path.write_text("".join(lines))
    return changed


def load_criteria(path: pathlib.Path | None = None) -> dict:
    """Search criteria (default user/criteria.yaml); exits with a clear message if it's missing."""
    return yaml.safe_load(paths.require(path or paths.criteria()).read_text()) or {}


def fetch_pool(
    companies: list[dict],
    criteria: dict,
    *,
    session: requests.Session | None = None,
    today: dt.date | None = None,
    block_dir: pathlib.Path | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[Job], list[dict]]:
    """Fetch + filter every board in the pool, sequentially.

    Returns (kept jobs, per-board report). On 429/403 the provider is blocked for
    the rest of the day (persisted) and its remaining boards are skipped.
    """
    today = today or dt.date.today()
    filters = Filters.from_criteria(criteria, today)
    ats_cfg = (criteria.get("sources") or {}).get("ats_feeds") or {}
    providers = set(ats_cfg.get("providers") or PROVIDERS)
    pause = float(ats_cfg.get("pause_seconds", DEFAULT_PAUSE_SECONDS))
    session = session or new_session()
    kept: list[Job] = []
    report: list[dict] = []
    first = True
    for c in companies:
        ats, name = c.get("ats", ""), c.get("company")
        entry = {"company": name, "ats": ats, "status": "ok", "total": 0, "kept": 0}
        report.append(entry)
        try:
            provider, _ = parse_ats(ats)
        except ValueError as e:
            entry.update(status="error", error=str(e))
            continue
        site = f"ats:{provider}"
        if provider not in providers:
            entry["status"] = "disabled"
            continue
        if blocklist.is_blocked(site, today, block_dir):
            entry["status"] = "blocked"
            continue
        if not first:
            sleep(pause)
        first = False
        try:
            jobs = fetch_board(ats, name, session)
        except BoardBlocked as e:
            blocklist.add(site, f"{e} on {ats}", today, block_dir)
            entry.update(status="blocked", error=str(e))
            continue
        except BoardError as e:
            entry.update(status="error", error=str(e))
            continue
        matched = filter_jobs(jobs, filters)
        entry.update(total=len(jobs), kept=len(matched))
        kept.extend(matched)
    return kept, report


def name_hits(jobs: list[Job], name: str) -> int:
    """How many postings mention `name` (identity check for Lever/Ashby slugs)."""
    pat = re.compile(r"\b" + re.escape(name.lower()) + r"\b")
    return sum(1 for j in jobs if pat.search(((j.description or "") + " " + j.title).lower()))


# --------------------------------------------------------------------------- CLI

def _cmd_verify(args: argparse.Namespace, criteria: dict) -> int:
    filters = Filters.from_criteria(criteria)
    session = new_session()
    ok_all = True
    for i, ats in enumerate(args.boards):
        if i:
            time.sleep(DEFAULT_PAUSE_SECONDS)
        check, postings = check_board(ats, session)
        out = asdict(check)
        if check.ok:
            provider, slug = parse_ats(ats)
            jobs = [NORMALIZERS[provider](args.name or slug, p, ats) for p in postings]
            matched = filter_jobs(jobs, filters)
            out["matching_jobs"] = len(matched)
            out["matching_titles"] = [f"{j.title} | {j.location}" for j in matched[:8]]
            out["sample_titles"] = [j.title for j in jobs[:5]]
            if args.name:
                out["name_hits"] = name_hits(jobs, args.name)
        ok_all &= check.ok
        print(json.dumps(out))
    return 0 if ok_all else 1


def _cmd_fetch(args: argparse.Namespace, criteria: dict) -> int:
    if args.pool:
        companies = load_pool()
    else:
        companies = [{"company": args.name or parse_ats(b)[1], "ats": b} for b in args.boards]
    jobs, report = fetch_pool(companies, criteria)
    for r in report:
        print(json.dumps(r), file=sys.stderr)
    print(json.dumps([j.to_dict() for j in jobs], indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", help="check boards against their live endpoints")
    v.add_argument("boards", nargs="+", help="provider:slug")
    v.add_argument("--name", help="company name to look for in postings (identity check)")
    f = sub.add_parser("fetch", help="fetch + filter boards, print kept jobs as JSON")
    f.add_argument("boards", nargs="*", help="provider:slug")
    f.add_argument("--pool", action="store_true", help="use every board in user/companies.yaml")
    f.add_argument("--name", help="company name for the given boards")
    args = ap.parse_args(argv)
    criteria = load_criteria()
    if args.cmd == "fetch" and not (args.pool or args.boards):
        ap.error("fetch needs boards or --pool")
    return _cmd_verify(args, criteria) if args.cmd == "verify" else _cmd_fetch(args, criteria)


if __name__ == "__main__":
    sys.exit(main())
