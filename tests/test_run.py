"""A whole search, from the profile to the Excel lists, against a made-up job site."""
import csv
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from openpyxl import load_workbook

import jobfilter.runner as runner
from jobfilter.__main__ import main
from jobfilter.adapters.imported_csv import imported_csv_source_url
from jobfilter.config import Config
from jobfilter.fetch import FetchResult
from jobfilter.profile import Profile

PROFILE = Profile.from_dict({
    "contact_email": "me@example.org", "places": [{"town": "Stuttgart", "radius_km": 25}],
    "families": [{"name": "Data", "titles": ["Data Analyst"]}, {"name": "Pflege", "titles": ["Pflegefachkraft"]}]})
DETAIL = (Path(__file__).parent / "fixtures/arbeitsagentur_detail_1.html").read_text(encoding="utf-8")


class Site:
    """Three ads per search. Titles repeat the search words; every ad sits in Munich."""

    stop_after = None
    details: list[str] = []

    def __init__(self, config):
        self.config = config

    def get(self, url, **_):
        if "rest.arbeitsagentur.de" in url:
            query = parse_qs(urlsplit(url).query)
            word = query["was"][0]
            ads = [{"referenznummer": f"{word.replace(' ', '')}-{i}", "stellenangebotsTitel": f"{word} {i}", "firma": f"Firma {i}",
                    "stellenlokationen": [{"adresse": {"ort": "München"}}]} for i in range(3)] if query["page"] == ["1"] else []
            return FetchResult(url, json.dumps({"ergebnisliste": ads, "maxErgebnisse": 3, "page": 1, "size": 25}), 200, "application/json")
        Site.details.append(url)
        if self.stop_after and len(Site.details) > self.stop_after:
            raise KeyboardInterrupt
        return FetchResult(url, DETAIL, 200, "text/html")


@pytest.fixture
def config(tmp_path, monkeypatch):
    Site.details, Site.stop_after = [], None
    monkeypatch.setattr(runner, "Fetcher", Site)
    monkeypatch.setattr(runner.time, "sleep", lambda _: None)
    return Config.load(tmp_path / "config.yaml", output_dir=tmp_path / "out", database_path=tmp_path / "seen.sqlite")


def search(config, profile=PROFILE, **options):
    found = profile.searches()
    return runner.run([url for _, url in found], config, keywords=profile.dictionary(),
                      groups={url: code for code, url in found}, home=profile.home, **options)


def rows(config, name="jobs_vollzeit.xlsx"):
    book = load_workbook(config.output_dir / name)
    return [dict(zip([cell.value for cell in sheet[1]], [cell.value for cell in row])) | {"sheet": sheet.title}
            for sheet in book for row in sheet.iter_rows(min_row=2)]


def test_a_limit_is_shared_between_the_families(config):
    search(config, max_ads=4)
    assert sum("Data" in url or "Daten" in url for url in Site.details) == 2
    assert len(Site.details) == 4 and len({url.rsplit("-", 1)[0] for url in Site.details}) == 4  # four different job titles


def test_the_second_run_continues_where_the_first_stopped(config):
    search(config, max_ads=2)
    first = list(Site.details)
    search(config, max_ads=2)
    assert len(Site.details) == 4 and len(set(Site.details)) == 4 and Site.details[:2] == first


def test_stopping_keeps_the_jobs_read_so_far(config):
    Site.stop_after = 3
    with pytest.raises(KeyboardInterrupt):
        search(config)
    found = rows(config) + rows(config, "jobs_other.xlsx")
    assert found


def test_csv_jobs_are_scored_measured_from_home_and_never_run_as_formulas(config, tmp_path):
    path = tmp_path / "jobs.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["title", "company", "location", "description", "url"])
        writer.writerow(["Data Analyst", "=HYPERLINK(\"http://x\")", "München", "Reporting", "https://example.org/1"])
        writer.writerow(["Maurer", "Bau GmbH", "Stuttgart", "Mauern", "https://example.org/2"])
    runner.run([imported_csv_source_url(path)], config, keywords=PROFILE.dictionary(), home=PROFILE.home)
    found = {row["title"]: row for row in rows(config)}
    assert found["Data Analyst"]["sheet"] == "PRIORITY" and 180 < found["Data Analyst"]["distance_km"] < 230
    assert found["Data Analyst"]["employer"].startswith("'=")
    assert found["Maurer"]["sheet"] == "REVIEW"
    # New families: the saved jobs are sorted again without reading them again.
    mason = Profile.from_dict({"families": [{"name": "Bau", "titles": ["Maurer"]}], "uncertain": "drop"})
    path.write_text("title\n", encoding="utf-8")
    runner.run([imported_csv_source_url(path)], config, keywords=mason.dictionary())
    found = {row["title"]: row["sheet"] for row in rows(config)}
    assert found == {"Maurer": "PRIORITY", "Data Analyst": "DROPPED"}


def test_commands_explain_what_is_missing(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["run"]) == 2
    assert "jobfilter setup" in capsys.readouterr().err
    PROFILE.save(tmp_path / "my_search.yaml")
    assert main(["check"]) == 0
    assert "2 CV families" in capsys.readouterr().out


def test_a_search_that_reaches_nothing_is_reported_as_a_failure(config, monkeypatch):
    def offline(self, url, **_):
        raise runner.FetchError("offline")
    monkeypatch.setattr(Site, "get", offline)
    with pytest.raises(runner.FetchError, match="None of the searches"):
        search(config)
    assert not (config.output_dir / "jobs_vollzeit.xlsx").exists()
