"""Keywords of a job ad, found locally (jobfilter/adreader)."""
from __future__ import annotations

import pytest

pytest.importorskip("simplemma")

from jobfilter.adreader import esco, keywords  # noqa: E402

GERMAN_AD = """Junior Data Analyst (m/w/d) Einkauf
Über uns
Die Beispiel Werkzeug GmbH fertigt seit 1960 Präzisionswerkzeuge. Wir sind 300 Kolleg:innen.

Deine Aufgaben
- Aufbau von Dashboards in Power BI für Einkauf und Geschäftsführung
- Analyse der Lieferanten- und Materialdaten sowie Pflege der Stammdaten in SAP S/4HANA
- Du erstellst Prognosen für den Materialbedarf

Dein Profil
- Abgeschlossenes Studium der Wirtschaftsinformatik oder Statistik
- Mindestens 2 Jahre Berufserfahrung in der Datenanalyse
- Sehr gute SQL-Kenntnisse sind zwingend
- Erfahrung mit Python oder R
- Kenntnisse in Tableau sind von Vorteil
- Keine ABAP-Kenntnisse erforderlich
- Sehr gute Deutschkenntnisse (C1) und gute Englischkenntnisse

Wir bieten
30 Tage Urlaub, JobRad, Kantine, betriebliche Altersvorsorge, Urban Sports Club.

Bewerbung bitte über unser Portal. Wir freuen uns über Bewerbungen von Menschen mit Schwerbehinderung.
"""

ENGLISH_AD = """Operations Engineer (f/m/d)
About us
Fictional Rail Services operates 200 trains in Saxony.

What you'll do
- Build and maintain monitoring dashboards in Grafana
- Write SQL against our PostgreSQL database and improve data quality
- Run root cause analyses together with Engineering and Support

What you bring
- 3+ years of experience in operations or site reliability engineering
- Advanced SQL skills are a must
- Experience with Kubernetes or OpenShift
- Terraform is a plus
- We do NOT expect you to know Kotlin
- Fluent English; German is a plus

What we offer
30 days of vacation, company pension, Deutschlandticket and a learning budget.
"""


def terms(result) -> dict[str, keywords.Keyword]:
    return {item.canonical: item for item in result.keywords}


def test_german_sections_cues_and_negation():
    result = keywords.extract(GERMAN_AD, "Junior Data Analyst (m/w/d) Einkauf", "Beispiel Werkzeug GmbH")
    found = terms(result)
    assert result.language == "de" and result.structure == "sections"
    assert {"Power BI", "SQL", "Python", "R", "SAP S/4HANA", "Datenanalyse", "Dashboards", "Stammdaten"} <= set(found)
    assert found["SQL"].priority == "must" and found["SQL"].knockout
    assert found["Tableau"].priority == "nice"
    assert found["Dashboards"].priority == "task"
    # Benefits, legal text, the employer, title words, generic words and a negated tool are never keywords.
    lowered = {fold.casefold() for fold in found}
    for word in ("jobrad", "kantine", "urlaub", "abap", "analyst", "junior", "werkzeug", "bewerbung", "kenntnisse",
                 "erfahrung", "urban sports club"):
        assert word not in lowered, word
    # The ellipsis "Lieferanten- und Materialdaten" gives both compounds.
    assert {"Lieferantendaten", "Materialdaten"} <= set(found)
    assert "Geschäftsführung" not in found   # a department after "für" is context


def test_alternatives_form_one_group():
    result = keywords.extract(GERMAN_AD, "Data Analyst", "")
    found = terms(result)
    assert found["Python"].group and found["Python"].group == found["R"].group
    assert not found["SQL"].group


def test_languages_degree_and_years():
    result = keywords.extract(GERMAN_AD, "", "")
    languages = {entry["code"]: entry for entry in result.languages}
    assert languages["de"]["level"] == "C1" and languages["en"]["level"] == "B2"
    assert result.degree["level"] == "bachelor" and result.years == 2
    english = keywords.extract(ENGLISH_AD, "Operations Engineer", "")
    languages = {entry["code"]: entry for entry in english.languages}
    assert languages["en"]["level"] == "C1" and languages["de"]["priority"] == "nice"
    assert english.years == 3


def test_english_phrases_tools_and_negation():
    result = keywords.extract(ENGLISH_AD, "Operations Engineer (f/m/d)", "Fictional Rail Services")
    found = terms(result)
    assert result.language == "en"
    assert {"Grafana", "SQL", "PostgreSQL", "Kubernetes", "OpenShift", "Terraform"} <= set(found)
    assert "data quality" in found and "root cause analysis" in {key.casefold() for key in found}
    assert "site reliability engineering" in found
    assert found["Terraform"].priority == "nice" and found["SQL"].priority == "must"
    assert found["Kubernetes"].group == found["OpenShift"].group != ""
    lowered = {key.casefold() for key in found}
    for word in ("kotlin", "engineer", "vacation", "pension", "deutschlandticket", "engineering", "support", "trains"):
        assert word not in lowered, word


def test_gendered_titles_and_endings_are_normalised():
    assert keywords.strip_gender("Werkstudent:in Content (w/m/d)") == "Werkstudent Content"
    assert keywords.ungender("Ansprechpartner/in für Kaufmann/-frau") == "Ansprechpartner für Kaufmann"


def test_an_ad_on_one_line_is_read_too():
    flat = " ".join(GERMAN_AD.split())
    result = keywords.extract(flat, "Data Analyst", "")
    found = terms(result)
    assert {"Power BI", "SQL", "Python", "Datenanalyse"} <= set(found)
    assert "JobRad" not in found and "Kantine" not in found


def test_at_most_forty_keywords_strongest_first():
    lines = "\n".join(f"- Erfahrung mit Werkzeug{index}system" for index in range(60))
    ad = f"Deine Aufgaben\n- Pflege von Dashboards\nDein Profil\n{lines}\n- Sehr gute SQL-Kenntnisse\n"
    result = keywords.extract(ad, "", "")
    assert len(result.keywords) <= keywords.MAX_KEYWORDS and result.dropped > 0
    weights = [item.weight for item in result.keywords]
    assert weights == sorted(weights, reverse=True)


def test_keywords_carry_kind_concept_and_where():
    result = keywords.extract(GERMAN_AD, "", "")
    found = terms(result)
    assert found["SQL"].kind == "tool" and found["SQL"].concept.startswith("tool:")
    assert found["Datenanalyse"].concept.startswith("g:")
    assert "SQL" in found["SQL"].where
    assert found["Dashboards"].forms and found["Dashboards"].sections == ["tasks"]


def test_extra_tools_of_the_person_are_known():
    ad = "Dein Profil\n- Erfahrung mit Fictionaltool Pro ist ein Muss\n"
    result = keywords.extract(ad, "", "", tools=["Fictionaltool Pro"])
    assert "Fictionaltool Pro" in terms(result)


def test_glossary_keeps_different_products_apart():
    table = keywords.glossary()
    assert table.by_key[keywords._alias_key("MS Excel")] == table.by_key[keywords._alias_key("Microsoft Excel")]
    assert table.by_key[keywords._alias_key("Tableau")] != table.by_key[keywords._alias_key("Power BI")]
    assert table.exact["R"] == "tool:r" and "r" not in table.by_key


def _write_esco(folder: Path) -> tuple[Path, Path]:
    header = ["conceptType", "conceptUri", "skillType", "reuseLevel", "preferredLabel", "altLabels", "hiddenLabels",
              "status", "modifiedDate", "scopeNote", "definition", "inScheme", "description"]
    rows = {
        "de": [("http://data.europa.eu/esco/skill/aaa-1", "skill/competence", "sector-specific",
                "Fischtreppen warten", "Fischpassagen instand halten\nFischtreppen pflegen"),
               ("http://data.europa.eu/esco/skill/bbb-2", "knowledge", "cross-sector", "Hydroakustik", "")],
        "en": [("http://data.europa.eu/esco/skill/aaa-1", "skill/competence", "sector-specific",
                "maintain fish ladders", "service fish passes"),
               ("http://data.europa.eu/esco/skill/bbb-2", "knowledge", "cross-sector", "hydroacoustics", "")],
    }
    paths = []
    for language, items in rows.items():
        path = folder / f"skills_{language}.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            for uri, kind, reuse, label, alt in items:
                writer.writerow(["KnowledgeSkillCompetence", uri, kind, reuse, label, alt, "", "released", "", "", "",
                                 "", ""])
        paths.append(path)
    return paths[0], paths[1]


def test_without_the_esco_table_the_glossary_is_enough(monkeypatch):
    monkeypatch.setattr(esco, "table", lambda: None)
    assert esco.table() is None
    assert terms(keywords.extract(GERMAN_AD, "", ""))


def test_reading_never_uses_the_network(monkeypatch):
    import socket

    def refuse(*_, **__):
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", refuse)
    assert keywords.extract(GERMAN_AD, "Junior Data Analyst (m/w/d)").keywords
