"""One job the person found themselves, given as a link.

A Jobsuche ad or a job page of an employer is read directly. A link to a job board that does not allow programs (XING,
LinkedIn, StepStone, Indeed, Glassdoor, kununu, Monster) is never opened: title, town and employer are taken from the
link's own words, and the same job is looked for in the Jobsuche. Not found: the person pastes the ad's text instead.
"""
from __future__ import annotations

import re
from typing import Iterator
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from .arbeitsagentur import ArbeitsagenturAdapter
from .base import Adapter, JobAd, JobStub
from .careerpage import CareerPageAdapter, is_job_board

SCHEME = "job-link:"
_MARKDOWN = re.compile(r"^\[([^]]+)]\((https?://[^)\s]+)\)$", re.I)
_TITLED = re.compile(r"^(.*?)\s*\|\s*(https?://\S+)$", re.I)
_GENDER = re.compile(r"[(\[]\s*[mwfdx](?:\s*[/|,*]\s*[mwfdx])*\s*[)\]]|(?<=\w)[*:_/]in\b", re.I)
_FILLER = frozenset("""und and the der die das fuer for im in mit of zur zum bei als an de en mwd wmd mfd gn all genders gender
vollzeit teilzeit full time part remote hybrid befristet unbefristet ab sofort job jobs stelle""".split())
_LEGAL = frozenset("gmbh ag se kg co mbh ohg ug kgaa ev gbr ltd inc llc group gruppe holding deutschland germany und".split())


def link_source(line: str) -> str:
    """A pasted line as a source: an address, "Title | address" or a Markdown link."""
    text = line.strip()
    match = _MARKDOWN.match(text) or _TITLED.match(text)
    title, url = match.groups() if match else ("", text)
    if urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).hostname:
        raise ValueError(f"This is not a link: {text[:80]}")
    return SCHEME + "?" + urlencode({"url": url, "title": " ".join(title.split())})


def _words(text: str, leave: frozenset[str]) -> set[str]:
    value = _GENDER.sub(" ", text).casefold()
    for umlaut, plain in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        value = value.replace(umlaut, plain)
    return {word for word in re.split(r"[^a-z0-9]+", value) if len(word) > 1 and word not in leave}


def from_link(url: str, title: str = "") -> tuple[str, str, str]:
    """(title, town, employer) as far as the link's own words tell."""
    host = (urlsplit(url).hostname or "").casefold()
    parts = [unquote(part) for part in urlsplit(url).path.split("/") if part]
    slug = re.sub(r"(?:--?\d+)?(?:-inline)?(?:\.html)?$", "", parts[-1]) if parts else ""
    town = employer = ""
    title = re.sub(r"\s*\|\s*(?:XING|LinkedIn|Indeed|StepStone).*$", "", title, flags=re.I)
    named = re.match(r"(.+?)\s+(?:bei|at)\s+(.+)", title, flags=re.I)
    if named:
        title, employer = named.groups()
    if "xing." in host:  # /jobs/stuttgart-data-analyst-12345
        town, _, slug = slug.partition("-")
    elif "stepstone." in host:  # /stellenangebote--Data-Analyst-Stuttgart-Firma--12345-inline.html
        words = slug.split("--")[1].split("-") if slug.count("--") else []
        from ..geography import _resolve_city
        spot = next((index for index in range(1, len(words)) if len(words[index]) > 3 and _resolve_city(words[index])), 0)
        if spot:
            slug, town, employer = "-".join(words[:spot]), words[spot], employer or " ".join(words[spot + 1:])
        else:
            slug = "-".join(words)
    elif "-at-" in slug:  # LinkedIn: /jobs/view/data-analyst-at-firma-12345
        slug, _, rest = slug.rpartition("-at-")
        employer = employer or rest.replace("-", " ")
    slug = "" if slug.isdigit() or slug in {"viewjob", "view", "jobs"} else slug.replace("-", " ").replace("_", " ")
    return " ".join((title or slug).split()), " ".join(town.split()), " ".join(employer.split())


def same_job(title: str, town: str, employer: str, stub: JobStub) -> bool:
    wanted = _words(title, _FILLER)
    if not wanted or len(wanted & _words(stub.title, _FILLER)) / len(wanted) < 0.8:
        return False
    firm = _words(employer, _LEGAL)
    if firm:
        return bool(firm & _words(stub.employer, _LEGAL)) and (not town or bool(_words(town, frozenset()) & _words(stub.location, frozenset())))
    return bool(town) and _words(town, frozenset()) <= _words(stub.location, frozenset())


class JobLinkAdapter(Adapter):
    name = "added"
    host_patterns: list[str] = []

    def __init__(self, source: str) -> None:
        query = parse_qs(source.partition("?")[2])
        self.url, self.title = query["url"][0], query.get("title", [""])[0]
        self.last_note, self.pages_walked, self.last_total_results = "", 0, None
        host = (urlsplit(self.url).hostname or "").lower()
        self.reader: Adapter = ArbeitsagenturAdapter() if host.endswith("arbeitsagentur.de") or is_job_board(self.url) else CareerPageAdapter()

    def iter_listing(self, url: str, fetch, max_pages: int | None) -> Iterator[JobStub]:
        if not is_job_board(self.url):
            yield JobStub(self.url, self.title or self.url)
            return
        title, town, employer = from_link(self.url, self.title)
        if title and (town or employer):
            for offer in ("1", "34"):
                where = f"&wo={quote(town)}" if town else ""
                search = f"https://www.arbeitsagentur.de/jobsuche/suche?angebotsart={offer}&was={quote(title)}{where}"
                for stub in self.reader.iter_listing(search, fetch, 2):
                    if same_job(title, town, employer, stub):
                        self.last_total_results = 1
                        yield stub
                        return
        self.last_note = f"{self.url} is on a site that programs may not read, and the Jobsuche does not have this job. Paste its text instead"

    def load_detail(self, stub: JobStub, fetch) -> JobAd:
        ad = self.reader.load_detail(stub, fetch)
        if not ad.title or len(ad.full_text) < 40:
            raise ValueError("this page has no readable job ad. Paste its text instead")
        return ad

    def parse_detail(self, html_or_json: str, url: str) -> JobAd:
        return self.reader.parse_detail(html_or_json, url)
