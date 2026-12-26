from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from jobfilter.profile import Profile, ProfileError, clean_title, search_title
from jobfilter.scoring import MAX_FAMILIES, family_codes, load_keywords, rule_version, score_text

ROOT = Path(__file__).parents[1]
NURSE = Profile.load(ROOT / "examples/nurse.yaml")
TWO = Profile.load(ROOT / "examples/analyst_and_marketing.yaml")


def make(**changes):
    return Profile.from_dict({"families": [{"name": "Data", "titles": ["Data Analyst"]}], **changes})


def band(profile, title, text="", kind="Vollzeit"):
    return score_text(title, text, profile.dictionary(), employment_type=kind)


def test_a_title_alone_is_enough_for_priority_in_any_profession():
    for profile, title in ((NURSE, "Pflegefachkraft (m/w/d) Innere Medizin"), (TWO, "Junior Data Analyst (m/w/d)"),
                           (TWO, "SEO Manager:in"), (make(families=[{"name": "Kita", "titles": ["Erzieherin"]}]), "Erzieher (m/w/d)"),
                           (make(families=[{"name": "Büro", "titles": ["Bürokauffrau"]}]), "Bürokaufmann (m/w/d)")):
        assert band(profile, title).band == "PRIORITY", title


def test_each_ad_gets_the_right_family():
    assert band(TWO, "BI Analyst", "Dashboards und KPI Reporting").primary_cv_family == "B01 Data analysis"
    assert band(TWO, "Online Marketing Manager", "Google Ads").primary_cv_family == "B02 Online marketing"


def test_text_without_the_title_is_reviewed_and_unrelated_ads_follow_the_setting():
    assert band(NURSE, "Mitarbeiter Ambulanz", "Wundversorgung und Grundpflege").band == "REVIEW"
    assert band(make(uncertain="review"), "Kranfahrer").band == "REVIEW"
    dropped = band(make(uncertain="drop"), "Kranfahrer")
    assert (dropped.band, dropped.drop_stage) == ("DROP", "relevance_gate")


def test_only_the_chosen_kinds_of_jobs_pass():
    assert band(make(), "Werkstudent Data Analyst").drop_stage == "employment_gate"
    assert band(make(formats=["werkstudent"]), "Werkstudent Data Analyst", kind="Teilzeit").band == "PRIORITY"
    assert band(make(formats=["werkstudent"]), "Data Analyst").drop_stage == "employment_gate"
    assert band(make(), "Data Analyst in Teilzeit", kind="Teilzeit").drop_stage == "employment_gate"
    assert band(make(), "Data Analyst (Vollzeit/Teilzeit)", kind="Vollzeit;Teilzeit").band == "PRIORITY"
    assert band(make(), "Masterarbeit Data Analyst").drop_stage == "title_exclusion"
    assert band(make(formats=["abschlussarbeit"]), "Masterarbeit Data Analyst", kind="").band == "PRIORITY"
    trainer = make(families=[{"name": "HR", "titles": ["Ausbildungskoordinator"]}])
    assert band(trainer, "Ausbildungskoordinator (m/w/d)").band == "PRIORITY"


def test_german_level_decides_about_language_requirements():
    text = "Sie bringen sehr gute Deutschkenntnisse mit."
    assert band(make(german_level="B1"), "Data Analyst", text).band == "DE REQUIRED"
    assert band(make(german_level="B2"), "Data Analyst", text).band == "DE REQUIRED"
    assert band(make(german_level="C1"), "Data Analyst", text).band == "PRIORITY"
    assert not band(make(german_level="native"), "Data Analyst", text).penalties


def test_level_and_excluded_titles_and_leaders_who_want_to_lead():
    assert band(make(), "Senior Data Analyst").drop_stage == "seniority_gate"
    assert band(make(level="senior"), "Senior Data Analyst").band == "PRIORITY"
    assert band(make(level="senior"), "Teamleiter Data Analyst").drop_stage == "seniority_gate"
    assert band(make(level="lead"), "Teamleiter Data Analyst").band == "PRIORITY"
    assert band(NURSE, "Pflegedienstleitung (m/w/d)").band == "DROP"
    builder = make(families=[{"name": "Bau", "titles": ["Bauleiter"]}])
    assert band(builder, "Bauleiter Tiefbau").band == "PRIORITY"
    rail = make(families=[{"name": "Bahn", "titles": ["Fahrdienstleiter"]}])
    assert band(rail, "Fahrdienstleiter (m/w/d)").band == "PRIORITY"
    assert band(make(exclude_titles=["Kranfahrer"]), "Kranfahrer").drop_stage == "excluded_title_gate"


def test_company_introduction_does_not_give_a_family():
    text = "Über uns\nWir vermitteln Data Analyst und viele andere Berufe.\nIhre Aufgaben\nMauern und Verputzen"
    assert band(make(), "Maurer", text).primary_cv_family == ""


def test_searches_cover_titles_places_kinds_and_home_office():
    searches = TWO.searches()
    assert len(searches) == len({url for _, url in searches})
    queries = [(code, parse_qs(urlsplit(url).query)) for code, url in searches]
    assert {code for code, _ in queries} == {"B01", "B02"}
    assert {query["wo"][0] for _, query in queries if "wo" in query} == {"Stuttgart", "Berlin"}
    assert any(query["was"] == ["Werkstudent Data Analyst"] and query["arbeitszeit"] == ["tz"] for _, query in queries)
    assert any(query["was"] == ["Data Analyst"] and query["angebotsart"] == ["34"] for _, query in queries)
    assert any(query.get("homeoffice") == ["prozentual_0"] and "wo" not in query for _, query in queries)
    assert all(query["zeitarbeit"] == ["true"] for _, query in queries)
    assert "wo" not in parse_qs(urlsplit(make().searches()[0][1]).query)
    both = parse_qs(urlsplit(NURSE.searches()[0][1]).query)
    assert both["arbeitszeit"] == ["vz;tz"]


def test_titles_are_cleaned_for_search_and_comparison():
    assert search_title("Data Analyst (m/w/d)") == "Data Analyst"
    assert search_title("Manager:in Vertrieb") == "Manager Vertrieb"
    assert search_title("Controller/in") == "Controller"
    assert clean_title("Physiotherapeutin") == "physiotherapeut"
    assert clean_title("Berlin") == "berlin"


def test_saving_and_loading_gives_the_same_profile(tmp_path):
    TWO.save(tmp_path / "my_search.yaml")
    assert Profile.load(tmp_path / "my_search.yaml") == TWO


@pytest.mark.parametrize("raw, message", [
    ({}, "at least one CV family"),
    ({"families": [{"name": "", "titles": ["A"]}]}, "needs a name"),
    ({"families": [{"name": "X", "titles": ["(m/w/d)"]}]}, "at least one job title"),
    ({"families": [{"name": "X", "titles": ["A"]}] * 2}, "Two CV families"),
    ({"families": [{"name": f"F{i}", "titles": ["A"]} for i in range(MAX_FAMILIES + 1)]}, "At most"),
    ({"families": [{"name": "X", "titles": ["A"]}], "formats": ["nightshift"]}, "Unknown kind of job"),
    ({"families": [{"name": "X", "titles": ["A"]}], "places": [{"town": "Ulm", "radius_km": 33}]}, "distance"),
    ({"families": [{"name": "X", "titles": ["A"]}], "remote": "yes please"}, "true or false"),
    ({"families": [{"name": "X", "titles": ["A"]}], "colour": 1}, "Unknown settings"),
    ({"families": "Data"}, "list of entries"),
])
def test_mistakes_are_explained(raw, message):
    with pytest.raises(ProfileError, match=message):
        Profile.from_dict(raw)


def test_any_number_of_families_and_a_version_that_follows_the_terms():
    many = make(families=[{"name": f"F{i}", "titles": [f"Beruf{i}"]} for i in range(MAX_FAMILIES)])
    assert len(family_codes(many.dictionary())) == MAX_FAMILIES
    assert rule_version(NURSE.dictionary()) != rule_version(TWO.dictionary())
    assert rule_version(NURSE.dictionary()) == rule_version(NURSE.dictionary())
    assert len(load_keywords(ROOT / "examples/keywords_ten_families.json")["cv_families"]) == 10
