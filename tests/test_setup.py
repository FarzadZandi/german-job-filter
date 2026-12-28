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
    assert call("results")[1] == {"families": {}}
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


def test_a_job_can_be_taken_off_the_list_and_put_back(page):
    call, _, folder = page
    assert call("save", {"profile": PROFILE})[0] == 200
    profile = Profile.from_dict(PROFILE)
    keywords = profile.dictionary()
    text = "Ihr Profil\n- Sehr gute Kenntnisse in Tableau und SQL\n- Erfahrung mit Python"
    jobs = []
    for number, title in enumerate(["Data Analyst", "Data Analyst Vertrieb"]):
        ad = JobAd(f"https://example.org/{number}", title, "Firma", "Ulm", full_text=text, employment_type="Vollzeit")
        jobs.append(ScoredJob(ad, "test", score_text(title, text, keywords, employment_type="Vollzeit"),
                              read_job(text, title, "Firma", keywords)))
    write_outputs(jobs, folder / "out", keywords=keywords, home="Ulm")
    job = call("results")[1]["families"]["B01 Data"]["jobs"][0]
    assert call("remove_job", job | {"reason": "maybe"})[0] == 400
    status, answer = call("remove_job", job | {"reason": "applied"})
    assert status == 200 and answer["reason"] == "Applied" and answer["excel"] is True
    after = call("results")[1]
    assert after["removed"] == 1 and after["families"]["B01 Data"]["total"] == 1
    assert job["title"] not in [j["title"] for j in after["families"]["B01 Data"]["jobs"]]
    from openpyxl import load_workbook
    book = load_workbook(folder / "out" / "jobs_vollzeit.xlsx", read_only=True)
    removed = [row for row in book["REMOVED"].iter_rows(min_row=2, values_only=True)]
    book.close()
    assert len(removed) == 1 and any(str(value).startswith("REMOVED: Applied") for value in removed[0])
    assert call("restore_job", {"key": answer["key"]})[0] == 200
    back = call("results")[1]
    assert back["families"]["B01 Data"]["total"] == 2 and "removed" not in back


def test_the_close_button_stops_the_page_server(tmp_path):
    config = Config.load(tmp_path / "config.yaml", search_path=tmp_path / "my_search.yaml", output_dir=tmp_path / "out")
    server, app, address = make_server(config, tmp_path / "config.yaml")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    request = urllib.request.Request(address.split("/?")[0] + "/api/quit", b"{}", {"Content-Type": "application/json", "X-Key": app.key})
    with urllib.request.urlopen(request) as response:
        assert json.load(response) == {"closed": True}
    thread.join(timeout=5)
    assert not thread.is_alive()
    server.server_close()


def test_an_application_keeps_the_cv_the_date_and_the_status(page):
    call, _, folder = page
    assert call("save", {"profile": PROFILE})[0] == 200
    profile = Profile.from_dict(PROFILE)
    keywords = profile.dictionary()
    text = "Ihr Profil\n- Sehr gute Kenntnisse in Tableau und SQL"
    ad = JobAd("https://example.org/7", "Data Analyst", "Firma", "Ulm", full_text=text, employment_type="Vollzeit")
    write_outputs([ScoredJob(ad, "test", score_text("Data Analyst", text, keywords, employment_type="Vollzeit"),
                             read_job(text, "Data Analyst", "Firma", keywords))], folder / "out", keywords=keywords, home="Ulm")
    job = call("results")[1]["families"]["B01 Data"]["jobs"][0]
    assert call("remove_job", job | {"reason": "applied", "cv": "Data", "applied_on": "31.01.2027"})[0] == 400
    status, answer = call("remove_job", job | {"reason": "applied", "cv": "Data", "applied_on": "2027-01-31", "note": "Portal"})
    assert status == 200
    listed = call("applications")[1]
    assert listed["statuses"][0] == "Applied"
    application = listed["applications"][0]
    assert (application["cv"], application["applied_on"], application["status"], application["note"]) == ("Data", "2027-01-31", "Applied", "Portal")
    assert call("update_application", {"key": answer["key"], "status": "Maybe"})[0] == 400
    status, changed = call("update_application", {"key": answer["key"], "status": "Interview"})
    assert status == 200 and changed["application"]["status"] == "Interview"
    from openpyxl import load_workbook
    book = load_workbook(folder / "out" / "applications.xlsx", read_only=True)
    rows = list(book["JOBS"].iter_rows(values_only=True))
    book.close()
    from jobfilter.export import APPLICATION_COLUMNS
    row = dict(zip(APPLICATION_COLUMNS, rows[1]))
    assert rows[0] == APPLICATION_COLUMNS and (row["Status"], row["Applied on"], row["CV used"], row["Job title"]) == (
        "Interview", "2027-01-31", "Data", "Data Analyst")
    assert row["Proposed CV"] == "B01 Data" and row["Has a CV family"] == "yes" and row["Date found"]
    assert " ".join(row["Job description"].split()) == " ".join(text.split())
    assert call("restore_job", {"key": answer["key"]})[0] == 200
    assert call("applications")[1]["applications"] == []


def test_not_interested_is_not_an_application(page):
    call, _, folder = page
    from jobfilter.export import applications, remove_job
    remove_job(folder / "out", {"url": "https://example.org/9", "title": "Koch", "employer": "X", "location": "Ulm"}, "not_wanted")
    assert applications(folder / "out") == [] and call("applications")[1]["applications"] == []


def test_a_job_not_wanted_is_in_the_excel_file_without_an_application_date(page):
    call, _, folder = page
    assert call("save", {"profile": PROFILE})[0] == 200
    profile = Profile.from_dict(PROFILE)
    keywords = profile.dictionary()
    text = "Ihr Profil\n- Sehr gute Kenntnisse in Tableau und SQL"
    ad = JobAd("https://example.org/8", "Data Analyst", "Firma", "Ulm", full_text=text, employment_type="Vollzeit")
    write_outputs([ScoredJob(ad, "test", score_text("Data Analyst", text, keywords, employment_type="Vollzeit"),
                             read_job(text, "Data Analyst", "Firma", keywords))], folder / "out", keywords=keywords, home="Ulm")
    job = call("results")[1]["families"]["B01 Data"]["jobs"][0]
    assert call("remove_job", job | {"reason": "not_wanted"})[0] == 200
    from openpyxl import load_workbook
    from jobfilter.export import APPLICATION_COLUMNS
    book = load_workbook(folder / "out" / "applications.xlsx", read_only=True)
    row = dict(zip(APPLICATION_COLUMNS, list(book["JOBS"].iter_rows(values_only=True))[1]))
    book.close()
    assert row["Status"] == "Not interested" and not row["Applied on"] and row["Proposed CV"] == "B01 Data"
    assert row["Job description"] and row["Date found"]


def test_the_app_window_falls_back_to_the_usual_browser_and_closes_the_app_when_closed(tmp_path, monkeypatch):
    import sys as _sys
    from jobfilter import setup_server
    opened, closed = [], []
    monkeypatch.setattr(setup_server.webbrowser, "open", opened.append)
    monkeypatch.setattr(setup_server, "_app_browser", lambda: "")
    setup_server.open_window("http://127.0.0.1:1/?key=k", tmp_path / "w")
    assert opened == ["http://127.0.0.1:1/?key=k"]
    # A window that stays open, then closes: the app closes with it.
    fake = tmp_path / "browser.py"
    fake.write_text("import time; time.sleep(0.3)")
    monkeypatch.setattr(setup_server, "_app_browser", lambda: _sys.executable)
    real_popen = setup_server.subprocess.Popen
    monkeypatch.setattr(setup_server.subprocess, "Popen", lambda args, **kw: real_popen([_sys.executable, str(fake)], **kw))
    monkeypatch.setattr(setup_server.time, "monotonic", iter([0.0, 10.0]).__next__)
    setup_server.open_window("http://127.0.0.1:1/?key=k", tmp_path / "w", on_close=lambda: closed.append(True))
    import time as _time
    for _ in range(50):
        if closed:
            break
        _time.sleep(0.05)
    assert closed == [True] and opened == ["http://127.0.0.1:1/?key=k"]


def test_the_app_closes_when_its_last_page_is_closed_but_not_on_a_reload(tmp_path):
    import time as _time
    from types import SimpleNamespace
    from jobfilter.config import Config
    from jobfilter.setup_server import SetupApp
    app = SetupApp(Config(contact_email="a@example.com", output_dir=tmp_path), tmp_path / "config.yaml")
    stopped = []
    app.server = SimpleNamespace(shutdown=lambda: stopped.append(True))
    app.page_opened()
    app.page_gone(wait=0.2)
    app.page_opened()  # a reload comes back in time
    _time.sleep(0.4)
    assert stopped == []
    app.page_gone(wait=0.2)
    _time.sleep(0.4)
    assert stopped == [True]
