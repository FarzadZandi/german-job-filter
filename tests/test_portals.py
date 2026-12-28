"""Large employers' portals: Workday, SuccessFactors and Personio readers, the place filter and the shared list.

The answers below have the shape of each portal's public answer; employers and jobs are made up.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from jobfilter.adapters import adapter_for_url
from jobfilter.adapters.company_ats import CompanySpec, company_source_url
from jobfilter.adapters.nearby import is_near, parse_near
from jobfilter.employers import Employer, employer_sources, employers, searched
from jobfilter.profile import Profile


class FakeFetch:
    def __init__(self, gets=None, posts=None):
        self.gets, self.posts, self.calls = gets or {}, posts or {}, []

    def get(self, url, **_):
        self.calls.append(("GET", url))
        for start, text in self.gets.items():
            if url.startswith(start):
                return SimpleNamespace(text=text, url=url)
        raise AssertionError(f"unexpected GET {url}")

    def post_json(self, url, payload):
        self.calls.append(("POST", url, payload))
        return SimpleNamespace(text=json.dumps(self.posts[url](payload)), url=url)


NEAR = (("Heilbronn", 30),)


def source(ats, token, host="", towns=("Heilbronn",)):
    return company_source_url(CompanySpec("Musterfirma", ats, token, host=host), ("germany",), near=NEAR, towns=towns)


def test_a_place_counts_when_one_part_of_it_is_a_town_within_the_distance():
    assert is_near("Neckarsulm, Baden-Württemberg, DE", NEAR)
    assert is_near("Berlin; Heilbronn", NEAR)
    assert not is_near("Hamburg, DE", NEAR)
    assert not is_near("Germany", NEAR)
    assert is_near("Title City Ludwigsburg Country/Region DE Job Area Logistik", (("Heilbronn", 50),))
    assert not is_near("Title City Nová Ves Country/Region CZ Job Area Trainee programy", (("Heilbronn", 50),))
    assert parse_near("Heilbronn~50|Stuttgart~25") == (("Heilbronn", 50), ("Stuttgart", 25))


def test_workday_asks_each_town_and_keeps_only_jobs_within_the_distance():
    base = "https://muster.wd3.myworkdayjobs.com/wday/cxs/muster/Careers"

    def jobs(payload):
        assert payload["searchText"] == "Heilbronn"
        rows = [
            {"title": "Werkstudent Data Analytics (m/w/d)", "externalPath": "/job/Heilbronn/Werkstudent_R1",
             "locationsText": "Heilbronn"},
            {"title": "Controller (m/w/d)", "externalPath": "/job/Hamburg/Controller_R2", "locationsText": "Hamburg"},
            {"title": "Data Engineer (m/w/d)", "externalPath": "/job/x/Data-Engineer_R3", "locationsText": "3 Locations"},
        ]
        return {"total": 3, "jobPostings": rows[payload["offset"]:payload["offset"] + 20]}

    detail = {"jobPostingInfo": {"title": "Werkstudent Data Analytics (m/w/d)", "jobDescription": "<p>Du analysierst Daten.</p>",
                                 "location": "Heilbronn", "additionalLocations": ["Neckarsulm"], "timeType": "Teilzeit",
                                 "startDate": "2026-12-20", "jobReqId": "R1",
                                 "externalUrl": "https://muster.wd3.myworkdayjobs.com/Careers/job/Heilbronn/Werkstudent_R1"}}
    fetch = FakeFetch(gets={f"{base}/job/Heilbronn/Werkstudent_R1": json.dumps(detail)}, posts={f"{base}/jobs": jobs})
    adapter = adapter_for_url(source("workday", "muster/Careers", "muster.wd3.myworkdayjobs.com"))
    stubs = list(adapter.iter_listing("", fetch, None))
    assert [stub.title for stub in stubs] == ["Werkstudent Data Analytics (m/w/d)", "Data Engineer (m/w/d)"]
    ad = adapter.load_detail(stubs[0], fetch)
    assert ad.full_text == "Du analysierst Daten." and ad.location == "Heilbronn; Neckarsulm"
    assert ad.employment_type == "Werkstudent" and ad.posted_date == "2026-12-20" and ad.employer == "Musterfirma"
    assert sum(call[0] == "POST" for call in fetch.calls) == 1


SF_PAGE = """<html><body><span>Es werden 1 bis 3 von 3 Stellen angezeigt</span><table>
<tr class="data-row"><td><a class="jobTitle-link" href="/job/Neckarsulm-Analyst-74172/1101/">Analyst Controlling (m/w/d)</a>
<a class="jobTitle-link" href="/job/Neckarsulm-Analyst-74172/1101/">Analyst Controlling (m/w/d)</a></td>
<td><span class="jobLocation">Neckarsulm, DE, 74172</span></td></tr>
<tr class="data-row"><td><a class="jobTitle-link" href="/job/Muenchen-Buyer/1102/">Einkäufer (m/w/d)</a></td>
<td><span class="jobLocation">München, DE</span></td></tr>
<tr class="data-row"><td><a href="/job/Heilbronn-Praktikum/1103/">Praktikum HR (m/w/d)</a></td>
<td><span class="jobLocation">Heilbronn, DE</span></td></tr></table>
<a href="/content/Datenschutz/">Datenschutz</a></body></html>"""

SF_JOB = """<html><body><h1>Analyst Controlling (m/w/d)</h1>
<span itemprop="jobLocation">Neckarsulm, DE</span><meta itemprop="datePosted" content="2026-12-18">
<span itemprop="description"><p>Sie erstellen Berichte.</p><p>Vollzeit</p></span><footer>Impressum</footer></body></html>"""


def test_successfactors_reads_the_search_page_by_town_and_each_job_page():
    host = "jobs.muster.de"
    fetch = FakeFetch(gets={f"https://{host}/search/": SF_PAGE, f"https://{host}/job/Neckarsulm-Analyst": SF_JOB})
    adapter = adapter_for_url(source("successfactors", host, host))
    stubs = list(adapter.iter_listing("", fetch, None))
    assert [stub.title for stub in stubs] == ["Analyst Controlling (m/w/d)", "Praktikum HR (m/w/d)"]
    query = parse_qs(urlsplit(fetch.calls[0][1]).query, keep_blank_values=True)
    assert query["locationsearch"] == ["Heilbronn"] and query["startrow"] == ["0"]
    assert len([call for call in fetch.calls if "/search/" in call[1]]) == 1
    ad = adapter.load_detail(stubs[0], fetch)
    assert "Sie erstellen Berichte." in ad.full_text and "Impressum" not in ad.full_text
    assert ad.posted_date == "2026-12-18" and ad.location == "Neckarsulm, DE"


def test_a_successfactors_page_without_job_links_says_so():
    fetch = FakeFetch(gets={"https://jobs.muster.de/search/": "<html><script></script></html>"})
    adapter = adapter_for_url(source("successfactors", "jobs.muster.de", "jobs.muster.de"))
    assert list(adapter.iter_listing("", fetch, None)) == []
    assert "no job links" in adapter.last_note


PERSONIO = """<?xml version="1.0" encoding="UTF-8"?><workzag-jobs>
<position><id>11</id><office>Heilbronn</office><name>Werkstudent Marketing (m/w/d)</name>
<employmentType>permanent</employmentType><schedule>part-time</schedule><createdAt>2026-12-01T10:00:00+00:00</createdAt>
<jobDescriptions><jobDescription><name>Deine Aufgaben</name><value><![CDATA[<p>Kampagnen planen</p>]]></value></jobDescription></jobDescriptions></position>
<position><id>12</id><office>Berlin</office><name>Office Manager (m/w/d)</name><employmentType>permanent</employmentType>
<schedule>full-time</schedule><createdAt>2026-12-02T10:00:00+00:00</createdAt></position>
</workzag-jobs>"""


def test_personio_reads_the_public_feed_and_keeps_jobs_within_the_distance():
    fetch = FakeFetch(gets={"https://muster.jobs.personio.de/xml": PERSONIO})
    adapter = adapter_for_url(source("personio", "muster", "muster.jobs.personio.de", towns=()))
    stubs = list(adapter.iter_listing("", fetch, None))
    assert [stub.url for stub in stubs] == ["https://muster.jobs.personio.de/job/11?language=de"]
    ad = adapter.load_detail(stubs[0], fetch)
    assert "Deine Aufgaben" in ad.full_text and "Kampagnen planen" in ad.full_text
    assert ad.employment_type == "Werkstudent" and ad.posted_date == "2026-12-01"


def test_a_workday_source_without_its_host_is_refused():
    with pytest.raises(ValueError):
        adapter_for_url(company_source_url(CompanySpec("X", "workday", "x/Site")))


def test_the_shared_list_has_a_reader_and_a_host_for_every_searched_employer():
    rows = employers()
    assert len(rows) >= 150
    assert {row.status for row in rows} <= {"searched", "own career page", "not readable yet", "no list found"}
    for row in searched():
        assert row.reader and row.token and row.portal_url.startswith("https://")
        if row.reader in {"workday", "successfactors"}:
            assert row.host
        adapter_for_url(employer_sources(NEAR, [row])[0])  # every row makes a valid source


def test_employer_sources_ask_the_head_office_only_when_it_is_within_the_distance():
    near = Employer("Nahfirma", "", "", "Neckarsulm", "searched", "successfactors", "jobs.nah.de", "jobs.nah.de", "https://jobs.nah.de/", "")
    far = Employer("Fernfirma", "", "", "Hamburg", "searched", "successfactors", "jobs.fern.de", "jobs.fern.de", "https://jobs.fern.de/", "")
    sources = employer_sources(NEAR, [near, far])
    towns = [parse_qs(urlsplit(url).query)["towns"][0] for url in sources]
    assert towns == ["Heilbronn|Neckarsulm", "Heilbronn"]
    everywhere = employer_sources((), [near])
    assert len(everywhere) == 1 and "near=" not in everywhere[0] and "towns=" not in everywhere[0]


def test_the_profile_adds_the_employer_portals_only_when_asked():
    base = {"places": [{"town": "Heilbronn", "radius_km": 25}], "families": [{"name": "Daten", "titles": ["Data Analyst"]}]}
    assert not any(url.startswith("company-ats:") for url in Profile.from_dict(base).career_sources())
    with_portals = Profile.from_dict(base | {"employer_portals": True}).career_sources()
    from jobfilter.employers import local_pages
    assert len(with_portals) == len(searched()) + len(local_pages((("Heilbronn", 25),)))
    assert any(url.startswith("career-page:") for url in with_portals)
