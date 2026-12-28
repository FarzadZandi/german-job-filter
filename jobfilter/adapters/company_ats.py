from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import yaml
from bs4 import BeautifulSoup

from jobfilter.fetch import Fetcher

from .base import Adapter, JobAd, JobStub
from .nearby import Near, is_near, near_text, parse_near

LOGGER = logging.getLogger(__name__)


SUPPORTED_ATS = {"greenhouse", "lever", "ashby", "smartrecruiters", "workday", "successfactors", "personio"}
# Readers that ask the employer's search for each town by name; the others read the whole German list.
SEARCHED_BY_TOWN = {"workday", "successfactors"}
PAGES_PER_TOWN = 10
WORKDAY_PAGE = 20
_LOCALE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
_SF_JOB = re.compile(r"/job/[^/?#]+/\d+/?$")
_SF_TOTAL = re.compile(r"(\d[\d.,]*)\s*(?:bis|to|–|-)\s*(\d[\d.,]*)\s*(?:von|of)\s*(\d[\d.,]*)", re.I)
_MANY_PLACES = re.compile(r"^\d+\s+(?:locations|standorte|orte)$", re.I)


@dataclass(frozen=True)
class CompanySpec:
    name: str
    ats: str
    token: str
    active: bool = True
    host: str = ""


def company_source_url(spec: CompanySpec, location_terms: Iterable[str] = (), near: Near = (),
                       towns: Iterable[str] = ()) -> str:
    """The source address of one employer. `near` keeps only jobs within the person's radius; `towns` are the
    names the employer's own search is asked for (Workday, SuccessFactors)."""
    query = {"name": spec.name}
    terms = tuple(str(term).strip() for term in location_terms if str(term).strip())
    if terms:
        query["locations"] = "|".join(terms)
    if spec.host:
        query["host"] = spec.host
    if near:
        query["near"] = near_text(near)
    towns = tuple(dict.fromkeys(str(town).strip() for town in towns if str(town).strip()))
    if towns:
        query["towns"] = "|".join(towns)
    return f"company-ats://{spec.ats}/{quote(spec.token, safe='')}?{urlencode(query)}"


def load_company_sources(path: str | Path, location_terms: Iterable[str] = ()) -> list[str]:
    source_path = Path(path)
    if not source_path.exists():
        raise FileNotFoundError(f"Company source file does not exist: {source_path}")
    raw = yaml.safe_load(source_path.read_text(encoding="utf-8")) or {}
    rows = raw.get("companies", []) if isinstance(raw, Mapping) else raw
    if not isinstance(rows, list):
        raise ValueError("Company source file must contain a 'companies' list")
    sources: list[str] = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, Mapping):
            raise ValueError(f"Company entry {index} must be a mapping")
        active = row.get("active", True)
        if isinstance(active, str):
            active = active.strip().casefold() in {"1", "true", "yes", "y"}
        if not active:
            continue
        spec = CompanySpec(
            name=str(row.get("name") or row.get("company_name") or "").strip(),
            ats=str(row.get("ats") or row.get("ats_type") or "").strip().casefold(),
            token=str(row.get("token") or row.get("board_token") or "").strip(),
            host=str(row.get("host") or "").strip().casefold(),
        )
        if not spec.name or not spec.token:
            raise ValueError(f"Company entry {index} needs name and token")
        if spec.ats not in SUPPORTED_ATS:
            raise ValueError(
                f"Company entry {index} has unsupported ATS {spec.ats!r}; "
                f"supported: {', '.join(sorted(SUPPORTED_ATS))}"
            )
        sources.append(company_source_url(spec, location_terms))
    return sources


def _plain_text(value: object) -> str:
    return BeautifulSoup(str(value or ""), "lxml").get_text("\n", strip=True)


def _date_text(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.isdigit():
        try:
            return datetime.fromtimestamp(int(text) / 1000, tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return ""
    return text[:10]


def _structured_label(value: object) -> str:
    if isinstance(value, Mapping):
        return str(value.get("label") or value.get("id") or "").strip()
    return str(value or "").strip()


def _employment_type(title: str, structured: object = "") -> str:
    structured_text = _structured_label(structured)
    if structured_text:
        return structured_text
    normalized = title.casefold()
    if any(term in normalized for term in ("werkstudent", "working student")):
        return "Werkstudent"
    if any(term in normalized for term in ("praktikum", "internship", " intern ")):
        return "Praktikum"
    if any(term in normalized for term in ("teilzeit", "part-time", "part time")):
        return "Teilzeit"
    return "Vollzeit"


def _job_kind(title: str, time_type: object = "") -> str:
    """Werkstudent and Praktikum from the title first, then the portal's full-time or part-time field."""
    kind = _employment_type(title)
    if kind != "Vollzeit":
        return kind
    text = str(time_type or "").casefold()
    if any(word in text for word in ("part", "teil")):
        return "Teilzeit"
    if any(word in text for word in ("intern", "praktik")):
        return "Praktikum"
    return "Vollzeit"


def _number(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


def successfactors_rows(html: str, base: str) -> list[tuple[str, str, str]]:
    """(address, title, location) of the jobs on one SuccessFactors search page. Each job's link appears twice
    (wide and narrow screens); the place is the row's jobLocation, else the row's other text."""
    soup = BeautifulSoup(html or "", "lxml")
    found: dict[str, tuple[str, str]] = {}
    for anchor in soup.find_all("a", href=True):
        url = urljoin(base, str(anchor["href"]).strip()).split("#")[0]
        if urlsplit(url).hostname != urlsplit(base).hostname or not _SF_JOB.search(urlsplit(url).path):
            continue
        title = " ".join(anchor.get_text(" ").split())
        if not title or url in found and found[url][0]:
            continue
        row = anchor.find_parent("tr") or anchor.find_parent("li") or anchor.parent
        place = row.select_one(".jobLocation, [class*=location], [class*=Location]") if row else None
        location = " ".join((place.get_text(" ") if place else "").split())
        if not location and row:
            location = " ".join(row.get_text(" ").replace(title, " ").split())[:120]
        found[url] = (title, location)
    return [(url, title, location) for url, (title, location) in found.items()]


def successfactors_total(html: str) -> int | None:
    found = _SF_TOTAL.search(" ".join(BeautifulSoup(html or "", "lxml").get_text(" ").split()))
    return _number(found.group(3)) if found else None


def _location_relevant(location: str, location_terms: Iterable[str]) -> bool:
    normalized = location.casefold()
    ascii_variants = (
        normalized.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    )
    return bool(re.search(r"(?:^|[,;/\s])de(?:$|[,;/\s])", normalized)) or any(
        term.casefold() in normalized or term.casefold() in ascii_variants for term in location_terms
    )


class CompanyATSAdapter(Adapter):
    """Read public company job-board APIs and normalize them into JobAds."""

    host_patterns: list[str] = []
    requires_position_delay = False

    def __init__(self, source_url: str):
        parts = urlsplit(source_url)
        if parts.scheme != "company-ats":
            raise ValueError(f"Not a company ATS source: {source_url}")
        self.ats = parts.netloc.casefold()
        self.token = unquote(parts.path.strip("/"))
        self.company = parse_qs(parts.query).get("name", [self.token])[0].strip()
        query = parse_qs(parts.query)
        self.location_terms = tuple(
            term for term in query.get("locations", ["germany|deutschland"])[0].split("|") if term
        )
        self.host = query.get("host", [""])[0].strip().casefold()
        self.near = parse_near(query.get("near", [""])[0])
        self.towns = tuple(town for town in query.get("towns", [""])[0].split("|") if town)
        self.last_note = ""
        if self.ats not in SUPPORTED_ATS or not self.token:
            raise ValueError(f"Invalid company ATS source: {source_url}")
        if self.ats in {"workday", "successfactors"} and not self.host:
            raise ValueError(f"{self.ats} needs the portal's host: {source_url}")
        if self.ats == "workday" and "/" not in self.token:
            raise ValueError(f"workday needs tenant/site as its token: {source_url}")
        # Each employer is its own source in the summary and the lists: "Kaufland (successfactors)".
        self.name = f"{self.company} ({self.ats})"
        self.pages_walked = 0
        self.last_total_results: int | None = None
        self._ads: dict[str, JobAd] = {}

    def parse_detail(self, html_or_json: str, url: str) -> JobAd:
        raise NotImplementedError("Company ATS feeds already include normalized job details")

    def load_detail(self, stub: JobStub, fetch: Fetcher) -> JobAd:
        try:
            ad = self._ads[stub.url]
        except KeyError as exc:
            raise ValueError(f"Company ATS detail was not cached for {stub.url}") from exc
        if ad.raw_meta.get("detail_pending"):
            # Fetched here, not during listing, so only unseen jobs cost a request.
            detail = {"workday": self._workday_detail, "successfactors": self._successfactors_detail,
                      "greenhouse": self._successfactors_detail}.get(self.ats, self._smartrecruiters_detail)
            ad = detail(ad, fetch)
            self._ads[stub.url] = ad
        return ad

    def _store(self, ads: Iterable[JobAd]) -> Iterator[JobStub]:
        for ad in ads:
            if not ad.url or not ad.title or not self._relevant(ad):
                continue
            self._ads[ad.url] = ad
            yield JobStub(ad.url, ad.title, ad.employer, ad.location, ad.posted_date)

    def _relevant(self, ad: JobAd) -> bool:
        if not self.near:
            return _location_relevant(ad.location, self.location_terms)
        # A job the portal found for a town by name, listed as "3 Locations", is kept: its page names the places.
        return is_near(ad.location, self.near) or bool(ad.raw_meta.get("found_for_town"))

    def _pages(self, max_pages: int | None) -> int:
        return min(max_pages, PAGES_PER_TOWN) if max_pages else PAGES_PER_TOWN

    @staticmethod
    def _json(fetch: Fetcher, url: str) -> Any:
        return json.loads(fetch.get(url, expect_json=True).text)

    def _greenhouse(self, fetch: Fetcher) -> list[JobAd]:
        if ".eu." in self.host:
            return self._greenhouse_eu(fetch)
        url = f"https://boards-api.greenhouse.io/v1/boards/{quote(self.token, safe='')}/jobs?content=true"
        data = self._json(fetch, url)
        self.pages_walked += 1
        rows = data.get("jobs", []) if isinstance(data, Mapping) else []
        self.last_total_results = len(rows)
        ads = []
        for row in rows:
            text = _plain_text(row.get("content"))
            location = str((row.get("location") or {}).get("name") or "").strip()
            ads.append(JobAd(
                url=str(row.get("absolute_url") or "").strip(),
                title=str(row.get("title") or "").strip(),
                employer=self.company,
                location=location,
                posted_date=_date_text(row.get("updated_at")),
                full_text=text,
                employment_type=_employment_type(str(row.get("title") or "")),
                raw_meta={"ats": self.ats, "board_token": self.token},
            ))
        return ads

    def _lever(self, fetch: Fetcher) -> list[JobAd]:
        url = f"https://api.lever.co/v0/postings/{quote(self.token, safe='')}?mode=json"
        rows = self._json(fetch, url)
        self.pages_walked += 1
        if not isinstance(rows, list):
            raise ValueError(f"Lever returned a non-list payload for {self.company}")
        self.last_total_results = len(rows)
        ads = []
        for row in rows:
            categories = row.get("categories") or {}
            location = categories.get("location") or ""
            if isinstance(location, list):
                location = ", ".join(str(value) for value in location if value)
            sections: list[str] = []
            opening = row.get("descriptionPlain") or _plain_text(row.get("description"))
            if opening:
                sections.append(str(opening))
            for section in row.get("lists") or []:
                if section.get("text"):
                    sections.append(str(section["text"]))
                if section.get("content"):
                    sections.append(_plain_text(section["content"]))
            additional = row.get("additionalPlain") or _plain_text(row.get("additional"))
            if additional:
                sections.append(str(additional))
            text = "\n\n".join(value.strip() for value in sections if value and value.strip())
            title = str(row.get("text") or "").strip()
            ads.append(JobAd(
                url=str(row.get("hostedUrl") or row.get("applyUrl") or "").strip(),
                title=title,
                employer=self.company,
                location=str(location).strip(),
                posted_date=_date_text(row.get("createdAt")),
                full_text=text,
                employment_type=_employment_type(title, categories.get("commitment")),
                raw_meta={"ats": self.ats, "board_token": self.token},
            ))
        return ads

    def _ashby(self, fetch: Fetcher) -> list[JobAd]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{quote(self.token, safe='')}"
        data = self._json(fetch, url)
        self.pages_walked += 1
        rows = data.get("jobs", []) if isinstance(data, Mapping) else []
        self.last_total_results = len(rows)
        ads = []
        for row in rows:
            locations = [str(row.get("location") or "").strip()]
            locations.extend(
                str(item.get("location") or "").strip()
                for item in (row.get("secondaryLocations") or [])
                if item.get("location")
            )
            location = ", ".join(dict.fromkeys(value for value in locations if value))
            text = _plain_text(row.get("descriptionHtml")) or str(row.get("descriptionPlain") or "").strip()
            title = str(row.get("title") or "").strip()
            ads.append(JobAd(
                url=str(row.get("jobUrl") or row.get("applyUrl") or "").strip(),
                title=title,
                employer=self.company,
                location=location,
                posted_date=_date_text(row.get("publishedAt")),
                full_text=text,
                employment_type=_employment_type(title, row.get("employmentType")),
                raw_meta={"ats": self.ats, "board_token": self.token},
            ))
        return ads

    def _smartrecruiters(self, fetch: Fetcher) -> list[JobAd]:
        offset, limit = 0, 100
        ads: list[JobAd] = []
        total = 0
        while True:
            url = (
                "https://api.smartrecruiters.com/v1/companies/"
                f"{quote(self.token, safe='')}/postings?limit={limit}&offset={offset}&country=de"
            )
            data = self._json(fetch, url)
            self.pages_walked += 1
            rows = data.get("content", []) if isinstance(data, Mapping) else []
            total = int(data.get("totalFound") or len(rows)) if isinstance(data, Mapping) else len(rows)
            for row in rows:
                location_data = row.get("location") or {}
                location = ", ".join(
                    str(location_data.get(key) or "").strip()
                    for key in ("city", "region", "country", "countryCode")
                    if location_data.get(key)
                )
                if not _location_relevant(location, self.location_terms):
                    continue
                posting_id = str(row.get("id") or "").strip()
                department = _structured_label(row.get("department"))
                title = str(row.get("name") or "").strip()
                # The public posting page; the API "ref" field is an API URL, not a page.
                job_url = str(row.get("postingUrl") or row.get("applyUrl") or "").strip()
                if not job_url and posting_id:
                    job_url = (
                        f"https://jobs.smartrecruiters.com/{quote(self.token, safe='')}/"
                        f"{quote(posting_id, safe='')}"
                    )
                ads.append(JobAd(
                    url=job_url,
                    title=title,
                    employer=self.company,
                    location=location,
                    posted_date=_date_text(row.get("releasedDate")),
                    full_text=f"Department: {department}" if department else "",
                    employment_type=_employment_type(title, row.get("typeOfEmployment")),
                    raw_meta={
                        "ats": self.ats,
                        "board_token": self.token,
                        "posting_id": posting_id,
                        "detail_pending": bool(posting_id),
                    },
                ))
            offset += limit
            if not rows or offset >= total:
                break
        self.last_total_results = total
        return ads

    def _smartrecruiters_detail(self, ad: JobAd, fetch: Fetcher) -> JobAd:
        """Fetch one SmartRecruiters posting and build the scoring text from its sections."""
        posting_id = str(ad.raw_meta.get("posting_id") or "")
        detail_url = (
            "https://api.smartrecruiters.com/v1/companies/"
            f"{quote(self.token, safe='')}/postings/{quote(posting_id, safe='')}"
        )
        detail = self._json(fetch, detail_url)
        if not isinstance(detail, Mapping):
            raise ValueError(f"SmartRecruiters returned an unexpected detail payload for {ad.url}")
        self.pages_walked += 1
        text_parts = [ad.full_text] if ad.full_text else []
        sections = (detail.get("jobAd") or {}).get("sections") or {}
        if isinstance(sections, Mapping):
            for section in sections.values():
                if not isinstance(section, Mapping):
                    continue
                section_title = _plain_text(section.get("title"))
                section_text = _plain_text(section.get("text"))
                if section_title:
                    text_parts.append(section_title)
                if section_text:
                    text_parts.append(section_text)
        posting_url = str(detail.get("postingUrl") or "").strip()
        structured_type = detail.get("typeOfEmployment")
        return replace(
            ad,
            url=posting_url if posting_url.startswith("https://") else ad.url,
            full_text="\n\n".join(part for part in text_parts if part),
            employment_type=(
                _employment_type(ad.title, structured_type) if structured_type else ad.employment_type
            ),
            raw_meta={
                key: value for key, value in ad.raw_meta.items() if key != "detail_pending"
            } | {"detail_loaded": True},
        )

    def _greenhouse_eu(self, fetch: Fetcher, pages: int = PAGES_PER_TOWN) -> list[JobAd]:
        """A board in Greenhouse's EU region. Its data address is closed to programs in robots.txt, its job page is
        not: each job is a link with the title first and the place after it. Each job's page is read later."""
        base = f"https://{self.host}/{quote(self.token, safe='')}"
        pattern = re.compile(rf"/{re.escape(self.token)}/jobs/\d+")
        ads: dict[str, JobAd] = {}
        for number in range(1, pages + 1):
            page = fetch.get(base if number == 1 else f"{base}?page={number}")
            self.pages_walked += 1
            new = 0
            for anchor in BeautifulSoup(page.text or "", "lxml").find_all("a", href=True):
                url = urljoin(base, str(anchor["href"])).split("?")[0]
                if not pattern.search(urlsplit(url).path) or url in ads:
                    continue
                strings = list(anchor.stripped_strings)
                if not strings:
                    continue
                title, place = strings[0], " ".join(strings[1:]).replace("|", ", ")
                ads[url] = JobAd(url=url, title=title, employer=self.company, location=place,
                                 employment_type=_job_kind(title),
                                 raw_meta={"ats": self.ats, "board_token": self.token, "detail_pending": True})
                new += 1
            if not new:
                break
        self.last_total_results = len(ads)
        return list(ads.values())

    # ------------------------------------------------------------------------------------------------- Workday
    def _workday_base(self) -> str:
        tenant, site = self.token.split("/", 1)
        return f"https://{self.host}/wday/cxs/{quote(tenant, safe='')}/{quote(site, safe='')}"

    def _workday(self, fetch: Fetcher, max_pages: int | None = None) -> list[JobAd]:
        """Workday's public job search, which the portal's own page calls: one question per town, 20 jobs a page."""
        site = self.token.split("/", 1)[1]
        base = self._workday_base()
        ads: dict[str, JobAd] = {}
        for town in self.towns or ("",):
            offset, total = 0, None
            for _ in range(self._pages(max_pages)):
                payload = {"appliedFacets": {}, "limit": WORKDAY_PAGE, "offset": offset, "searchText": town}
                data = json.loads(fetch.post_json(f"{base}/jobs", payload).text)
                self.pages_walked += 1
                rows = (data.get("jobPostings") or []) if isinstance(data, Mapping) else []
                if total is None:
                    total = int(data.get("total") or 0) if isinstance(data, Mapping) else 0
                for row in rows:
                    path = str(row.get("externalPath") or "").strip()
                    title = str(row.get("title") or "").strip()
                    if not path or not title:
                        continue
                    location = str(row.get("locationsText") or "").strip()
                    many = bool(_MANY_PLACES.match(location))
                    ads.setdefault(f"https://{self.host}/{site}{path}", JobAd(
                        url=f"https://{self.host}/{site}{path}",
                        title=title,
                        employer=self.company,
                        location=location,
                        employment_type=_job_kind(title),
                        raw_meta={"ats": self.ats, "board_token": self.token, "detail_pending": True,
                                  "detail_api": f"{base}{path}", "found_for_town": town if many and town else ""},
                    ))
                offset += WORKDAY_PAGE
                if not rows or offset >= (total or 0):
                    break
        self.last_total_results = len(ads)
        return list(ads.values())

    def _workday_detail(self, ad: JobAd, fetch: Fetcher) -> JobAd:
        data = self._json(fetch, str(ad.raw_meta["detail_api"]))
        self.pages_walked += 1
        info = (data.get("jobPostingInfo") or {}) if isinstance(data, Mapping) else {}
        places = [str(info.get("location") or "").strip(), *map(str, info.get("additionalLocations") or [])]
        location = "; ".join(dict.fromkeys(place.strip() for place in places if place and place.strip()))
        organisation = (data.get("hiringOrganization") or {}).get("name") if isinstance(data, Mapping) else ""
        return replace(
            ad,
            url=str(info.get("externalUrl") or "").strip() or ad.url,
            title=str(info.get("title") or "").strip() or ad.title,
            employer=self.company or str(organisation or ""),
            location=location or ad.location,
            posted_date=_date_text(info.get("startDate")) or ad.posted_date,
            full_text=_plain_text(info.get("jobDescription")),
            employment_type=_job_kind(ad.title, info.get("timeType")),
            raw_meta={key: value for key, value in ad.raw_meta.items() if key != "detail_pending"}
            | {"detail_loaded": True, "job_id": str(info.get("jobReqId") or "")},
        )

    # ------------------------------------------------------------------------------------------ SuccessFactors
    def _successfactors(self, fetch: Fetcher, max_pages: int | None = None) -> list[JobAd]:
        """A SuccessFactors career site's search page, read as HTML: one search per town, 25 jobs a page."""
        ads: dict[str, JobAd] = {}
        for town in self.towns or ("",):
            start = 0
            for _ in range(self._pages(max_pages)):
                url = (f"https://{self.host}/search/?q=&locationsearch={quote(town)}"
                       f"&startrow={start}")
                page = fetch.get(url)
                self.pages_walked += 1
                rows = successfactors_rows(page.text, getattr(page, "url", "") or url)
                total = successfactors_total(page.text)
                for job_url, title, location in rows:
                    ads.setdefault(job_url, JobAd(
                        url=job_url, title=title, employer=self.company, location=location,
                        employment_type=_job_kind(title),
                        raw_meta={"ats": self.ats, "board_token": self.token, "detail_pending": True},
                    ))
                start += len(rows)
                if not rows or total is None or start >= total:
                    break
        if not ads:
            self.last_note = f"{self.company} ({self.host}) showed no job links on its search page"
        self.last_total_results = len(ads)
        return list(ads.values())

    def _successfactors_detail(self, ad: JobAd, fetch: Fetcher) -> JobAd:
        from .careerpage import CareerPageAdapter

        html = fetch.get(ad.url, cache_detail=True).text
        self.pages_walked += 1
        parsed = CareerPageAdapter().parse_detail(html, ad.url)
        soup = BeautifulSoup(html or "", "lxml")
        body = soup.select_one("[itemprop=description], .jobdescription, .job-description, .jobDisplay")
        place = soup.select_one("[itemprop=jobLocation], .jobGeoLocation, .jobLocation")
        posted = soup.select_one("[itemprop=datePosted]")
        text = body.get_text("\n", strip=True) if body else parsed.full_text
        return replace(
            ad,
            location=(" ".join(place.get_text(" ").split()) if place else "") or ad.location,
            posted_date=_date_text(posted.get("content") or posted.get_text(" ")) if posted else parsed.posted_date,
            full_text=text,
            employment_type=_job_kind(ad.title, parsed.employment_type),
            raw_meta={key: value for key, value in ad.raw_meta.items() if key != "detail_pending"} | {"detail_loaded": True},
        )

    # ----------------------------------------------------------------------------------------------- Personio
    def _personio(self, fetch: Fetcher, max_pages: int | None = None) -> list[JobAd]:
        """Personio's public XML feed of one employer: every open job with its whole text."""
        host = self.host or f"{self.token}.jobs.personio.de"
        text = fetch.get(f"https://{host}/xml?language=de").text
        self.pages_walked += 1
        soup = BeautifulSoup(text or "", "xml")
        ads = []
        for position in soup.find_all("position"):
            def value(name: str) -> str:
                tag = position.find(name, recursive=False)
                return " ".join(tag.get_text(" ").split()) if tag else ""
            job_id, title = value("id"), value("name")
            offices = [value("office"), *(" ".join(tag.get_text(" ").split())
                                          for tag in position.select("additionalOffices > office"))]
            sections = []
            for part in position.find_all("jobDescription"):
                name, body = part.find("name"), part.find("value")
                if name and name.get_text(strip=True):
                    sections.append(name.get_text(strip=True))
                if body:
                    sections.append(_plain_text(body.get_text()))
            kind = value("employmentType")
            ads.append(JobAd(
                url=f"https://{host}/job/{quote(job_id, safe='')}?language=de",
                title=title,
                employer=self.company,
                location="; ".join(dict.fromkeys(office for office in offices if office)),
                posted_date=_date_text(value("createdAt")),
                full_text="\n\n".join(section for section in sections if section),
                employment_type="Praktikum" if kind.casefold() == "intern" else _job_kind(title, value("schedule")),
                raw_meta={"ats": self.ats, "board_token": self.token},
            ))
        self.last_total_results = len(ads)
        return ads

    def iter_listing(self, url: str, fetch: Fetcher, max_pages: int | None) -> Iterator[JobStub]:
        loaders = {
            "greenhouse": self._greenhouse,
            "lever": self._lever,
            "ashby": self._ashby,
            "smartrecruiters": self._smartrecruiters,
        }
        if self.ats == "workday":
            ads = self._workday(fetch, max_pages)
        elif self.ats == "successfactors":
            ads = self._successfactors(fetch, max_pages)
        elif self.ats == "personio":
            ads = self._personio(fetch, max_pages)
        else:
            ads = loaders[self.ats](fetch)
        stubs = list(self._store(ads))
        where = "within your distance" if self.near else "in Germany"
        LOGGER.info("Employer portal %s: %s of %s listed jobs %s", self.name, len(stubs), len(ads), where)
        yield from stubs
