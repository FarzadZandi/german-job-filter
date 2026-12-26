"""ESCO skill labels in German and English for the keyword reader.

ESCO, the European Skills, Competences, Qualifications and Occupations classification, is published by the European
Commission under CC BY 4.0 (attribution and version in THIRD_PARTY_NOTICES.md). The app bundles only what the
keyword matcher needs: for each skill or knowledge concept its id, its kind and its preferred and alternative labels
in German and English, in one small compressed table built from the official CSV files
(``jobfilter/data/esco_skills.tsv.gz``). A German and an English label of one concept id are the same skill.

Without the table (not built yet) ``table()`` returns None and the extractor uses its own glossary only.
"""
from __future__ import annotations

import gzip
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

TABLE_PATH = Path(__file__).resolve().parent.parent / "data" / "esco_skills.tsv.gz"
HEADER = ("id", "kind", "de", "en", "de_alt", "en_alt")
# Labels that are too general to be a keyword of an ad on their own (they exist in ESCO as skills).
TOO_GENERAL = frozenset({"englisch", "deutsch", "english", "german", "kommunikation", "communication", "management",
                         "planung", "planning", "analyse", "analysis", "beratung", "verkauf", "sales", "führung",
                         "leadership", "teamarbeit", "teamwork", "organisation", "dokumentation", "documentation"})


@dataclass(frozen=True)
class Concept:
    id: str
    kind: str          # skill, knowledge, soft (ESCO "transversal" skills)
    de: str
    en: str

    def label(self, language: str) -> str:
        return (self.de if language == "de" else self.en) or self.en or self.de


class Table:
    def __init__(self, concepts: dict[str, Concept], labels: dict[str, dict[str, str]], version: str,
                 preferred: dict[str, dict[str, str]] | None = None) -> None:
        self.concepts = concepts
        self.labels = labels      # language -> label key -> concept id (preferred and alternative labels)
        self.preferred = preferred or labels   # language -> key of a preferred label -> concept id
        self.version = version

    def lookup(self, written: str, language: str = "de", *, preferred_only: bool = False) -> Concept | None:
        """The concept a term names. ``preferred_only``: by a preferred label only. The matcher uses that: ESCO's
        alternative labels are broad ("big data" and "data analysis" are alternative labels of "statistics"), and
        a keyword must never be backed by a fact of a looser concept ."""
        from .keywords import key
        if len(written) < 3:
            return None
        found = None
        table = self.preferred if preferred_only else self.labels
        plain = re.sub(r"[\s\-]+", "", unicodedata.normalize("NFC", written).casefold()
                       .translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})))
        for lang in ((language, "en" if language == "de" else "de")):
            written_key = key(written, lang)
            # The other language's base forms read a word of this language as one of theirs: the English "plant"
            # became the German "planen" and so the concept "plan" . In the other
            # language a word counts as written, or with an ending less ("dashboards" -> "dashboard").
            if lang != language and not (plain.startswith(written_key) or written_key.startswith(plain)):
                continue
            concept_id = table.get(lang, {}).get(written_key)
            if concept_id:
                found = self.concepts[concept_id]
                break
        if found is None:
            return None
        if unicodedata.normalize("NFC", written).casefold() in TOO_GENERAL:
            return None
        return found

    def same(self, left: str, right: str) -> bool:
        return bool(left) and left == right


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split("|") if part.strip()]


@lru_cache(maxsize=2)
def load(path: str = str(TABLE_PATH)) -> Table | None:
    target = Path(path)
    if not target.is_file():
        return None
    from .keywords import key
    concepts: dict[str, Concept] = {}
    labels: dict[str, dict[str, str]] = {"de": {}, "en": {}}
    version = ""
    alternative: list[tuple[str, str, str]] = []
    preferred_labels: dict[str, dict[str, str]] = {"de": {}, "en": {}}
    with gzip.open(target, "rt", encoding="utf-8") as handle:
        for number, line in enumerate(handle):
            if line.startswith("#"):
                if line.startswith("# version:"):
                    version = line.split(":", 1)[1].strip()
                continue
            fields = line.rstrip("\n").split("\t")
            if len(fields) != len(HEADER) or fields[0] == "id":
                continue
            concept = Concept(fields[0], fields[1], fields[2], fields[3])
            concepts[concept.id] = concept
            for language, preferred, alternatives in (("de", fields[2], fields[4]), ("en", fields[3], fields[5])):
                if preferred and len(preferred.split()) <= 6:
                    labels[language].setdefault(key(preferred, language), concept.id)
                    preferred_labels[language].setdefault(key(preferred, language), concept.id)
                alternative += [(language, label, concept.id) for label in _split(alternatives)
                                if len(label.split()) <= 6]
    # Preferred labels first: an alternative label of one concept never takes the name of another concept
    # ("project management" is the concept of that name, not an alternative of "Inbetriebnahme").
    for language, label, concept_id in alternative:
        labels[language].setdefault(key(label, language), concept_id)
    return Table(concepts, labels, version, preferred_labels)


def table() -> Table | None:
    """The bundled table, or None when it has not been built."""
    return load()
