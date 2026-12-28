"""Large employers' own job portals, shared by everyone who uses the app.

jobfilter/data/employers.csv lists about 200 employers with their portal. Those whose portal the app can read
itself (status "searched") are searched near the person's places when the profile says employer_portals: true.
Workday and SuccessFactors portals are asked for each of the person's towns by name, and for the employer's head
office when that lies within the radius; every job outside the radius is left out before its page is read.
The other employers' list pages can be added to the person's own career pages.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Iterable

from .adapters.company_ats import SEARCHED_BY_TOWN, CompanySpec, company_source_url
from .adapters.nearby import Near, distance_km

SEARCHED = "searched"


@dataclass(frozen=True)
class Employer:
    company: str
    group: str
    sector: str
    hq_city: str
    status: str
    reader: str
    host: str
    token: str
    portal_url: str
    note: str


@lru_cache(maxsize=1)
def employers() -> tuple[Employer, ...]:
    text = files("jobfilter").joinpath("data/employers.csv").read_text(encoding="utf-8")
    return tuple(Employer(**{key: (value or "").strip() for key, value in row.items()})
                 for row in csv.DictReader(text.splitlines()))


def searched() -> list[Employer]:
    return [employer for employer in employers() if employer.status == SEARCHED and employer.reader]


def _within(town: str, places: Near) -> bool:
    for place, radius in places:
        km = distance_km(town, place)
        if km is not None and km <= radius:
            return True
    return False


def employer_sources(places: Near, chosen: Iterable[Employer] | None = None) -> list[str]:
    """One source per searched employer, kept to the person's places. No places, no sources."""
    places = tuple((town, radius) for town, radius in places if town)
    if not places:
        return []
    sources = []
    for employer in chosen if chosen is not None else searched():
        towns: tuple[str, ...] = ()
        if employer.reader in SEARCHED_BY_TOWN:
            towns = tuple(town for town, _ in places)
            if employer.hq_city and _within(employer.hq_city, places):
                towns += (employer.hq_city,)
        spec = CompanySpec(employer.company, employer.reader, employer.token, host=employer.host)
        sources.append(company_source_url(spec, ("germany", "deutschland"), near=places, towns=towns))
    return sources
