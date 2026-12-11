"""Shared job schema. Every fetcher returns list[Job]."""
from __future__ import annotations
from dataclasses import dataclass, asdict, field


@dataclass
class Job:
    company: str
    title: str
    location: str
    url: str
    source: str                      # jobspy:<site> | ats:<provider> (indeed_connector: old rows only)
    posted: str | None = None        # ISO date
    remote: bool | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    description: str | None = None   # fetched only after dedupe
    extra: dict = field(default_factory=dict)

    def key(self) -> str:
        """Dedupe key: company|title|location, lowercased and trimmed."""
        return "|".join(s.strip().lower() for s in (self.company, self.title, self.location))

    def to_dict(self) -> dict:
        return asdict(self)
