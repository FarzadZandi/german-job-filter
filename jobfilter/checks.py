"""Checks after scoring: employers to skip, agencies, travel, ads without text, jobs the person added, repeated ads.

The person's settings travel in the dictionary (keywords["personal"]), so saved jobs are checked again after a change.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace
from typing import Any, Iterable, Mapping

from .scoring import ScoreResult, normalize, without_intro

NO_TEXT = "NO AD TEXT: open the ad yourself"
ADDED = "ADDED BY YOU"
AGENCY = "STAFFING AGENCY"
SAME = "SAME AD AS: "

_AGENCY_NAME = re.compile(r"personaldienst|personalvermittlung|personalservice|personalberatung|personal ?leasing|"
                          r"zeitarbeit|arbeitnehmerueberlassung|personalmanagement|staffing|recruiting")
_AGENCY_TEXT = re.compile(r"fuer unseren kunden|fuer einen unserer kunden|im auftrag unsere[rs]? (?:kunden|mandanten)|"
                          r"arbeitnehmerueberlassung|uebernahme (?:durch|beim|bei unserem) kunden|"
                          r"on behalf of our client|for our client")
_TRAVEL = r"(?:reisetaetigkeit|reiseanteil|reisebereitschaft|reisen|travel(?:ling)?)"
_FIELD_TITLE = re.compile(r"aussendienstmitarbeit\w*|aussendienstler\w*|aussendienst(?:verkaeuf|vertrieb|berat|referent)\w*|"
                          r"\baussendienst\b|vertriebsaussendienst\w*|gebietsverkaufsleit\w*|gebietsleit\w*|field sales")
_FIELD_OFFICE = re.compile(r"aussendienst(?:koordinat|unterstuetz|steuer|disposition|planung|assist|support|betreu|organisat|"
                           r"controlling|sachbearb)\w*|innendienst|(?:koordinat\w*|assisten\w*|unterstuetzung|disposition|"
                           r"sachbearbeit\w*|support|planung|backoffice)\b.{0,20}aussendienst")
_LITTLE = re.compile(r"(?:keine|ohne) (?:reisetaetigkeit|dienstreisen)|kein aussendienst|no travel|"
                     r"(?:gelegentlich|vereinzelt|selten|gering)\w*\s+(?:\w+\s+)?(?:reise|dienstreise|reisen)\w*|"
                     + _TRAVEL + r"\D{0,25}?(?:unter|max\.?|maximal|hoechstens|bis zu|ca\.?|rund|etwa)\s*(?<!\d)(?:[0-2]?\d) ?%")
_MUCH = re.compile(_TRAVEL + r"\D{0,25}?(?<!\d)(?:[5-9]\d|100) ?%|(?<!\d)(?:[5-9]\d|100) ?% (?:der zeit )?" + _TRAVEL +
                   r"|ueberwiegend (?:im aussendienst|unterwegs|beim kunden)")
_SIGNS = (("willingness to travel", re.compile(r"reisebereitschaft|willingness to travel|travel(?:ling)? (?:is )?required")),
          ("customer visits", re.compile(r"kundenbesuch\w*|besuch\w* (?:bei|von) (?:unseren |ihren |den )?kunden|customer visits")),
          ("a sales territory", re.compile(r"(?:vertriebs|verkaufs)gebiet\w*|sales territory")),
          ("business trips", re.compile(r"dienstreise\w*|geschaeftsreise\w*|business trips?|business travel")))


def is_staffing_agency(employer: str, text: str = "") -> bool:
    """A temporary-work or recruiting agency by its name or its own words."""
    # The Arbeitsagentur prints this label on ads of direct employers too.
    plain = re.sub(r"stelle im rahmen der (?:personalvermittlung|arbeitnehmerueberlassung)", " ", normalize(text))
    return bool(_AGENCY_NAME.search(normalize(employer)) or _AGENCY_TEXT.search(plain[:4000]))


def skipped_employer(employer: str, keywords: Mapping[str, Any]) -> str:
    """The entry of the person's list that names this employer, matched as whole words, or ""."""
    own = f" {re.sub(r'[^a-z0-9]+', ' ', normalize(employer))} "
    for name in (keywords.get("personal") or {}).get("skip_employers", ()):
        plain = re.sub(r"[^a-z0-9]+", " ", normalize(name)).strip()
        if plain and f" {plain} " in own:
            return name
    return ""


def travel_signs(text: str) -> tuple[bool, list[str]]:
    """(much travel, the signs) read from the ad. An ad that says travel is rare gives none."""
    plain = " ".join(normalize(text).split())
    if _LITTLE.search(plain):
        return False, []
    signs = [name for name, pattern in _SIGNS if pattern.search(plain)]
    if _MUCH.search(plain):
        return True, ["half the time or more", *signs]
    return len(signs) >= 2, signs


def _drop(result: ScoreResult, reason: str, word: str) -> ScoreResult:
    return replace(result, band="DROP", drop_stage="your_settings", reason=reason, matched_term=word)


def apply(result: ScoreResult, title: str, employer: str, text: str, keywords: Mapping[str, Any], *,
          added: bool = False, no_text: bool = False) -> ScoreResult:
    personal, flags = keywords.get("personal") or {}, list(result.other_flags)
    skipped, agency = skipped_employer(employer, keywords), is_staffing_agency(employer, text)
    if agency:
        flags.append(AGENCY)
    if no_text:
        flags.append(NO_TEXT)
    if skipped:
        result = _drop(result, "employer_you_skip", skipped)
    elif agency and personal.get("no_agencies"):
        result = _drop(result, "staffing_agency_you_left_out", employer)
    elif personal.get("no_travel") and result.band != "DROP":
        plain = normalize(title)
        field = _FIELD_TITLE.search(plain)
        if field and not _FIELD_OFFICE.search(plain):
            result = _drop(result, "travel_you_left_out", field.group(0))
        else:
            much, signs = travel_signs(text)
            if signs:
                flags.append(f"TRAVEL: {', '.join(signs)}")
            if much and result.band == "PRIORITY":
                result = replace(result, band="REVIEW", reason="much_travel")
    if added:  # the person chose this job: it is never left out
        flags.append(ADDED)
        if result.band == "DROP":
            result = replace(result, band="REVIEW", reason=f"added_by_you_despite: {result.reason or 'low score'}", drop_stage="")
    return replace(result, other_flags=tuple(dict.fromkeys(flags)))


def _shingles(text: str, leave: set[str]) -> set[tuple[str, ...]]:
    words = [word for word in re.findall(r"[a-z]+", normalize(text)) if word not in leave]
    return {tuple(words[index:index + 3]) for index in range(max(0, len(words) - 2))}


def mark_repeats(records: Iterable[dict[str, Any]], threshold: float = 0.8) -> None:
    """Flag a job that repeats another ad of the same employer under another title or town. The newest stays unmarked."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        kept = [flag for flag in str(record.get("other_flags") or "").split("; ") if flag and not flag.startswith(SAME)]
        record["other_flags"] = "; ".join(kept)
        employer = normalize(str(record.get("employer") or ""))
        if employer and record.get("full_text") and record.get("_sheet") != "DROPPED":
            groups[employer].append(record)
    for members in groups.values():
        originals: list[dict[str, Any]] = []
        for record in sorted(members, key=lambda item: _day(item.get("posted")), reverse=True):
            for other in originals:
                leave = set(re.findall(r"[a-z]+", normalize(" ".join(
                    str(item.get(key) or "") for item in (record, other) for key in ("title", "location")))))
                one, two = (_shingles(without_intro(str(item["full_text"])), leave) for item in (record, other))
                if one and two and len(one & two) / len(one | two) >= threshold:
                    where = ", ".join(str(other.get(key) or "") for key in ("title", "location") if other.get(key))
                    record["other_flags"] = "; ".join(filter(None, [record["other_flags"], SAME + where.replace(";", ",")]))
                    break
            else:
                originals.append(record)


def _day(value: object) -> str:
    text = str(value or "").strip()
    german = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    return f"{german[3]}-{int(german[2]):02d}-{int(german[1]):02d}" if german else text[:10]
