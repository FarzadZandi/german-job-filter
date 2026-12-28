"""Large employers' own job portals, shared by everyone who uses the app.

jobfilter/data/employers.csv lists about 200 employers with their portal. Those whose portal the app can read
itself (status "searched") are searched near the person's places when the profile says employer_portals: true.
Workday and SuccessFactors portals are asked for each of the person's towns by name, and for the employer's head
office when that lies within the radius; every job outside the radius is left out before its page is read.
Employers with a plain list page (status "own career page") are read too when their head office lies within the
radius: their page is small, and most of their jobs are there.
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
OWN_PAGE = "own career page"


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


def local_pages(places: Near) -> list[Employer]:
    """Employers with a plain list page whose head office lies within the person's radius."""
    return [employer for employer in employers()
            if employer.status == OWN_PAGE and employer.portal_url and employer.hq_city
            and _within(employer.hq_city, places)]


def employer_sources(places: Near, chosen: Iterable[Employer] | None = None) -> list[str]:
    """One source per employer, kept to the person's places: every searched portal, and the plain list pages of
    employers based within the radius. No places means all of Germany."""
    from .adapters.careerpage import career_source

    places = tuple((town, radius) for town, radius in places if town)
    if not places:
        # All of Germany: every searched portal, its whole German list (Workday and SuccessFactors up to their page
        # limit). Local career pages need a town, so none are added.
        return [company_source_url(CompanySpec(employer.company, employer.reader, employer.token, host=employer.host),
                                   ("germany", "deutschland"))
                for employer in (chosen if chosen is not None else searched())]
    sources = []
    if chosen is None:
        towns = tuple(town for town, _ in places)
        sources += [career_source(employer.portal_url, towns) for employer in local_pages(places)]
    for employer in chosen if chosen is not None else searched():
        towns: tuple[str, ...] = ()
        if employer.reader in SEARCHED_BY_TOWN:
            towns = tuple(town for town, _ in places)
            if employer.hq_city and _within(employer.hq_city, places):
                towns += (employer.hq_city,)
        spec = CompanySpec(employer.company, employer.reader, employer.token, host=employer.host)
        sources.append(company_source_url(spec, ("germany", "deutschland"), near=places, towns=towns))
    return sources
