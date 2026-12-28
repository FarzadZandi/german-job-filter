"""Your decisions on the jobs found: one Excel file, one row per job you marked as applied or not wanted.

The page's two buttons under each job write here. A job marked again keeps its row; the row changes. The file is
written to a temporary file first and then put in place, so an interrupted save never damages it.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

TRACKER_NAME = "my_applications.xlsx"
SHEET = "Jobs"
STATUSES = {"applied": "Applied", "skipped": "Not wanted"}
COLUMNS = ("Job title", "Employer", "Location", "Link", "Job description", "Proposed CV", "Has a CV family",
           "Status", "Date found", "Date applied")
WIDTHS = (40, 30, 22, 40, 80, 30, 14, 12, 12, 12)


class TrackerBusy(OSError):
    """The file is open in Excel, so it cannot be saved."""


def tracker_path(output_dir: Path) -> Path:
    return Path(output_dir) / TRACKER_NAME


def _key(url: object) -> str:
    return str(url or "").strip()


def decided(output_dir: Path) -> dict[str, str]:
    """{link: status} of every job already marked."""
    path = tracker_path(output_dir)
    if not path.exists():
        return {}
    book = load_workbook(path, read_only=True)
    try:
        rows = book[SHEET].iter_rows(min_row=2, values_only=True) if SHEET in book.sheetnames else []
        link, status = COLUMNS.index("Link"), COLUMNS.index("Status")
        return {_key(row[link]): str(row[status] or "") for row in rows if row and _key(row[link])}
    finally:
        book.close()


def _new_book() -> Workbook:
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    sheet.append(COLUMNS)
    for number, width in enumerate(WIDTHS, start=1):
        cell = sheet.cell(1, number)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="174A6E")
        sheet.column_dimensions[get_column_letter(number)].width = width
    sheet.freeze_panes = "A2"
    return book


def mark(output_dir: Path, job: Mapping[str, Any], status: str, today: date | None = None) -> dict[str, Any]:
    """Write one job with its status ("applied" or "skipped"). ``job`` holds the job's row from the job lists:
    title, employer, location, url, full_text, primary_cv_family and fetched_date."""
    if status not in STATUSES:
        raise ValueError(f"Unknown status: {status}")
    url = _key(job.get("url"))
    if not url:
        raise ValueError("This job has no link, so it cannot be marked.")
    today = today or date.today()
    path = tracker_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    book = load_workbook(path) if path.exists() else _new_book()
    sheet = book[SHEET] if SHEET in book.sheetnames else book.create_sheet(SHEET)
    link_column = COLUMNS.index("Link") + 1
    row = next((number for number in range(2, sheet.max_row + 1)
                if _key(sheet.cell(number, link_column).value) == url), sheet.max_row + 1)
    old = {name: sheet.cell(row, number).value for number, name in enumerate(COLUMNS, start=1)}
    family = str(job.get("primary_cv_family") or "").strip()
    applied = status == "applied"
    values = {
        "Job title": job.get("title") or old["Job title"] or "",
        "Employer": job.get("employer") or old["Employer"] or "",
        "Location": job.get("location") or old["Location"] or "",
        "Link": url,
        # Excel holds at most 32,767 characters in one cell.
        "Job description": str(job.get("full_text") or old["Job description"] or "")[:32000],
        "Proposed CV": family or "none",
        "Has a CV family": "yes" if family else "no",
        "Status": STATUSES[status],
        "Date found": str(job.get("fetched_date") or old["Date found"] or "")[:10],
        # The first date it was marked as applied stays; "Not wanted" has no application date.
        "Date applied": (old["Date applied"] or today.isoformat()) if applied else "",
    }
    for number, name in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row, number, values[name])
        cell.alignment = Alignment(vertical="top", wrap_text=name in {"Job title", "Job description"})
    sheet.cell(row, link_column).hyperlink = url if url.startswith(("http://", "https://")) else None
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        book.save(temporary)
        os.replace(temporary, path)
    except PermissionError as error:
        raise TrackerBusy(f"Close {path.name} in Excel, then click again.") from error
    finally:
        book.close()
        temporary.unlink(missing_ok=True)
    return {"status": values["Status"], "file": str(path)}
