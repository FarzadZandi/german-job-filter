"""What a job asks for: must-haves, nice-to-haves, tasks, languages and years, and what is not in the profile yet.

The ad is read on this computer by jobfilter/adreader (rules, an own glossary and ESCO; no language model).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
from typing import Any, Iterable, Mapping

from .adreader.keywords import extract
from .scoring import normalize
from .suggest import tool_names

COLUMNS = ("must_have", "nice_to_have", "asked_tasks", "languages_asked", "years_asked", "not_in_profile")
MARKET_COLUMNS = ("cv_family", "keyword", "kind", "jobs", "must_have_in", "share_of_jobs", "in_profile")
MAX_PER_LIST = 15
MAX_MARKET = 40


@lru_cache(maxsize=256)
def _read(text: str, title: str, employer: str) -> tuple[tuple[str, Any], ...]:
    found = extract(text, title, employer)
    lists: dict[str, list[str]] = {"must": [], "title": [], "nice": [], "task": []}
    for item in found.keywords:
        if item.kind != "soft" and item.priority in lists:
            lists[item.priority].append(item.canonical or item.term)
    languages = [" ".join(part for part in (entry.get("name", ""), entry.get("level", "")) if part) for entry in found.languages]
    return (("must_have", _join([*lists["title"], *lists["must"]])), ("nice_to_have", _join(lists["nice"])),
            ("asked_tasks", _join(lists["task"])), ("languages_asked", _join(languages)),
            ("years_asked", found.years if found.years is not None else ""))


def _join(values: Iterable[str]) -> str:
    return "; ".join(list(dict.fromkeys(" ".join(value.replace(";", ",").split()) for value in values if value))[:MAX_PER_LIST])


def split(value: object) -> list[str]:
    return [part.strip() for part in str(value or "").split(";") if part.strip()]


def known_terms(keywords: Mapping[str, Any]) -> frozenset[str]:
    """Every term of the person's own dictionary, for the comparison with what an ad asks."""
    terms: set[str] = set()
    for family in keywords["cv_families"].values():
        terms.update(normalize(term) for term in (*family["strong_terms"], *family["weak_terms"]))
    for group in ("analysis_task", "methods", "tools_strong", "tools_basic_or_adjacent"):
        terms.update(normalize(term) for term in keywords[group]["terms"])
    return frozenset(term for term in terms if term)


def is_known(keyword: str, known: frozenset[str]) -> bool:
    asked = normalize(keyword)
    if asked in known:
        return True
    return any(len(term) >= 4 and len(asked) >= 4 and (term in asked or asked in term) for term in known)


def read_job(text: str, title: str, employer: str, keywords: Mapping[str, Any] | None = None) -> dict[str, Any]:
    data = dict(_read(text, title, employer))
    data["not_in_profile"] = missing(data, keywords)
    return data


def missing(data: Mapping[str, Any], keywords: Mapping[str, Any] | None) -> str:
    if not keywords:
        return ""
    known = known_terms(keywords)
    return _join(term for term in (*split(data.get("must_have")), *split(data.get("nice_to_have"))) if not is_known(term, known))


def market(records: Iterable[Mapping[str, Any]], keywords: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Per CV family, what its jobs ask for most often."""
    jobs: Counter[str] = Counter()
    asked: dict[str, Counter[str]] = defaultdict(Counter)
    must: dict[str, Counter[str]] = defaultdict(Counter)
    names: dict[str, str] = {}
    for record in records:
        family = str(record.get("primary_cv_family") or "")
        if not family or str(record.get("_sheet")) == "DROPPED":
            continue
        musts = {normalize(term): term for term in split(record.get("must_have"))}
        every = {normalize(term): term for column in ("nice_to_have", "asked_tasks") for term in split(record.get(column))} | musts
        if not every:
            continue
        jobs[family] += 1
        for key, term in every.items():
            names.setdefault(key, term)
            asked[family][key] += 1
            must[family][key] += key in musts
    known = known_terms(keywords) if keywords else frozenset()
    rows = []
    for family in sorted(jobs):
        ranked = sorted(asked[family], key=lambda key: (-asked[family][key], -must[family][key], key))
        for key in ranked[:MAX_MARKET]:
            rows.append(dict(zip(MARKET_COLUMNS, (
                family, names[key], "tool" if key in tool_names() else "skill", asked[family][key], must[family][key],
                round(asked[family][key] / jobs[family], 2), "yes" if is_known(names[key], known) else "no"))))
    return rows
