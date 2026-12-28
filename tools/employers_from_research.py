"""Build jobfilter/data/employers.csv from a research table of career portals (one row per employer).

    python tools/employers_from_research.py german_career_portals.csv

The research table has the columns company, group_or_parent, sector, hq_city, portal_url, ats, ats_host,
ats_site_or_token and notes. Each employer gets a status:
  searched          the app reads its portal itself (Workday, SuccessFactors, Personio, Greenhouse, SmartRecruiters)
  own career page   a plain list page: the person can add it to their own career pages
  not readable yet  the portal builds its list with JavaScript and has no known public feed
  no list found     the research found no public job list
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path
from urllib.parse import urlsplit

TARGET = Path(__file__).resolve().parents[1] / "jobfilter" / "data" / "employers.csv"
COLUMNS = ("company", "group", "sector", "hq_city", "status", "reader", "host", "token", "portal_url", "note")
READ = {"workday", "successfactors", "personio", "greenhouse", "smartrecruiters", "lever", "ashby"}
PLAIN = {"guidecom", "helix", "softgarden", "rexx", "d.vinci", "umantis", "onlyfy", "concludis", "perbility", "jobbase"}
SCRIPTED = {"phenom", "avature", "radancy", "eightfold", "oracle_recruiting_cloud", "cornerstone", "icims", "taleo"}
# Two employers sharing one portal: the group's row reads it once.
SAME_PORTAL = {"RTL Group": "Bertelsmann"}
# What a live test of every portal showed (2026-12-28), where it differs from the research table.
TESTED = {
    **dict.fromkeys(("Bertelsmann", "Deutsche Kreditbank (DKB)", "DEUTZ", "Fraport", "HENSOLDT", "Knorr-Bremse",
                     "Nemetschek", "Rational", "Schaeffler", "Schwarz Produktion", "TRATON", "TÜV Süd",
                     "Wacker Chemie", "Würth Group"),
                    ("not readable yet", "SuccessFactors site that loads its list with JavaScript; its data address "
                                         "is closed to programs in robots.txt.")),
    "BASF": ("not readable yet", "The search page's certificate does not match its address."),
    "Bosch": ("not readable yet", "SmartRecruiters' data address is closed to programs in robots.txt."),
    **dict.fromkeys(("Kaufland", "Lidl", "E.ON"),
                    ("own career page", "Not a SuccessFactors search page; try it as one of your own career pages.")),
}


def _row(raw: dict[str, str]) -> dict[str, str]:
    ats = (raw.get("ats") or "").strip().casefold()
    url = (raw.get("portal_url") or "").strip()
    host = (raw.get("ats_host") or urlsplit(url).hostname or "").strip().casefold()
    token = (raw.get("ats_site_or_token") or "").strip()
    row = {"company": raw["company"].strip(), "group": (raw.get("group_or_parent") or "").strip(),
           "sector": (raw.get("sector") or "").strip(), "hq_city": (raw.get("hq_city") or "").strip(),
           "status": "", "reader": "", "host": "", "token": "", "portal_url": url, "note": ""}
    if row["company"] in TESTED:
        status, note = TESTED[row["company"]]
        row.update(status=status, note=note)
    elif row["company"] in SAME_PORTAL:
        row.update(status="own career page", note=f"Same portal as {SAME_PORTAL[row['company']]}, which is searched.")
    elif ats in READ and url:
        if ats == "workday":
            site = next((part for part in urlsplit(url).path.split("/") if part and not _locale(part)), token)
            token = f"{host.split('.')[0]}/{site}"
        elif ats == "successfactors":
            token = host
        row.update(status="searched", reader=ats, host=host, token=token)
    elif ats in PLAIN and url:
        row.update(status="own career page", note=f"{ats} list page; add it to your own career pages.")
    elif ats in SCRIPTED:
        row.update(status="not readable yet", note=f"{ats} portal: the list is built with JavaScript and has no public feed.")
    elif url:
        row.update(status="own career page", note="System not identified; try it as one of your own career pages.")
    else:
        row.update(status="no list found", note="No public job list was found.")
    return row


def _locale(part: str) -> bool:
    return len(part) == 5 and part[2] == "-" and part[:2].isalpha() and part[3:].isalpha()


def main(source: str) -> int:
    with open(source, encoding="utf-8-sig", newline="") as handle:
        rows = [_row(raw) for raw in csv.DictReader(handle) if (raw.get("company") or "").strip()]
    with open(TARGET, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, COLUMNS)
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda row: (row["status"] != "searched", row["company"].casefold())))
    print(f"{len(rows)} employers, {sum(row['status'] == 'searched' for row in rows)} searched: {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
