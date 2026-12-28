from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
import json
import re
import shutil
from typing import Any, Iterable, Mapping

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import checks, jobwords
from .adapters.base import JobAd
from .geography import enrich_location
from .scoring import (
    SCORING_RULE_VERSION,
    ScoreResult,
    priority_title_hits,
    rule_version,
    score_text,
    title_gate,
)
from .store import canonicalize_url


KEPT_COLUMNS = [
    "score", "band", "employment_format", "primary_cv_family", "secondary_cv_family",
    "title", "employer", "location", "federal_state", "distance_km",
    "posted", "deadline", "board", "url", *jobwords.COLUMNS,
    "family_hits", "analysis_task_hits", "method_hits", "tool_hits", "language_flags",
    "eligibility_flags", "other_flags", "penalties", "bonuses", "kill_reason", "snippet",
    "rule_version", "fetched_date", "raw_employment_type", "full_text",
]
DROPPED_COLUMNS = [
    "title", "employer", "location", "federal_state", "distance_km",
    "posted", "url", "drop_stage", "drop_reason", "matched_term",
    "score", "employment_format", "board", "rule_version", "fetched_date",
    "raw_employment_type", "full_text", "snippet", "family_hits", "analysis_task_hits",
    "language_flags",
]
WIDTHS = [8, 11, 25, 40, 40, 48, 32, 23, 24, 27, 13, 20, 18, 48, 50, 40, 40, 24, 12, 50, 45, 40, 35, 42, 32, 36, 40, 32, 28, 32, 60, 22, 14, 24, 90]
DROPPED_WIDTHS = [48, 32, 23, 24, 27, 13, 48, 22, 40, 30, 8, 25, 18, 22, 14, 24, 90, 60, 45, 40, 32]
HEADER_FILL = PatternFill("solid", fgColor="174A6E")
HEADER_FONT = Font(color="FFFFFF", bold=True)
PRIORITY_FILL = PatternFill("solid", fgColor="D9EAF7")
AMBER_FILL = PatternFill("solid", fgColor="FCE4A6")
MARKET_NAME = "job_keywords.xlsx"
SHEET_NAMES = ("PRIORITY", "REVIEW", "DE Required", "Academische", "DROPPED", "REMOVED")
REMOVED_NAME = "removed_jobs.json"
REMOVED_REASONS = {"applied": "Applied", "not_wanted": "Not interested"}
DAILY_WORKBOOK_PATTERN = re.compile(
    r"^jobs_(vollzeit|other)_(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.xlsx$",
    re.IGNORECASE,
)
# Control characters Excel refuses, and text that Excel would run as a formula.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _safe(value: object) -> object:
    """Text from an advertisement as plain text: never a formula, never a broken file."""
    if not isinstance(value, str):
        return value
    text = _CONTROL.sub(" ", value)
    return f"'{text}" if text[:1] in {"=", "+", "-", "@"} and len(text) > 1 else text


@dataclass(frozen=True)
class ScoredJob:
    ad: JobAd
    board: str
    result: ScoreResult
    asks: Mapping[str, Any] = field(default_factory=dict)  # what the ad asks for (jobwords.read_job)


def _join(values: Iterable[str]) -> str:
    return "; ".join(dict.fromkeys(value for value in values if value))


def _hits(result: ScoreResult, predicate) -> str:
    values: list[str] = []
    for group, hits in result.matched_terms.items():
        if predicate(group):
            values.extend(hits)
    return _join(values)


def _kept_row(item: ScoredJob, fetched_date: date, home: str = "", version: str = SCORING_RULE_VERSION) -> list[object]:
    ad, result = item.ad, item.result
    family_hits = _hits(result, lambda group: group.startswith("B") and group.endswith((".strong", ".weak")))
    location_info = enrich_location(ad.location, home)
    return [_safe(value) for value in [
        result.score, result.band, result.employment_format, result.primary_cv_family,
        result.secondary_cv_family, ad.title, ad.employer, ad.location,
        location_info.federal_state, location_info.distance_km,
        ad.posted_date, ad.deadline, item.board, ad.url, *(item.asks.get(column, "") for column in jobwords.COLUMNS), family_hits,
        _join(result.matched_terms.get("analysis_task", ())),
        _join(result.matched_terms.get("methods", ())),
        _join((*result.matched_terms.get("tools_strong", ()), *result.matched_terms.get("tools_basic_or_adjacent", ()))),
        _join(result.language_flags), _join(result.eligibility_flags), _join(result.other_flags),
        _join(result.penalties), _join(result.bonuses), result.reason or "",
        " ".join(ad.full_text.split())[:500],
        version, fetched_date.isoformat(), ad.employment_type,
        " ".join(ad.full_text.split())[:32000],
    ]]


def _style_sheet(sheet, widths: list[int]) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
    sheet.row_dimensions[1].height = 28
    for cell in sheet[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=cell.column >= 3)
    headers = {cell.value: cell.column for cell in sheet[1]}
    if "distance_km" in headers:
        column = get_column_letter(headers["distance_km"])
        for cell in sheet[column][1:]:
            cell.number_format = "0.0"
    for internal_header in ("rule_version", "fetched_date", "raw_employment_type", "full_text"):
        if internal_header in headers:
            sheet.column_dimensions[get_column_letter(headers[internal_header])].hidden = True


def _parse_posted(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            pass
    return None


def _item_sort_key(item: ScoredJob) -> tuple[date, int]:
    return _parse_posted(item.ad.posted_date) or date.min, item.result.score


def _write_workbook(items: list[ScoredJob], xlsx_path: Path, fetched_date: date, home: str = "",
                    version: str = SCORING_RULE_VERSION) -> None:
    by_band = {
        band: sorted(
            (item for item in items if item.result.band == band),
            key=_item_sort_key,
            reverse=True,
        )
        for band in ("PRIORITY", "REVIEW", "DE REQUIRED", "ACADEMISCHE", "DROP")
    }
    workbook = Workbook()
    workbook.remove(workbook.active)
    for band, sheet_name in (
        ("PRIORITY", "PRIORITY"),
        ("REVIEW", "REVIEW"),
        ("DE REQUIRED", "DE Required"),
        ("ACADEMISCHE", "Academische"),
    ):
        sheet = workbook.create_sheet(sheet_name)
        sheet.append(KEPT_COLUMNS)
        for item in by_band[band]:
            sheet.append(_kept_row(item, fetched_date, home, version))
            row = sheet.max_row
            url_column = KEPT_COLUMNS.index("url") + 1
            if item.ad.url:
                sheet.cell(row, url_column).hyperlink = item.ad.url
                sheet.cell(row, url_column).style = "Hyperlink"
            if band == "PRIORITY":
                sheet.cell(row, 2).fill = PRIORITY_FILL
            if band == "DE REQUIRED" or any("GERMAN C1" in value for value in item.result.language_flags):
                sheet.cell(row, KEPT_COLUMNS.index("language_flags") + 1).fill = AMBER_FILL
        _style_sheet(sheet, WIDTHS)

    dropped = workbook.create_sheet("DROPPED")
    dropped.append(DROPPED_COLUMNS)
    for item in by_band["DROP"]:
        result = item.result
        location_info = enrich_location(item.ad.location, home)
        dropped.append([_safe(value) for value in [
            item.ad.title, item.ad.employer, item.ad.location,
            location_info.federal_state, location_info.distance_km,
            item.ad.posted_date, item.ad.url, result.drop_stage,
            result.reason or "score_below_review", result.matched_term,
            result.score, result.employment_format, item.board, version,
            fetched_date.isoformat(), item.ad.employment_type,
            " ".join(item.ad.full_text.split())[:32000],
            " ".join(item.ad.full_text.split())[:500],
            _hits(result, lambda group: group.startswith("B") and group.endswith((".strong", ".weak"))),
            _join(result.matched_terms.get("analysis_task", ())),
            _join(result.language_flags),
        ]])
        url_column = DROPPED_COLUMNS.index("url") + 1
        if item.ad.url:
            dropped.cell(dropped.max_row, url_column).hyperlink = item.ad.url
            dropped.cell(dropped.max_row, url_column).style = "Hyperlink"
    _style_sheet(dropped, DROPPED_WIDTHS)

    workbook.save(xlsx_path)


def _record_key(record: Mapping[str, object]) -> str:
    url = str(record.get("url") or "").strip()
    if url:
        return f"url:{canonicalize_url(url)}"
    identity = "\n".join(
        " ".join(str(record.get(column) or "").casefold().split())
        for column in ("title", "employer", "location")
    )
    return f"identity:{identity}"


def _read_records(path: Path, master_group: str = "", home: str = "") -> list[dict[str, object]]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    records: list[dict[str, object]] = []
    try:
        for sheet in workbook.worksheets:
            if sheet.title not in SHEET_NAMES:
                continue
            headers = [cell.value for cell in next(sheet.iter_rows(min_row=1, max_row=1))]
            for values in sheet.iter_rows(min_row=2, values_only=True):
                if not any(value not in (None, "") for value in values):
                    continue
                record = {
                    str(header): value
                    for header, value in zip(headers, values)
                    if header not in (None, "")
                }
                location_info = enrich_location(str(record.get("location") or ""), home)
                record["federal_state"] = location_info.federal_state
                record["distance_km"] = location_info.distance_km
                record["_sheet"] = sheet.title
                record["_master_group"] = master_group
                records.append(record)
    finally:
        workbook.close()
    return records


def _deduplicate_records(records: Iterable[dict[str, object]]) -> list[dict[str, object]]:
    unique: dict[str, dict[str, object]] = {}
    for record in records:
        key = _record_key(record)
        existing = unique.get(key)
        if existing is None:
            unique[key] = dict(record)
            continue
        incoming_wins = _record_freshness_key(record) >= _record_freshness_key(existing)
        winner, loser = (record, existing) if incoming_wins else (existing, record)
        combined = dict(loser)
        for column, value in winner.items():
            if value not in (None, ""):
                combined[column] = value
        combined["_sheet"] = winner["_sheet"]
        combined["_master_group"] = winner.get("_master_group", "")
        unique[key] = combined
    return list(unique.values())


def _record_sort_key(record: Mapping[str, object]) -> tuple[date, float]:
    posted = _parse_posted(record.get("posted")) or date.min
    try:
        score = float(record.get("score") or 0)
    except (TypeError, ValueError):
        score = 0
    return posted, score


def _record_freshness_key(record: Mapping[str, object]) -> tuple[date, date, float]:
    fetched = _parse_posted(record.get("fetched_date")) or date.min
    posted, score = _record_sort_key(record)
    return fetched, posted, score


def _sheet_for_band(band: str) -> str:
    return {
        "PRIORITY": "PRIORITY",
        "REVIEW": "REVIEW",
        "DE REQUIRED": "DE Required",
        "ACADEMISCHE": "Academische",
        "DROP": "DROPPED",
    }[band]


def _apply_result_to_record(record: dict[str, object], result: ScoreResult) -> None:
    record.update({
        "score": result.score,
        "band": result.band,
        "employment_format": result.employment_format or record.get("employment_format", ""),
        "primary_cv_family": result.primary_cv_family,
        "secondary_cv_family": result.secondary_cv_family,
        "family_hits": _hits(result, lambda group: group.startswith("B") and group.endswith((".strong", ".weak"))),
        "analysis_task_hits": _join(result.matched_terms.get("analysis_task", ())),
        "method_hits": _join(result.matched_terms.get("methods", ())),
        "tool_hits": _join((*result.matched_terms.get("tools_strong", ()), *result.matched_terms.get("tools_basic_or_adjacent", ()))),
        "language_flags": _join(result.language_flags),
        "eligibility_flags": _join(result.eligibility_flags),
        "other_flags": _join(result.other_flags),
        "penalties": _join(result.penalties),
        "bonuses": _join(result.bonuses),
        "kill_reason": result.reason or "",
        "drop_stage": result.drop_stage,
        "drop_reason": result.reason or ("score_below_review" if result.band == "DROP" else ""),
        "matched_term": result.matched_term,
        "_sheet": _sheet_for_band(result.band),
    })


def _reclassify_record(record: dict[str, object], keywords: Mapping[str, Any]) -> dict[str, object]:
    """Reapply current rules when enough historical evidence exists.

    Legacy rows without a stored description can still receive deterministic
    title gates and Priority demotion, but are never promoted from body evidence.
    """
    record = dict(record)
    version = rule_version(keywords)
    if str(record.get("rule_version") or "") == version:
        return record
    title = str(record.get("title") or "")
    full_text = str(record.get("full_text") or "")
    raw_employment = str(record.get("raw_employment_type") or record.get("employment_format") or "")
    if full_text:
        flags = str(record.get("other_flags") or "") + str(record.get("kill_reason") or "")
        result = checks.apply(score_text(title, full_text, keywords, employment_type=raw_employment), title,
                              str(record.get("employer") or ""), full_text, keywords,
                              added=checks.ADDED in flags or record.get("board") == "added", no_text=checks.NO_TEXT in flags)
        _apply_result_to_record(record, result)
        record["rule_version"] = version
        return record

    deterministic_gate = title_gate(title, keywords)
    if deterministic_gate:
        band, reason, matched_term = deterministic_gate
        record.update({
            "band": band,
            "score": 0,
            "kill_reason": reason,
            "drop_reason": reason if band == "DROP" else "",
            "drop_stage": (
                "seniority_gate" if reason == "excluded_senior_or_leadership_role"
                else "commercial_role_gate" if reason == "excluded_einkauf_seller_or_sales_role"
                else "excluded_title_gate" if reason == "excluded_profession_by_person"
                else "pure_it_title_gate" if band == "DROP" else ""
            ),
            "matched_term": matched_term,
            "_sheet": _sheet_for_band(band),
        })
    elif str(record.get("_sheet") or "") == "PRIORITY" and not priority_title_hits(title, keywords):
        record.update({
            "band": "REVIEW",
            "kill_reason": "priority_requires_target_title_evidence",
            "_sheet": "REVIEW",
        })
    record["rule_version"] = f"{version}-title-only-legacy"
    return record


def _read_asks(record: dict[str, object], keywords: Mapping[str, Any]) -> dict[str, object]:
    """Fill in what a kept job asks for, and compare it with the current profile."""
    if record.get("_sheet") == "DROPPED":
        return record
    if record.get("must_have") is None and record.get("full_text"):
        record.update(jobwords.read_job(str(record["full_text"]), str(record.get("title") or ""),
                                        str(record.get("employer") or ""), keywords))
    else:
        record["not_in_profile"] = jobwords.missing(record, keywords)
    return record


def _write_market(records: Iterable[Mapping[str, object]], path: Path, keywords: Mapping[str, Any] | None) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "What jobs ask for"
    sheet.append(list(jobwords.MARKET_COLUMNS))
    for row in jobwords.market(records, keywords):
        sheet.append([_safe(value) for value in row.values()])
    _style_sheet(sheet, [44, 44, 10, 9, 15, 15, 12])
    for cell in sheet["F"][1:]:
        cell.number_format = "0%"
    workbook.save(path)


def _write_records_workbook(records: Iterable[dict[str, object]], xlsx_path: Path) -> None:
    grouped = {sheet_name: [] for sheet_name in SHEET_NAMES}
    for record in records:
        sheet_name = str(record.get("_sheet") or "")
        if sheet_name in grouped:
            grouped[sheet_name].append(record)

    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet_name in SHEET_NAMES:
        columns = DROPPED_COLUMNS if sheet_name == "DROPPED" else KEPT_COLUMNS
        widths = DROPPED_WIDTHS if sheet_name == "DROPPED" else WIDTHS
        sheet = workbook.create_sheet(sheet_name)
        sheet.append(columns)
        for record in sorted(grouped[sheet_name], key=_record_sort_key, reverse=True):
            sheet.append([_safe(record.get(column)) for column in columns])
            row = sheet.max_row
            url_column = columns.index("url") + 1
            url = str(record.get("url") or "")
            if url:
                sheet.cell(row, url_column).hyperlink = url
                sheet.cell(row, url_column).style = "Hyperlink"
            if sheet_name == "PRIORITY":
                sheet.cell(row, KEPT_COLUMNS.index("band") + 1).fill = PRIORITY_FILL
            if sheet_name == "DE Required" or "GERMAN C1" in str(record.get("language_flags") or ""):
                if sheet_name != "DROPPED":
                    sheet.cell(row, KEPT_COLUMNS.index("language_flags") + 1).fill = AMBER_FILL
        _style_sheet(sheet, widths)

    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = xlsx_path.with_name(f".{xlsx_path.stem}.tmp.xlsx")
    workbook.save(temporary_path)
    temporary_path.replace(xlsx_path)


def merge_workbooks(source_paths: Iterable[str | Path], destination: str | Path) -> Path:
    destination = Path(destination)
    paths = [Path(path) for path in source_paths]
    if destination.exists() and destination not in paths:
        paths.insert(0, destination)
    records: list[dict[str, object]] = []
    for path in paths:
        if path.exists():
            records.extend(_read_records(path))
    _write_records_workbook(_deduplicate_records(records), destination)
    return destination


def _target_master_group(record: Mapping[str, object]) -> str:
    employment_format = str(record.get("employment_format") or "")
    if employment_format:
        return "vollzeit" if employment_format == "FULL-TIME / VOLLZEIT" else "other"
    source_group = str(record.get("_master_group") or "")
    return source_group if source_group in {"vollzeit", "other"} else "other"


def _rebuild_master_pair(
    output_dir: Path,
    new_sources: Iterable[tuple[Path, str]] = (),
    keywords: Mapping[str, Any] | None = None,
    home: str = "",
) -> tuple[Path, Path]:
    destinations = {
        "vollzeit": output_dir / "jobs_vollzeit.xlsx",
        "other": output_dir / "jobs_other.xlsx",
    }
    records: list[dict[str, object]] = []
    for group, destination in destinations.items():
        if destination.exists():
            records.extend(_read_records(destination, group, home))
    for path, group in new_sources:
        if path.exists():
            records.extend(_read_records(path, group, home))
    unique = _deduplicate_records(records)
    if keywords:
        unique = [_read_asks(_reclassify_record(record, keywords), keywords) for record in unique]
    checks.mark_repeats(unique)
    _apply_removed(unique, _read_removed(output_dir))
    for group, destination in destinations.items():
        _write_records_workbook(
            (record for record in unique if _target_master_group(record) == group),
            destination,
        )
    _write_market(unique, output_dir / MARKET_NAME, keywords)
    return destinations["vollzeit"], destinations["other"]


def _daily_sort_key(path: Path) -> tuple[date, int]:
    match = DAILY_WORKBOOK_PATTERN.match(path.name)
    if not match:
        return date.min, 0
    return date.fromisoformat(match.group(2)), int(match.group(3) or 1)


def consolidate_existing_outputs(
    output_dir: str | Path,
    keywords: Mapping[str, Any] | None = None,
) -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    run_dir = output_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    daily_paths = [
        path
        for path in output_dir.glob("*.xlsx")
        if DAILY_WORKBOOK_PATTERN.match(path.name)
    ]
    sources = sorted(daily_paths, key=_daily_sort_key)
    tagged_sources = [
        (path, DAILY_WORKBOOK_PATTERN.match(path.name).group(1).lower())
        for path in sources
    ]
    destinations = _rebuild_master_pair(output_dir, tagged_sources, keywords)

    for path in daily_paths:
        target = run_dir / path.name
        if target.exists():
            raise FileExistsError(f"Cannot archive {path}; {target} already exists")
        shutil.move(str(path), str(target))
    return destinations


def _deduplicate_scored_jobs(items: Iterable[ScoredJob]) -> list[ScoredJob]:
    unique: dict[str, ScoredJob] = {}
    for item in items:
        record = {
            "url": item.ad.url,
            "title": item.ad.title,
            "employer": item.ad.employer,
            "location": item.ad.location,
        }
        key = _record_key(record)
        existing = unique.get(key)
        if existing is None or _item_sort_key(item) >= _item_sort_key(existing):
            unique[key] = item
    return list(unique.values())


def write_outputs(
    jobs: Iterable[ScoredJob],
    output_dir: str | Path,
    run_date: date | None = None,
    keywords: Mapping[str, Any] | None = None,
    home: str = "",
) -> tuple[Path, Path]:
    run_date = run_date or date.today()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    run_dir = output_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    items = _deduplicate_scored_jobs(jobs)
    full_time = [item for item in items if item.result.employment_format == "FULL-TIME / VOLLZEIT"]
    other = [item for item in items if item.result.employment_format != "FULL-TIME / VOLLZEIT"]
    base_stem = run_date.isoformat()
    stem = base_stem
    sequence = 2
    while any(
        (output_dir / name).exists()
        for name in (
            f"run/jobs_vollzeit_{stem}.xlsx",
            f"run/jobs_other_{stem}.xlsx",
        )
    ):
        stem = f"{base_stem}_{sequence}"
        sequence += 1
    full_time_path = run_dir / f"jobs_vollzeit_{stem}.xlsx"
    other_path = run_dir / f"jobs_other_{stem}.xlsx"
    version = rule_version(keywords) if keywords else SCORING_RULE_VERSION
    _write_workbook(full_time, full_time_path, run_date, home, version)
    _write_workbook(other, other_path, run_date, home, version)
    _rebuild_master_pair(output_dir, ((full_time_path, "vollzeit"), (other_path, "other")), keywords, home)
    return full_time_path, other_path


def job_key(record: Mapping[str, object]) -> str:
    """The key that identifies one job in the lists, the same one used to remove duplicates."""
    return _record_key(record)


def _read_removed(output_dir: str | Path) -> dict[str, dict[str, Any]]:
    path = Path(output_dir) / REMOVED_NAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_removed(output_dir: str | Path, data: Mapping[str, Any]) -> None:
    path = Path(output_dir) / REMOVED_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def removed_keys(output_dir: str | Path) -> set[str]:
    """The jobs the person took off the list and has not put back."""
    return {key for key, entry in _read_removed(output_dir).items() if not entry.get("restored")}


def _application_fields(cv: str, applied_on: str, note: str) -> dict[str, str]:
    applied_on = applied_on.strip() or date.today().isoformat()
    try:
        date.fromisoformat(applied_on)
    except ValueError as error:
        raise ValueError("The date must look like 2027-01-31.") from error
    if len(note) > 2000 or len(cv) > 200:
        raise ValueError("The note or the CV name is too long.")
    return {"cv": cv.strip(), "applied_on": applied_on, "note": note.strip()}


def remove_job(output_dir: str | Path, record: Mapping[str, object], reason: str,
               cv: str = "", applied_on: str = "", note: str = "") -> str:
    """Take one job off the lists, because the person applied or does not want it. Returns its key.

    For an application, the CV used, the date and a note are kept, and it starts with the status Applied.
    """
    if reason not in REMOVED_REASONS:
        raise ValueError(f"Unknown reason: {reason}")
    key = job_key(record)
    now = datetime.now().isoformat(timespec="seconds")
    entry: dict[str, Any] = {"reason": reason, "title": str(record.get("title") or ""), "employer": str(record.get("employer") or ""),
                             "location": str(record.get("location") or ""), "url": str(record.get("url") or ""),
                             "list": str(record.get("list") or ""), "removed_at": now,
                             # From the job's row in the lists: what the CV family proposal, the ad and the find date were.
                             "proposed_cv": str(record.get("primary_cv_family") or ""),
                             "found_on": str(record.get("fetched_date") or record.get("posted") or "")[:10],
                             # Excel holds at most 32,767 characters in one cell.
                             "description": str(record.get("full_text") or "")[:32000]}
    if reason == "applied":
        entry |= _application_fields(cv, applied_on, note) | {"status": "Applied", "status_changed": now}
    data = _read_removed(output_dir)
    data[key] = entry
    _write_removed(output_dir, data)
    return key


APPLICATION_STATUSES = ("Applied", "Interview", "Rejected", "Offer", "Withdrawn")
APPLICATIONS_NAME = "applications.xlsx"
APPLICATION_COLUMNS = ("Status", "Applied on", "CV used", "Proposed CV", "Has a CV family", "Job title", "Employer", "Location",
                       "Link", "Job description", "Date found", "Note", "Status changed")


def applications(output_dir: str | Path) -> list[dict[str, Any]]:
    """The jobs the person applied for, newest first."""
    found = [{"key": key, **entry} for key, entry in _read_removed(output_dir).items()
             if entry.get("reason") == "applied" and not entry.get("restored")]
    return sorted(found, key=lambda entry: (str(entry.get("applied_on") or ""), str(entry.get("removed_at") or "")), reverse=True)


def update_application(output_dir: str | Path, key: str, status: str | None = None, cv: str | None = None,
                       note: str | None = None, applied_on: str | None = None) -> dict[str, Any]:
    """Change the status, the CV, the date or the note of one application."""
    data = _read_removed(output_dir)
    entry = data.get(key)
    if not entry or entry.get("reason") != "applied" or entry.get("restored"):
        raise ValueError("This application was not found.")
    if status is not None:
        if status not in APPLICATION_STATUSES:
            raise ValueError(f"The status must be one of {', '.join(APPLICATION_STATUSES)}.")
        if status != entry.get("status"):
            entry["status"], entry["status_changed"] = status, datetime.now().isoformat(timespec="seconds")
    fields = _application_fields(entry.get("cv", "") if cv is None else cv,
                                 entry.get("applied_on", "") if applied_on is None else applied_on,
                                 entry.get("note", "") if note is None else note)
    entry.update(fields)
    _write_removed(output_dir, data)
    return {"key": key, **entry}


def write_applications(output_dir: str | Path) -> Path:
    """Write applications.xlsx: one row per job taken off the list, applied for or not wanted, newest first, with
    the job's description, the proposed CV family, the CV used, the status and the dates."""
    path = Path(output_dir) / APPLICATIONS_NAME
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "JOBS"
    sheet.append(list(APPLICATION_COLUMNS))
    decided = [{"key": key, **entry} for key, entry in _read_removed(output_dir).items() if not entry.get("restored")]
    decided.sort(key=lambda entry: (str(entry.get("applied_on") or entry.get("removed_at") or ""),
                                    str(entry.get("removed_at") or "")), reverse=True)
    link = APPLICATION_COLUMNS.index("Link") + 1
    for entry in decided:
        applied = entry.get("reason") == "applied"
        proposed = str(entry.get("proposed_cv") or "")
        sheet.append([_safe(value) for value in (
            entry.get("status") if applied else REMOVED_REASONS.get(str(entry.get("reason")), entry.get("reason")),
            entry.get("applied_on") if applied else "", entry.get("cv") if applied else "",
            proposed or "none", "yes" if proposed else "no",
            entry.get("title"), entry.get("employer"), entry.get("location"), entry.get("url"), entry.get("description"),
            entry.get("found_on"), entry.get("note"), str(entry.get("status_changed") or "").replace("T", " "))])
        url = str(entry.get("url") or "")
        if url.startswith(("http://", "https://")):
            sheet.cell(sheet.max_row, link).hyperlink = url
            sheet.cell(sheet.max_row, link).style = "Hyperlink"
    _style_sheet(sheet, [12, 12, 30, 30, 10, 44, 30, 20, 40, 80, 12, 40, 18])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.stem}.tmp.xlsx")
    workbook.save(temporary)
    temporary.replace(path)
    return path


def restore_job(output_dir: str | Path, key: str) -> bool:
    """Put a removed job back on its list."""
    data = _read_removed(output_dir)
    if key not in data:
        return False
    data[key]["restored"] = True
    _write_removed(output_dir, data)
    return True


def _apply_removed(records: Iterable[dict[str, object]], removed: Mapping[str, Mapping[str, Any]]) -> None:
    for record in records:
        entry = removed.get(_record_key(record))
        if not entry:
            continue
        if entry.get("restored"):
            if record.get("_sheet") == "REMOVED":
                record["_sheet"] = entry.get("list") if entry.get("list") in SHEET_NAMES[:-1] else "REVIEW"
                if str(record.get("kill_reason") or "").startswith("REMOVED: "):
                    record["kill_reason"] = ""
            continue
        record["_sheet"] = "REMOVED"
        record["kill_reason"] = f"REMOVED: {REMOVED_REASONS.get(str(entry.get('reason')), entry.get('reason'))}"


def refresh_lists(output_dir: str | Path, keywords: Mapping[str, Any] | None = None, home: str = "") -> tuple[Path, Path]:
    """Write the two Excel lists again, so removed jobs move to the sheet REMOVED."""
    return _rebuild_master_pair(Path(output_dir), (), keywords, home)
