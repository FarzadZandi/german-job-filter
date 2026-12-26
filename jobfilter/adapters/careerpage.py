"""An employer's own career page. The person gives the address of a page that lists its jobs.

The job links on that page and each job page are read through the same Fetcher as every source: robots.txt is
respected, requests are slow, there is no login and no way around a bot check. A page that builds its list with
JavaScript shows no job links here, and the search says so. A job page with schema.org JobPosting data is read from
that, otherwise its title is the page's <h1> and its text the main content.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterator
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from .base import Adapter, JobAd, JobStub
from .company_ats import CompanySpec, company_source_url

SCHEME = "career-page:"
JOB_BOARD = re.compile(r"(?:^|\.)(?:xing|linkedin|indeed|stepstone|glassdoor|kununu|monster)\.", re.I)
JOB_PATH = re.compile(r"stelle|job|karriere|career|position|vacanc|offene|ausschreibung|opening", re.I)
NOT_JOB = re.compile(r"\.(?:pdf|jpe?g|png|gif|svg|zip|docx?)$|/(?:impressum|datenschutz|privacy|kontakt|contact|"
                     r"login|anmelden|registr|newsletter|presse|news)(?:/|$)", re.I)
NEXT_WORDS = re.compile(r"^(?:weiter|n(?:ä|ae)chste(?: seite)?|next(?: page)?|›|»|>)$", re.I)
MAX_PAGES = 5
HOURS = re.compile(r"\b(\d{2})(?:[,.]\d)?\s*(?:Std\.?|Stunden)\s*(?:/|pro|je|in der)\s*Woche", re.I)
FORMAT_WORDS = re.compile(r"\b(Vollzeit|Teilzeit|Werkstudent\w*|Praktikum|Ausbildung|Trainee|befristet|unbefristet)\b", re.I)
SCHEMA_TYPES = {"FULL_TIME": "Vollzeit", "PART_TIME": "Teilzeit", "INTERN": "Praktikum", "TEMPORARY": "befristet",
                "CONTRACTOR": "freie Mitarbeit", "PER_DIEM": "Aushilfe", "VOLUNTEER": "Ehrenamt", "OTHER": ""}
PLACE_LABEL = re.compile(r"\b(?:Standort|Arbeitsort|Einsatzort|Location)e?[ \t]*:?\s*([A-ZÄÖÜ][\wäöüß.\- ]{2,40})")
# Employers' boards with an official public feed: the feed is read instead of the page.
_FEEDS = ((re.compile(r"^(?:job-)?boards(?:\.eu)?\.greenhouse\.io$"), "greenhouse"), (re.compile(r"^jobs\.lever\.co$"), "lever"),
          (re.compile(r"^jobs\.ashbyhq\.com$"), "ashby"), (re.compile(r"^(?:jobs|careers)\.smartrecruiters\.com$"), "smartrecruiters"))
IN_GERMANY = ("germany", "deutschland", "remote germany", "germany remote", "remote - germany", "dach", "berlin", "hamburg",
              "munich", "münchen", "cologne", "köln", "frankfurt", "stuttgart", "düsseldorf", "leipzig", "dortmund", "essen",
              "bremen", "dresden", "hannover", "nuremberg", "nürnberg", "bonn", "karlsruhe", "mannheim", "heidelberg")


def is_job_board(url: str) -> bool:
    return bool(JOB_BOARD.search((urlsplit(url).hostname or "").removeprefix("www.")))


def career_source(address: str, places: tuple[str, ...] = ()) -> str:
    """How an address is searched: a Jobsuche address as it is, a known board by its feed, else the page itself."""
    address = str(address or "").strip()
    parts = urlsplit(address)
    host = (parts.hostname or "").lower()
    if host == "arbeitsagentur.de" or host.endswith(".arbeitsagentur.de"):
        return address
    token = next((part for part in parts.path.split("/") if part), "")
    for pattern, ats in _FEEDS:
        if token and pattern.match(host):
            name = unquote(token)
            return company_source_url(CompanySpec(name, ats, name), (*IN_GERMANY, *places))
    return SCHEME + address


def page_address(url: str) -> str:
    return url.removeprefix(SCHEME)


def _clean(text: object) -> str:
    return " ".join(str(text or "").split())


def _same_site(one: str, other: str) -> bool:
    return (urlsplit(one).hostname or "").lower().removeprefix("www.") == (urlsplit(other).hostname or "").lower().removeprefix("www.")


def _no_fragment(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def job_links(html: str, base: str) -> list[tuple[str, str]]:
    """(address, title) of the job links on a list page: same site, a job-like path, link text of a title's length."""
    listing = urlsplit(base).path.rstrip("/")
    found: dict[str, str] = {}
    for anchor in BeautifulSoup(html or "", "lxml").find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url = _no_fragment(urljoin(base, href))
        path = urlsplit(url).path
        if not _same_site(url, base) or NOT_JOB.search(path) or not JOB_PATH.search(path) or path.rstrip("/") == listing:
            continue
        title = _clean(anchor.get_text(" "))
        if len([part for part in path.split("/") if part]) >= 2 and 8 <= len(title) <= 160:
            found.setdefault(url, title)
    return list(found.items())


def next_page(html: str, base: str) -> str:
    """The address of the next list page (rel=next or a "Weiter" link on the same path), or ""."""
    path = urlsplit(base).path.rstrip("/")
    for anchor in BeautifulSoup(html or "", "lxml").find_all(["a", "link"], href=True):
        rel = " ".join(anchor.get("rel") or []).casefold()
        text = _clean(anchor.get_text(" ") if anchor.name == "a" else "")
        if "next" in rel or NEXT_WORDS.match(text) or NEXT_WORDS.match(_clean(anchor.get("aria-label"))):
            url = _no_fragment(urljoin(base, str(anchor["href"])))
            if _same_site(url, base) and urlsplit(url).path.rstrip("/") == path and url != base:
                return url
    return ""


def script_only(html: str) -> bool:
    soup = BeautifulSoup(html or "", "lxml")
    scripts = len(soup.find_all("script"))
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return scripts >= 3 and len(_clean(soup.get_text(" "))) < 1500


def employment_words(kind: object, text: str) -> str:
    """The employment type in German words: schema.org's type, else the page's words, else its weekly hours."""
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    words = [word for word in (SCHEMA_TYPES.get(str(item).upper(), _clean(item)) for item in kinds) if word]
    if not words:
        words = list(dict.fromkeys(match.group(1).capitalize() for match in FORMAT_WORDS.finditer(text or "")))
    if not any(word.casefold() in {"vollzeit", "teilzeit"} for word in words):
        hours = [int(match.group(1)) for match in HOURS.finditer(text or "")]
        if hours:
            words.append("Vollzeit" if max(hours) >= 35 else "Teilzeit")
    return ", ".join(words)


def place_of(url: str, text: str) -> str:
    """The job's town: a "Standort:" line of the page, else a part of its address that names a German town."""
    found = PLACE_LABEL.search(text or "")
    if found:
        return _clean(found.group(1))
    from ..geography import _resolve_city
    for part in [part for part in urlsplit(url).path.split("/") if part][:-1]:
        name = unquote(part).replace("-", " ")
        point = _resolve_city(name) if len(name) > 3 and not JOB_PATH.search(name) else None
        if point:
            return point.name
    return ""


def _site_name(soup: BeautifulSoup, url: str) -> str:
    meta = soup.find("meta", attrs={"property": "og:site_name"})
    return (_clean(meta.get("content")) if meta else "") or (urlsplit(url).hostname or "").removeprefix("www.")


def _posting(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items if isinstance(items, list) else []:
            kind = item.get("@type") if isinstance(item, dict) else None
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                return item
    return {}


def _place(posting: dict[str, Any]) -> str:
    places = posting.get("jobLocation") or []
    names = []
    for place in places if isinstance(places, list) else [places]:
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, dict) and address.get("addressLocality"):
            names.append(_clean(address["addressLocality"]))
    return ", ".join(dict.fromkeys(names))


class CareerPageAdapter(Adapter):
    name = "career page"
    host_patterns: list[str] = []

    def __init__(self, url: str = "") -> None:
        self.last_note, self.pages_walked, self.last_total_results = "", 0, None

    def iter_listing(self, url: str, fetch, max_pages: int | None) -> Iterator[JobStub]:
        address, seen = page_address(url), set()
        for _ in range(min(MAX_PAGES, max_pages or MAX_PAGES)):
            page = fetch.get(address)
            self.pages_walked += 1
            base = getattr(page, "url", "") or address
            links = job_links(page.text, base)
            if not links and not seen:
                self.last_note = (f"{address} builds its list with JavaScript, so its jobs cannot be read"
                                  if script_only(page.text) else f"{address} shows no job links")
            for link, title in links:
                if link not in seen:
                    seen.add(link)
                    yield JobStub(url=link, title=title)
            address = next_page(page.text, base)
            if not address:
                break
        self.last_total_results = len(seen)

    def parse_detail(self, html_or_json: str, url: str) -> JobAd:
        soup = BeautifulSoup(html_or_json or "", "lxml")
        posting, employer = _posting(soup), _site_name(soup, url)
        heading = soup.find("h1")
        title = (_clean(heading.get_text(" ")) if heading else "") or _clean(soup.title.get_text(" ") if soup.title else "")
        text = BeautifulSoup(str(posting.get("description") or ""), "lxml").get_text("\n", strip=True) or self._text(soup)
        organisation = posting.get("hiringOrganization")
        if isinstance(organisation, dict):
            employer = _clean(organisation.get("name")) or employer
        return JobAd(url=url, title=_clean(posting.get("title")) or title, employer=employer,
                     location=_place(posting) or place_of(url, text), posted_date=_clean(posting.get("datePosted"))[:10],
                     deadline=_clean(posting.get("validThrough"))[:10], full_text=text,
                     employment_type=employment_words(posting.get("employmentType"), text),
                     raw_meta={"structured": bool(posting)})

    @staticmethod
    def _text(soup: BeautifulSoup) -> str:
        for tag in soup(["script", "style", "noscript", "template", "nav", "header", "footer", "form"]):
            tag.decompose()
        return (soup.find("main") or soup.find("article") or soup.body or soup).get_text("\n", strip=True)
