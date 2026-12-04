"""City of Sarasota: Mitchell Humphrey "FTG" Citizen Services Portal (ftgportal.sarasotafl.gov).

The list page (open permits, last 30 days) has no description, so every in-progress row gets its
detail page read once to see the work type, description, value, contractor and review status.
"""
from __future__ import annotations

import html
import logging
import re
from urllib.parse import quote

from ..models import RawPermit, parse_date, parse_money
from .base import Connector

log = logging.getLogger(__name__)

BASE = "https://ftgportal.sarasotafl.gov/permits/"

ROW_RE = re.compile(
    r'<a[^>]+href="(Inquiry\.aspx\?[^"]+)"[^>]*>([^<]+)</a></td>\s*'
    r"<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>",
    re.S,
)
NEXT_RE = re.compile(r'<a[^>]+href="([^"]*page=\d+[^"]*)"[^>]*>\s*Next Page', re.I)


def parse_list(page_html: str) -> list[dict[str, str]]:
    out = []
    for href, app_id, typ, sub, applied, status, addr in ROW_RE.findall(page_html):
        out.append({
            "href": html.unescape(href), "app_id": app_id.strip(), "type": html.unescape(typ).strip(),
            "subtype": html.unescape(sub).strip(), "applied": applied.strip(),
            "status": html.unescape(status).strip(), "address": html.unescape(addr).strip(),
        })
    return out


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.replace("\xa0", " ").splitlines() if ln.strip() and ln.strip() != "﻿"]


def _val(lines: list[str], label: str, start: int = 0, stop: int | None = None) -> str:
    stop = len(lines) if stop is None else stop
    for i in range(start, stop):
        if lines[i] == label or lines[i].startswith(label + " "):
            rest = lines[i][len(label):].strip()
            if rest:
                return rest
            if i + 1 < len(lines) and not lines[i + 1].endswith(":"):
                return lines[i + 1]
            return ""
    return ""


def _idx(lines: list[str], marker: str, start: int = 0) -> int:
    for i in range(start, len(lines)):
        if lines[i].startswith(marker):
            return i
    return -1


def parse_detail(text: str) -> dict[str, str]:
    L = _lines(text)
    i0 = max(0, _idx(L, "Inquiry Results"))
    d = {
        "app_id": _val(L, "Application ID:", i0),
        "permit_no": _val(L, "Permit Number:", i0),
        "applied": _val(L, "Date Applied:", i0),
        "issued": _val(L, "Date Issued:", i0),
        "address": _val(L, "Parcel Address:", i0),
        "city": _val(L, "City:", i0),
        "zip": _val(L, "Zip Code:", i0),
        "work_type": _val(L, "Work Type:", i0),
        "description": _val(L, "Work Description:", i0),
        "value": _val(L, "Total Construction Amt:", i0),
        "sqft": _val(L, "Floor Area (sqft):", i0) or _val(L, "Sq_ft:", i0),
    }
    o = _idx(L, "Owner Information", i0)
    if o >= 0:
        d["owner_name"] = _val(L, "Name:", o, o + 12)
        d["owner_phone"] = _val(L, "Phone:", o, o + 12)
    c = _idx(L, "Primary Contractor Information", i0)
    if c >= 0:
        d["contractor_license"] = _val(L, "State Cert/Reg #:", c, c + 20)
        d["contractor_name"] = _val(L, "Name:", c, c + 20)
        d["contractor_company"] = _val(L, "Company:", c, c + 20)
        d["contractor_phone"] = _val(L, "Phone:", c, c + 20)
    # Review steps: "<Department>", "Status:", "<status>", "Received:", "<date>"
    r = _idx(L, "Review", max(c, i0))
    steps = []
    if r >= 0:
        for j in range(r + 1, min(len(L) - 2, r + 120)):
            if L[j] == "Status:" and j >= 1:
                dept = L[j - 1]
                st = L[j + 1] if not L[j + 1].endswith(":") else ""
                if st and dept not in ("Status:",):
                    steps.append(f"{dept}: {st}")
            if L[j].startswith("Powered By"):
                break
    d["review_steps"] = "; ".join(steps)
    return d


class SarasotaCityConnector(Connector):
    needs_detail_for_category = True

    def __init__(self, key, scfg, cfg):
        super().__init__(key, scfg, cfg)
        self.page = None

    def _list_url(self, type_guid: str) -> str:
        defaults = f"&type={type_guid}&status=1&reportedon={self.scfg.get('reported_on', 'D30')}"
        return f"{BASE}SearchResults.aspx?&microapp=c&searchDefaults={quote(defaults, safe='')}"

    def list_records(self) -> list[RawPermit]:
        self.page = self.context.new_page()
        p = self.page
        out: dict[str, RawPermit] = {}
        for type_name, guid in (self.scfg.get("case_types") or {}).items():
            url = self._list_url(guid)
            for page_no in range(int(self.scfg.get("max_pages", 25))):
                p.goto(url, wait_until="domcontentloaded", timeout=90_000)
                body = p.content()
                rows = parse_list(body)
                for r in rows:
                    rp = RawPermit(
                        source=self.key, record_id=r["app_id"], jurisdiction=self.label,
                        record_type=f"{type_name} / {r['subtype']}".strip(" /"),
                        status_raw=r["status"], applied_date=parse_date(r["applied"]),
                        address=r["address"], city="SARASOTA",
                        detail_url=BASE + r["href"].split("&searchDefaults")[0],
                        raw={"list": r},
                    )
                    out[rp.record_id] = rp
                m = NEXT_RE.search(body)
                if not m or not rows:
                    break
                nxt = html.unescape(m.group(1))
                url = nxt if nxt.startswith("http") else "https://ftgportal.sarasotafl.gov" + nxt
                self.polite_pause(0.5, 1.2)
            log.info("%s: %s → %d open records so far", self.label, type_name, len(out))
        return list(out.values())

    def fetch_detail(self, rp: RawPermit) -> RawPermit | None:
        p = self.page or self.context.new_page()
        self.page = p
        p.goto(rp.detail_url, wait_until="domcontentloaded", timeout=90_000)
        try:
            p.wait_for_function("document.body.innerText.includes('Work Description')", timeout=45_000)
        except Exception:
            log.warning("%s: detail for %s never loaded", self.label, rp.record_id)
            return None
        d = parse_detail(p.inner_text("body"))
        rp.work_type = d.get("work_type", "")
        rp.description = d.get("description", "")
        if d.get("sqft") and d["sqft"] not in ("0",):
            rp.description += f" [{d['sqft']} sq ft]"
        rp.job_value = parse_money(d.get("value"))
        rp.zip = (d.get("zip") or "")[:5] or rp.zip
        rp.city = d.get("city") or rp.city
        rp.address = d.get("address") or rp.address
        rp.owner_name = d.get("owner_name", "")
        rp.owner_phone = d.get("owner_phone", "")
        rp.contractor_name = d.get("contractor_name", "")
        rp.contractor_company = d.get("contractor_company", "")
        rp.contractor_phone = d.get("contractor_phone", "")
        rp.contractor_license = d.get("contractor_license", "")
        rp.review_steps = d.get("review_steps", "")
        if d.get("issued"):
            rp.raw["issued"] = d["issued"]
        self.polite_pause(0.6, 1.5)
        return rp
