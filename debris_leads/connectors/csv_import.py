"""Generic CSV import: for portals we can't automate (Palmetto's BS&A, Venice, public-records
responses, or any export you download yourself). Columns are matched by common header names."""
from __future__ import annotations

import csv
import glob
import io
from pathlib import Path
from typing import Iterable

from ..geo import extract_zip
from ..models import RawPermit, parse_date, parse_money
from .base import Connector

ALIASES: dict[str, list[str]] = {
    "record_id": ["record number", "permit number", "permit #", "permit no", "permit no.", "application id",
                  "application number", "case number", "record id", "permit", "permit_number", "permitnum"],
    "record_type": ["record type", "permit type", "type", "application type", "work class", "permit_type"],
    "status_raw": ["status", "permit status", "record status", "application status", "current status"],
    "applied_date": ["date", "applied date", "application date", "date applied", "applied", "submitted date",
                     "file date", "opened", "open date", "created"],
    "address": ["address", "site address", "location", "work location", "property address", "parcel address"],
    "city": ["city"],
    "zip": ["zip", "zip code", "zipcode", "postal code"],
    "description": ["description", "work description", "project description", "scope", "scope of work", "notes"],
    "project_name": ["project name", "project"],
    "work_type": ["work type", "subtype", "sub type", "work class"],
    "job_value": ["job value", "valuation", "value", "construction value", "total construction amt", "est value",
                  "estimated value", "declared value"],
    "contractor_name": ["contractor name", "contractor", "licensed professional", "applicant"],
    "contractor_company": ["contractor company", "company", "business name", "contractor business"],
    "contractor_phone": ["contractor phone", "phone", "applicant phone"],
    "contractor_email": ["contractor email", "email"],
    "contractor_license": ["license", "license number", "contractor license", "state license"],
    "owner_name": ["owner", "owner name", "property owner"],
}


def _match_columns(headers: list[str], overrides: dict[str, str] | None = None) -> dict[str, str]:
    norm = {h.strip().lower(): h for h in headers}
    out: dict[str, str] = {}
    for field, names in ALIASES.items():
        if overrides and field in overrides and overrides[field] in headers:
            out[field] = overrides[field]
            continue
        for n in names:
            if n in norm:
                out[field] = norm[n]
                break
    return out


def rows_to_permits(rows: Iterable[dict[str, str]], headers: list[str], source: str, jurisdiction: str,
                    overrides: dict[str, str] | None = None) -> list[RawPermit]:
    cols = _match_columns(headers, overrides)
    if "record_id" not in cols:
        raise ValueError(f"Couldn't find a permit/record number column in: {headers}")
    out = []
    for r in rows:
        g = lambda f: (r.get(cols[f]) or "").strip() if f in cols else ""  # noqa: E731
        rid = g("record_id")
        if not rid:
            continue
        addr = g("address")
        out.append(RawPermit(
            source=source, record_id=rid, jurisdiction=jurisdiction, record_type=g("record_type"),
            status_raw=g("status_raw"), applied_date=parse_date(g("applied_date")), address=addr,
            city=g("city"), zip=(g("zip")[:5] or extract_zip(addr)), description=g("description"),
            project_name=g("project_name"), work_type=g("work_type"), job_value=parse_money(g("job_value")),
            contractor_name=g("contractor_name"), contractor_company=g("contractor_company"),
            contractor_phone=g("contractor_phone"), contractor_email=g("contractor_email"),
            contractor_license=g("contractor_license"), owner_name=g("owner_name"),
            detail_fetched=True, raw=dict(r),
        ))
    return out


def parse_csv_text(text: str, source: str, jurisdiction: str, overrides: dict[str, str] | None = None) -> list[RawPermit]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    rows = list(reader)
    return rows_to_permits(rows, reader.fieldnames or [], source, jurisdiction, overrides)


class CsvConnector(Connector):
    uses_browser = False

    def list_records(self) -> list[RawPermit]:
        out: list[RawPermit] = []
        for path in sorted(glob.glob(str(self.scfg["path"]))):
            text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
            out.extend(parse_csv_text(text, self.key, self.label, self.scfg.get("columns")))
        return out
