import base64
import io
import json
import threading
import urllib.error
import urllib.request
import zipfile

from pathlib import Path

import pytest

from jobfilter.adapters.base import JobAd
from jobfilter.config import Config
from jobfilter.export import ScoredJob, write_outputs
from jobfilter.jobwords import read_job
from jobfilter.profile import Profile
from jobfilter.scoring import score_text
from jobfilter.setup_server import make_server
from jobfilter.suggest import UnreadableCV, read_cv, suggest

CV = """Lebenslauf
Data Analyst, Beispiel GmbH
Auswertungen mit Python, SQL und Power BI. Aufbau von Dashboards fuer den Vertrieb und Marktforschung.
Business Intelligence Analyst, Muster AG
Berichte in Tableau und Excel, Praesentation der Ergebnisse vor der Geschaeftsleitung."""


def docx(text):
    body = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in text.splitlines())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                         f'2006/main"><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


@pytest.fixture
def page(tmp_path):
    config = Config.load(tmp_path / "config.yaml", search_path=tmp_path / "my_search.yaml", output_dir=tmp_path / "out")
    server, app, address = make_server(config, tmp_path / "config.yaml")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = address.split("/?")[0]

    def call(name, data=None, key=app.key, host=None):
        headers = {"Content-Type": "application/json", "X-Key": key, **({"Host": host} if host else {})}
        request = urllib.request.Request(f"{base}/api/{name}", json.dumps(data or {}).encode(), headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    yield call, address, tmp_path
    server.shutdown()
    server.server_close()


PROFILE = {"contact_email": "me@example.org", "places": [{"town": "Ulm", "radius_km": 25}],
           "families": [{"name": "Data", "titles": ["Data Analyst"]}]}


def test_page_saves_a_profile_that_can_be_loaded(page):
    call, address, folder = page
    assert b"German Job Filter" in urllib.request.urlopen(address).read()
    status, answer = call("save", {"profile": PROFILE})
    assert status == 200 and answer["searches"] == 2 and answer["unknown_towns"] == []
    assert Profile.load(folder / "my_search.yaml").home == "Ulm"
    assert call("state")[1]["profile"]["families"][0]["name"] == "Data"


def test_page_explains_mistakes_and_does_not_save_them(page):
    call, _, folder = page
    status, answer = call("save", {"profile": PROFILE | {"families": []}})
    assert status == 400 and "CV family" in answer["error"]
    status, answer = call("save", {"profile": PROFILE | {"contact_email": "nobody"}})
    assert status == 400 and "e-mail" in answer["error"]
    assert not (folder / "my_search.yaml").exists()
    assert call("start")[0] == 400


def test_page_reads_a_cv(page):
    call = page[0]
    answer = call("cv", {"name": "cv.docx", "content": base64.b64encode(docx(CV)).decode()})[1]
    assert "Data Analyst" in answer["titles"] and {"Python", "SQL", "Power BI"} <= set(answer["tools"])


def test_only_the_page_itself_can_use_the_server(page):
    call, address, _ = page
    assert call("state", key="wrong")[0] == 403
    assert call("state", host="evil.example")[0] == 403
    assert call("key")[0] == 403
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(address.split("?")[0])


@pytest.mark.parametrize("name, data", [("cv.docx", b"not a zip"), ("cv.pdf", b"%PDF broken"), ("cv.odt", b"x"),
                                        ("cv.txt", b"too short")])
def test_unreadable_files_are_explained(name, data):
    with pytest.raises(UnreadableCV):
        read_cv(name, data)


def test_suggestions_come_from_the_cv_only():
    found = suggest(CV)
    assert "Marktforschung" in found["terms"] or "market research" in found["terms"]
    assert "R" not in found["tools"] and "Java" not in found["tools"]


def test_the_example_in_start_here_is_a_valid_answer(page):
    call = page[0]
    guide = call("guide")[1]["text"]
    root = Path(__file__).parents[1]
    full = (root / "START_HERE.md").read_text(encoding="utf-8")
    assert full == (root / "jobfilter/data/START_HERE.md").read_text(encoding="utf-8")
    assert guide.endswith(full[full.index("# Instructions for the assistant"):])
    status, answer = call("read_answer", {"text": f"Here is your profile:\n{guide}\nGood luck!"})
    assert status == 200 and answer["profile"]["families"][0]["name"] == "Data analysis"
    without_fence = guide[guide.index("places:\n"):guide.index("```\n\nAllowed")]
    assert call("read_answer", {"text": without_fence})[1] == answer


def test_an_incomplete_answer_is_explained(page):
    call = page[0]
    assert "whole block" in call("read_answer", {"text": "I made three families for you."})[1]["error"]
    assert "Copy the whole block again" in call("read_answer", {"text": "places: [\nfamilies: {"})[1]["error"]


def test_page_lists_the_jobs_by_family_with_what_they_ask(page):
    call, _, folder = page
    assert call("results")[1]["families"] == {}
    profile = Profile.from_dict(PROFILE)
    keywords = profile.dictionary()
    text = "Ihr Profil\n- Sehr gute Kenntnisse in Tableau und SQL\n- Erfahrung mit Python"
    jobs = []
    for number, title in enumerate(["Data Analyst", "Data Analyst Vertrieb", "Kranfahrer"]):
        ad = JobAd(f"https://example.org/{number}", title, "Firma", "Ulm", full_text=text, employment_type="Vollzeit")
        jobs.append(ScoredJob(ad, "test", score_text(title, text, keywords, employment_type="Vollzeit"),
                              read_job(text, title, "Firma", keywords)))
    write_outputs(jobs, folder / "out", keywords=keywords, home="Ulm")
    families = call("results")[1]["families"]
    assert list(families) == ["B01 Data"] and families["B01 Data"]["total"] == 2
    job = families["B01 Data"]["jobs"][0]
    assert job["list"] == "PRIORITY" and "Tableau" in job["must_have"] and job["distance_km"] == 0
    assert {"keyword": "Tableau", "jobs": 2} in families["B01 Data"]["asked"]


def test_the_prompt_carries_the_choice_the_job_names_and_the_present_profile(page):
    call = page[0]
    first = call("guide", {"job_names": "Controller\nBI Analyst"})[1]["text"]
    assert "I want: CV families\nJob names I have in mind: Controller, BI Analyst" in first
    assert "present profile" not in first.split("---")[0]
    update = call("guide", {"one_cv": True, "profile": PROFILE})[1]["text"]
    assert "I want: one CV" in update and "Data Analyst" in update.split("---")[0]
    assert "me@example.org" not in update


def test_the_last_profile_in_a_pasted_chat_counts():
    one = "```yaml\nfamilies:\n- {name: Old, titles: [Koch]}\n```\n"
    assert Profile.from_answer(one + "Corrected:\n" + one.replace("Old", "New")).families[0].name == "New"


def test_one_cv_becomes_one_family_without_an_assistant(page):
    call = page[0]
    data = {"name": "cv.docx", "content": base64.b64encode(docx(CV)).decode(), "job_names": "Controller"}
    status, answer = call("one_cv", data | {"settings": PROFILE})
    assert status == 200 and len(answer["profile"]["families"]) == 1
    assert answer["profile"]["families"][0]["titles"][:2] == ["Controller", "Data Analyst"]
    assert answer["profile"]["places"] == PROFILE["places"] and "SQL" in answer["profile"]["tools"]
    plain = "Ich habe viele Jahre in einem kleinen Betrieb gearbeitet und dort alles gemacht, was jeden Tag so anfiel und noch mehr."
    status, answer = call("one_cv", {"name": "cv.txt", "content": base64.b64encode(plain.encode()).decode()})
    assert status == 400 and "job names" in answer["error"]


def test_new_job_names_go_to_the_family_they_fit(page):
    call = page[0]
    two = PROFILE | {"families": [{"name": "Data analysis", "titles": ["Data Analyst"], "key_terms": ["Reporting", "Datenanalyse"]},
                                  {"name": "Marketing", "titles": ["Online Marketing Manager"], "key_terms": ["Kampagnen"]}]}
    answer = call("job_names", {"profile": two, "job_names": "Reporting Analyst (m/w/d), Marketing Referent, Data Analyst, Koch"})[1]
    assert answer["placed"] == {"Reporting Analyst": "Data analysis", "Marketing Referent": "Marketing", "Koch": ""}
    assert answer["profile"]["families"][0]["titles"] == ["Data Analyst", "Reporting Analyst"]
    new = call("job_names", {"profile": two, "job_names": "Koch", "family": "Koch"})[1]["profile"]["families"]
    assert new[-1] == {"name": "Koch", "titles": ["Koch"], "key_terms": [], "supporting_terms": []}
    assert call("job_names", {"profile": PROFILE, "job_names": "Koch"})[1]["placed"] == {"Koch": "Data"}


def _found_jobs(folder):
    profile = Profile.from_dict(PROFILE)
    keywords = profile.dictionary()
    text = "Ihr Profil\n- Sehr gute Kenntnisse in Tableau und SQL\n- Erfahrung mit Python"
    jobs = []
    for number, title in enumerate(["Data Analyst", "Data Analyst Vertrieb"]):
        ad = JobAd(f"https://example.org/{number}", title, "Firma", "Ulm", full_text=text, employment_type="Vollzeit")
        jobs.append(ScoredJob(ad, "test", score_text(title, text, keywords, employment_type="Vollzeit"),
                              read_job(text, title, "Firma", keywords)))
    write_outputs(jobs, folder / "out", keywords=keywords, home="Ulm")
    return text


def test_a_job_marked_applied_or_not_wanted_is_saved_with_its_details_and_leaves_the_list(page):
    from openpyxl import load_workbook
    from jobfilter.applied import COLUMNS
    call, _, folder = page
    text = _found_jobs(folder)
    assert call("mark", {"url": "https://example.org/0", "status": "applied"})[0] == 200
    assert call("mark", {"url": "https://example.org/1", "status": "skipped"})[0] == 200
    result = call("results")[1]
    assert result["families"] == {} and result["decided"] == 2
    sheet = load_workbook(folder / "out" / "my_applications.xlsx")["Jobs"]
    rows = [dict(zip(COLUMNS, row)) for row in sheet.iter_rows(min_row=2, values_only=True)]
    applied, skipped = rows
    assert applied["Job title"] == "Data Analyst" and " ".join(applied["Job description"].split()) == " ".join(text.split())
    assert applied["Proposed CV"] == "B01 Data" and applied["Has a CV family"] == "yes"
    assert applied["Status"] == "Applied" and applied["Date applied"] and applied["Date found"]
    assert skipped["Status"] == "Not wanted" and not skipped["Date applied"]
    # Marked again: the same row changes, no second row.
    assert call("mark", {"url": "https://example.org/1", "status": "applied"})[0] == 200
    sheet = load_workbook(folder / "out" / "my_applications.xlsx")["Jobs"]
    assert sheet.max_row == 3 and sheet.cell(3, COLUMNS.index("Status") + 1).value == "Applied"


def test_a_job_not_in_the_lists_or_an_unknown_choice_is_refused(page):
    call, _, folder = page
    _found_jobs(folder)
    assert call("mark", {"url": "https://example.org/9", "status": "applied"})[0] == 400
    assert call("mark", {"url": "https://example.org/0", "status": "maybe"})[0] == 400


def test_quit_closes_the_app_like_ctrl_c(tmp_path):
    config = Config.load(tmp_path / "config.yaml", search_path=tmp_path / "my_search.yaml", output_dir=tmp_path / "out")
    server, app, address = make_server(config, tmp_path / "config.yaml")
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    request = urllib.request.Request(address.split("/?")[0] + "/api/quit", b"{}",
                                     {"Content-Type": "application/json", "X-Key": app.key})
    with urllib.request.urlopen(request) as response:
        assert json.load(response) == {"quit": True}
    worker.join(5)
    assert not worker.is_alive()
    server.server_close()
