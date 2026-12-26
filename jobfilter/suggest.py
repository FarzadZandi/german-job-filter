"""Suggestions for a CV family, read from the person's own CV on this computer.

Nothing leaves the computer and no language model is used. A CV is compared with a list of tools and skills
(data/glossary.yaml, own content) and with the skill names of ESCO, the European skills classification
(data/esco_skills.tsv.gz, European Commission, CC BY 4.0). Everything found is a suggestion: the person ticks it.
"""
from __future__ import annotations

import gzip
import io
import re
import zipfile
from functools import lru_cache
from importlib.resources import files
from xml.etree import ElementTree

import yaml

from .profile import search_title
from .scoring import normalize

MAX_BYTES = 10 * 1024 * 1024
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.&/-]*")
_HEAD = (r"manager|analyst|engineer|developer|consultant|assistant|scientist|researcher|specialist|spezialist|coordinator|"
         r"koordinator|designer|architekt|architect|controller|buchhalter|accountant|berater|entwickler|sachbearbeiter|"
         r"referent|disponent|fachkraft|pfleger|schwester|kaufmann|kauffrau|mechaniker|mechatroniker|elektroniker|techniker|"
         r"ingenieur|informatiker|erzieher|lehrer|verkaeufer|verkäufer|assistent|therapeut|koch|fahrer|redakteur|"
         r"volontär|volontaer|representative|officer|administrator")
_TITLE = re.compile(rf"\b((?:[A-ZÄÖÜ][\wäöüß&-]*\s+){{0,2}}[\wäöüßÄÖÜ-]*(?:{_HEAD})(?:in)?)\b", re.IGNORECASE)
_TOO_GENERAL = frozenset("""englisch deutsch english german kommunikation communication management planung planning analyse
analysis beratung verkauf sales leadership teamarbeit teamwork organisation dokumentation documentation business reporting
marketing research project projekt daten data design training service support quality strategy""".split())

_CV_WORDS = frozenset("""lebenslauf ausbildung berufserfahrung kenntnisse sprachkenntnisse schulabschluss auszubildende
auszubildender auszubildenden deutschland staatsangehoerigkeit geburtsdatum persoenliche universitaet hochschule
weiterbildung praktikum abschlussnote september education experience languages interests references""".split())


class UnreadableCV(ValueError):
    pass


def read_cv(name: str, data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise UnreadableCV("This file is larger than 10 MB.")
    kind = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    try:
        if kind == "docx":
            text = _docx(data)
        elif kind == "pdf":
            from pypdf import PdfReader
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        elif kind in {"txt", "md"}:
            text = data.decode("utf-8-sig", errors="replace")
        else:
            raise UnreadableCV("Use a Word (.docx), PDF or text file.")
    except UnreadableCV:
        raise
    except Exception as error:  # noqa: BLE001 - a damaged or protected file
        raise UnreadableCV(f"{name} could not be read. Is it damaged or protected with a password?") from error
    if len(text.split()) < 20:
        raise UnreadableCV(f"{name} has hardly any readable text. A scanned CV is only a picture: use the Word file.")
    return text


def _docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > 5 * MAX_BYTES:
            raise UnreadableCV("This Word file is too large.")
        source = archive.read(info)
    if b"<!DOCTYPE" in source:
        raise UnreadableCV("This Word file has an unexpected format.")
    lines = []
    for paragraph in ElementTree.fromstring(source).iter(f"{_WORD}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_WORD}t":
                parts.append(node.text or "")
            elif node.tag in {f"{_WORD}tab", f"{_WORD}br"}:
                parts.append(" ")
        lines.append("".join(parts))
    return "\n".join(lines)


def _entries(items: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for item in items:
        names = [name.strip().lstrip("!") for name in str(item).split("|")]
        for name in names:
            found.setdefault(normalize(name), names[0])
    return found


@lru_cache(maxsize=1)
def _glossary() -> tuple[dict[str, str], dict[str, str]]:
    raw = yaml.safe_load(files("jobfilter").joinpath("data/glossary.yaml").read_text(encoding="utf-8"))
    tools = _entries(raw.get("tools") or [])
    return {key: value for key, value in tools.items() if len(key) >= 3 or key == "r"}, _entries(raw.get("skills") or [])


@lru_cache(maxsize=1)
def _esco() -> dict[str, str]:
    """Normalised preferred label -> label, German and English."""
    labels: dict[str, str] = {}
    source = files("jobfilter").joinpath("data/esco_skills.tsv.gz").read_bytes()
    for line in gzip.decompress(source).decode("utf-8").splitlines():
        cells = line.split("\t")
        if line.startswith("#") or len(cells) < 4 or cells[0] == "id":
            continue
        for label in cells[2:4]:
            key = normalize(label)
            if len(key) >= 5 and key not in _TOO_GENERAL:
                labels.setdefault(key, label)
    return labels


def _phrases(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in text.splitlines():
        words = [word.strip(".-/") for word in _TOKEN.findall(normalize(line))]
        for size in range(1, 5):
            for start in range(len(words) - size + 1):
                phrase = " ".join(words[start:start + size])
                counts[phrase] = counts.get(phrase, 0) + 1
    return counts


def suggest(text: str) -> dict[str, list[str]]:
    """Job titles, skills and tools found in a CV, the most frequent first."""
    phrases = _phrases(text)
    tools, skills = _glossary()
    esco = _esco()
    found_tools: dict[str, int] = {}
    found_skills: dict[str, int] = {}
    for phrase, count in phrases.items():
        if phrase in tools:
            if phrase == "r" and not re.search(r"(?<!\w)R(?!\w)", text):
                continue
            found_tools[tools[phrase]] = found_tools.get(tools[phrase], 0) + count
        elif phrase in _TOO_GENERAL:
            continue
        elif phrase in skills:
            found_skills[skills[phrase]] = found_skills.get(skills[phrase], 0) + count
        elif phrase in esco:
            found_skills[esco[phrase]] = found_skills.get(esco[phrase], 0) + count
    if len(found_skills) < 8:  # fields the skill lists hardly cover: the CV's own long nouns
        for word in re.findall(r"(?<![.!?:]\s)\b[A-ZÄÖÜ][a-zäöüß]{8,}\b", text):
            if normalize(word) not in _CV_WORDS and not re.search(rf"(?:{_HEAD})(?:in|innen)?$", word, re.IGNORECASE):
                found_skills.setdefault(word, 0)
    titles: dict[str, int] = {}
    shown: dict[str, str] = {}
    for line in text.splitlines():
        if len(line.split()) > 14:  # a sentence, not a heading
            continue
        for match in _TITLE.finditer(line):
            title = search_title(match.group(1))
            key = normalize(title)
            if len(key) >= 6:
                shown.setdefault(key, title)
                titles[key] = titles.get(key, 0) + 1
    ranked = sorted(titles, key=lambda key: -titles[key])
    return {
        "titles": [shown[key] for key in ranked[:12]],
        "terms": sorted(found_skills, key=lambda name: (-found_skills[name], name.casefold()))[:30],
        "tools": sorted(found_tools, key=lambda name: (-found_tools[name], name.casefold()))[:25],
    }


def tool_names() -> dict[str, str]:
    """Normalised name -> name of every tool in the glossary."""
    return _glossary()[0]
