"""Career pages, links the person adds, and the checks after scoring. No network."""
import json

import pytest

import jobfilter.runner as runner
from jobfilter import checks
from jobfilter.__main__ import main
from jobfilter.adapters import adapter_for_url
from jobfilter.adapters.careerpage import CareerPageAdapter, career_source
from jobfilter.adapters.joblink import from_link, link_source
from jobfilter.fetch import FetchError, FetchResult
from jobfilter.profile import Profile, ProfileError
from jobfilter.scoring import score_text
from test_run import DETAIL, config, rows  # noqa: F401 - config is a fixture
from test_setup import PROFILE as SAVED, page  # noqa: F401

BASE = {"contact_email": "me@example.org", "places": [{"town": "Ulm"}],
        "families": [{"name": "Data", "titles": ["Data Analyst"], "key_terms": ["Reporting", "Dashboards"]}]}
AD = "Ihre Aufgaben\nAufbau von Dashboards und Reporting für den Einkauf in unserem Haus.\nIhr Profil\nErfahrung mit SQL und Excel."


def profile(**more):
    return Profile.from_dict(BASE | more)


class Web:
    pages: dict[str, str] = {}
    asked: list[str] = []

    def __init__(self, config=None):
        pass

    def get(self, url, **_):
        Web.asked.append(url)
        for part, text in Web.pages.items():
            if part in url:
                return FetchResult(url, text, 200, "text/html")
        raise FetchError(f"not found: {url}")


@pytest.fixture
def web(monkeypatch, config):  # noqa: F811
    Web.pages, Web.asked = {}, []
    monkeypatch.setattr(runner, "Fetcher", Web)
    return Web


def posting(title="Data Analyst (m/w/d)", employer="Muster AG", town="Ulm", text=AD):
    data = {"@type": "JobPosting", "title": title, "hiringOrganization": {"name": employer}, "employmentType": "FULL_TIME",
            "datePosted": "2026-12-01", "jobLocation": {"address": {"addressLocality": town}}, "description": text}
    return f'<script type="application/ld+json">{json.dumps(data)}</script><h1>x</h1>'


def listing(title="Data Analyst (m/w/d)", employer="Muster AG", town="Stuttgart"):
    return json.dumps({"ergebnisliste": [{"referenznummer": "10000-1-S", "stellenangebotsTitel": title, "firma": employer,
                                          "stellenlokationen": [{"adresse": {"ort": town}}]}], "maxErgebnisse": 1, "page": 1, "size": 25})


def test_a_career_page_is_read_and_scored(web, config):  # noqa: F811
    web.pages = {"/jobs/1-data": posting(), "/jobs/2-koch": posting("Koch", text="Sie kochen täglich frisch für unsere Gäste und planen die Speisekarte."),
                 "/karriere": '<a href="/jobs/1-data">Data Analyst (m/w/d)</a><a href="/jobs/2-koch">Koch in Vollzeit</a>'
                              '<a href="/datenschutz/job">Datenschutzhinweise</a><a href="https://other.example/jobs/3">Other site job</a>'}
    mine = profile(career_pages=["https://www.muster.example/karriere"], uncertain="drop")
    runner.run(mine.career_sources(), config, keywords=mine.dictionary(), home="Ulm")
    found = {row["title"]: row for row in rows(config)}
    assert set(found) == {"Data Analyst (m/w/d)", "Koch"}
    assert found["Data Analyst (m/w/d)"]["sheet"] == "PRIORITY" and found["Data Analyst (m/w/d)"]["distance_km"] == 0
    assert found["Koch"]["sheet"] == "DROPPED"


def test_a_page_built_with_javascript_is_named(web, config, capsys):  # noqa: F811
    web.pages = {"karriere": "<script></script>" * 4 + "<div id=app></div>"}
    runner.run(["career-page:https://a.example/karriere"], config, keywords=profile().dictionary())
    assert "Not read: https://a.example/karriere builds its list with JavaScript" in capsys.readouterr().out


@pytest.mark.parametrize("address, start", [
    ("https://boards.greenhouse.io/muster", "company-ats://greenhouse/muster"),
    ("https://job-boards.eu.greenhouse.io/muster/jobs/1", "company-ats://greenhouse/muster"),
    ("https://jobs.lever.co/muster", "company-ats://lever/muster"),
    ("https://jobs.ashbyhq.com/Muster%20AG", "company-ats://ashby/Muster%20AG"),
    ("https://careers.smartrecruiters.com/Muster", "company-ats://smartrecruiters/Muster"),
    ("https://www.arbeitsagentur.de/jobsuche/suche?was=x", "https://www.arbeitsagentur.de"),
    ("https://muster.example/jobs", "career-page:https://muster.example/jobs")])
def test_known_boards_are_read_by_their_feed(address, start):
    source = career_source(address, ("Ulm",))
    assert source.startswith(start) and adapter_for_url(source)


def test_career_pages_are_checked():
    with pytest.raises(ProfileError, match="full address"):
        profile(career_pages=["muster.example/jobs"])
    with pytest.raises(ProfileError, match="does not allow programs"):
        profile(career_pages=["https://www.linkedin.com/jobs/search"])


def test_plain_pages_give_title_hours_and_town():
    ad = CareerPageAdapter().parse_detail("<h1>Data Analyst</h1><main><p>Standort: Ulm</p><p>39 Stunden pro Woche</p></main>", "https://a.example/jobs/1")
    assert (ad.title, ad.location, ad.employment_type) == ("Data Analyst", "Ulm", "Vollzeit")


@pytest.mark.parametrize("url, title, found", [
    ("https://www.xing.com/jobs/stuttgart-data-analyst-12345678", "", ("data analyst", "stuttgart", "")),
    ("https://de.linkedin.com/jobs/view/data-analyst-at-muster-ag-412345", "", ("data analyst", "", "muster ag")),
    ("https://www.stepstone.de/stellenangebote--Data-Analyst-Stuttgart-Muster-AG--9876543-inline.html", "", ("Data Analyst", "Stuttgart", "Muster AG")),
    ("https://de.indeed.com/viewjob?jk=1", "Data Analyst bei Muster AG", ("Data Analyst", "", "Muster AG"))])
def test_board_links_tell_title_town_and_employer(url, title, found):
    assert from_link(url, title) == found


def test_a_board_link_is_never_opened_but_looked_up(web, config):  # noqa: F811
    web.pages = {"rest.arbeitsagentur.de": listing(), "jobdetail": DETAIL}
    source = link_source("https://www.xing.com/jobs/stuttgart-data-analyst-12345678")
    runner.run([source], config, keywords=profile().dictionary())
    assert web.asked and not any("xing" in url for url in web.asked)
    found = rows(config) + rows(config, "jobs_other.xlsx")
    assert len(found) == 1 and checks.ADDED in found[0]["other_flags"] and found[0]["sheet"] != "DROPPED"


def test_an_unknown_board_job_asks_for_the_text(web, config, capsys):  # noqa: F811
    web.pages = {"rest.arbeitsagentur.de": listing(town="Berlin")}
    runner.run([link_source("https://www.xing.com/jobs/stuttgart-data-analyst-12345678")], config, keywords=profile().dictionary())
    assert "Paste its text instead" in capsys.readouterr().out


def test_an_added_job_is_kept_even_when_it_does_not_fit(web, config):  # noqa: F811
    web.pages = {"/jobs/9": posting("Koch")}
    strict = profile(uncertain="drop").dictionary()
    for _ in range(2):  # adding it again is allowed
        runner.run([link_source("Koch | https://a.example/jobs/9")], config, keywords=strict)
    assert [row["sheet"] for row in rows(config)] == ["REVIEW"]
    changed = profile(uncertain="drop", tasks=["Kochen"]).dictionary()  # sorted again after a change: still kept
    web.pages["/jobs/8"] = posting("Data Analyst")
    runner.run([link_source("https://a.example/jobs/8")], config, keywords=changed)
    assert {row["title"]: row["sheet"] for row in rows(config)} == {"Koch": "REVIEW", "Data Analyst": "PRIORITY"}


def test_add_command_refuses_what_is_no_link(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    profile().save(tmp_path / "my_search.yaml")
    assert main(["add", "Data Analyst"]) == 2 and "not a link" in capsys.readouterr().err


def judged(title, employer, text, **settings):
    keywords = profile(**settings).dictionary()
    return checks.apply(score_text(title, text, keywords, employment_type="Vollzeit"), title, employer, text, keywords)


def test_employers_and_agencies_the_person_does_not_want():
    assert judged("Data Analyst", "Muster Bank AG", AD, skip_employers=["muster bank"]).band == "DROP"
    assert judged("Data Analyst", "Musterbankett AG", AD, skip_employers=["Muster"]).band == "PRIORITY"
    marked = judged("Data Analyst", "Beispiel Personaldienstleistungen", AD)
    assert marked.band == "PRIORITY" and checks.AGENCY in marked.other_flags
    assert judged("Data Analyst", "Beispiel Personaldienstleistungen", AD, hide_temp_agencies=True).band == "DROP"


def test_travel():
    much = AD + "\nReisetätigkeit ca. 60 %"
    assert judged("Data Analyst", "A", much).band == "PRIORITY"
    assert judged("Data Analyst", "A", much, no_travel=True).band == "REVIEW"
    assert judged("Data Analyst", "A", AD + "\nGelegentliche Dienstreisen", no_travel=True).band == "PRIORITY"
    assert judged("Data Analyst im Außendienst", "A", AD, no_travel=True).band == "DROP"
    assert judged("Data Analyst Innendienst mit Außendienst-Support", "A", AD, no_travel=True).band != "DROP"


def test_the_same_ad_under_another_town_is_marked():
    long = AD + " " + " ".join(f"wort{chr(97 + n)} satz{chr(97 + n)}" for n in range(20))
    make = lambda title, town, posted, text=long, employer="A": {"title": title, "location": town, "posted": posted,  # noqa: E731
                                                                 "full_text": text, "employer": employer, "_sheet": "REVIEW"}
    records = [make("Data Analyst", "Ulm", "2026-12-01"), make("BI Analyst", "Berlin", "05.12.2026"),
               make("Data Analyst", "Ulm", "2026-12-03", employer="B"), make("Data Analyst", "Ulm", "2026-12-02", text="Ganz andere Arbeit in der Küche.")]
    checks.mark_repeats(records)
    checks.mark_repeats(records)
    assert [record["other_flags"] for record in records] == ["SAME AD AS: BI Analyst, Berlin", "", "", ""]


def test_the_page_takes_a_pasted_ad(page):  # noqa: F811
    call = page[0]
    job = {"title": "Data Analyst", "employer": "Muster AG", "town": "Ulm", "text": AD}
    assert call("add_text", job)[0] == 400
    assert call("save", {"profile": SAVED})[0] == 200
    assert "Fill in" in call("add_text", job | {"text": ""})[1]["error"]
    assert "not a link" in call("add_links", {"links": "Data Analyst"})[1]["error"]
    assert call("add_text", job)[1] == {"family": "B01 Data", "list": "PRIORITY"}
    assert call("results")[1]["families"]["B01 Data"]["jobs"][0]["title"] == "Data Analyst"
