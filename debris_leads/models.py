from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass
class RawPermit:
    """One permit/application as scraped from a portal, before scoring."""
    source: str
    record_id: str
    jurisdiction: str = ""
    record_type: str = ""
    status_raw: str = ""
    applied_date: date | None = None
    address: str = ""
    city: str = ""
    zip: str | None = None
    description: str = ""
    project_name: str = ""
    work_type: str = ""
    job_value: float | None = None
    contractor_name: str = ""
    contractor_company: str = ""
    contractor_phone: str = ""
    contractor_email: str = ""
    contractor_license: str = ""
    owner_name: str = ""
    owner_phone: str = ""
    detail_url: str = ""
    review_steps: str = ""
    detail_fetched: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_date(s: str | None) -> date | None:
    if not s:
        return None
    s = s.strip()
    for cand in (s, s.split(" ")[0], s.split("T")[0]):
        for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%m-%d-%Y", "%b %d, %Y"):
            try:
                return datetime.strptime(cand, fmt).date()
            except ValueError:
                continue
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return None


def parse_money(s: str | None) -> float | None:
    if s is None:
        return None
    m = re.search(r"-?\$?\s*([\d,]+(?:\.\d+)?)", str(s))
    if not m:
        return None
    try:
        v = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return v if v > 0 else None


def normalize_phone(s: str | None) -> str:
    if not s:
        return ""
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return s.strip()
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"


def contractor_key(company: str | None, name: str | None) -> str:
    base = (company or name or "").upper()
    base = re.sub(r"[^A-Z0-9 ]", " ", base)
    base = re.sub(r"\b(INC|LLC|CORP|CORPORATION|CO|COMPANY|LTD|LLP|PA|THE|OF|FLORIDA|FL)\b", " ", base)
    return re.sub(r"\s+", " ", base).strip()
