"""Accela Citizen Access (ACA): Manatee County, City of Bradenton, Sarasota County.

Flow per record type:
  1. open the Building search page (logging in first if the agency requires it)
  2. pick the record type, set the date range (if the agency's search has one)
  3. search, then either export the results CSV (date-filtered searches) or walk the
     newest-first result pages until we're past the lookback window
  4. for in-progress candidates, open the record's detail page for contractor, job value, etc.
"""
from __future__ import annotations

import csv
import io
import logging
import os
import re
from datetime import date, timedelta
from typing import Any

from ..geo import extract_zip
from ..models import RawPermit, parse_date, parse_money
from .base import Connector

log = logging.getLogger(__name__)

BASE = "https://aca-prod.accela.com"

GRID_JS = r"""
() => {
  const t = document.querySelector('table[id$=gdvPermitList]');
  if (!t) return null;
  const hdr = t.querySelector('tr.ACA_TabRow_Header');
  const heads = hdr ? [...hdr.querySelectorAll('th,td')].map(c => c.innerText.trim()) : [];
  const rows = [...t.querySelectorAll('tr.ACA_TabRow_Odd, tr.ACA_TabRow_Even')].map(tr => {
    const cells = [...tr.querySelectorAll(':scope > td')];
    const link = tr.querySelector('a[href*="CapDetail.aspx"]');
    return {cells: cells.map(c => c.innerText.trim()), href: link ? link.getAttribute('href') : null};
  });
  return {heads, rows};
}
"""

NON_CONTRACTOR_LICENSE = re.compile(r"code administrator|inspector|engineer|architect|private provider|"
                                    r"plans examiner|surveyor|designer", re.I)
LICENSE_LINE = re.compile(r"^(?P<type>[A-Za-z/&,.()' -]*?(?:Contractor|Administrator|Inspector|Engineer|Architect|"
                          r"Owner|Builder|Installer|Specialty|Plumber|Electrician|Provider|Residential|General|"
                          r"Roofing|Building)[A-Za-z/&,.()' -]*?)\s+(?P<num>[A-Z]{0,5}\d{3,}[A-Z0-9-]*)\s*$")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")


def _text_lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.replace("\xa0", " ").splitlines() if ln.strip()]


def parse_professionals(lines: list[str]) -> list[dict[str, str]]:
    """Split the 'Licensed Professional' area of a CapDetail page into individual people."""
    blocks: list[list[str]] = [[]]
    for ln in lines:
        if re.match(r"^\d+\)$", ln) or "Additional Licensed Professionals" in ln:
            if blocks[-1]:
                blocks.append([])
            continue
        blocks[-1].append(ln)
    out = []
    for b in blocks:
        if not b:
            continue
        pro: dict[str, str] = {"name": "", "company": "", "email": "", "phone": "", "license": "", "license_type": ""}
        first = b[0]
        em = EMAIL.search(first)
        if em:
            pro["email"] = em.group(0)
        pro["name"] = EMAIL.sub("", first).strip(" ,")
        if len(b) > 1 and not re.search(r"phone:|^\d", b[1], re.I) and not LICENSE_LINE.match(b[1]):
            pro["company"] = b[1]
        for i, ln in enumerate(b):
            if re.search(r"phone:", ln, re.I):
                val = ln.split(":", 1)[1].strip() or (b[i + 1] if i + 1 < len(b) else "")
                m = PHONE.search(val) or (re.search(r"\d{10}", val))
                if m and not pro["phone"]:
                    pro["phone"] = m.group(0)
            if not pro["email"]:
                em = EMAIL.search(ln)
                if em:
                    pro["email"] = em.group(0)
        for ln in reversed(b):
            m = LICENSE_LINE.match(ln)
            if m:
                pro["license_type"] = m.group("type").strip(" ,")
                pro["license"] = m.group("num")
                break
        out.append(pro)
    return out


def pick_contractor(pros: list[dict[str, str]]) -> dict[str, str] | None:
    for p in pros:
        if not NON_CONTRACTOR_LICENSE.search(p.get("license_type", "")):
            return p
    return pros[0] if pros else None


def _between(lines: list[str], start: str, stops: tuple[str, ...]) -> list[str]:
    out, on = [], False
    for ln in lines:
        if not on and ln.startswith(start):
            on = True
            rest = ln[len(start):].strip()
            if rest:
                out.append(rest)
            continue
        if on:
            if any(ln.startswith(s) for s in stops):
                break
            out.append(ln)
    return out


# "Number of Bathrooms: 2" / "Owner Performing Work?:" — the next field, not a value for a blank one.
_LABEL_LINE = re.compile(r"^[A-Za-z][\w /()?$#&'-]{1,48}:(\s|$)")


def _field(lines: list[str], *labels: str) -> str:
    for i, ln in enumerate(lines):
        for lab in labels:
            if ln.rstrip(": ").lower() == lab.lower() or ln.lower().startswith(lab.lower() + ":"):
                val = ln.split(":", 1)[1].strip() if ":" in ln else ""
                if not val and i + 1 < len(lines) and not _LABEL_LINE.match(lines[i + 1]):
                    val = lines[i + 1]
                return val
    return ""


def parse_detail_text(text: str) -> dict[str, Any]:
    """Pull useful fields out of an ACA CapDetail page's visible text."""
    lines = _text_lines(text)
    d: dict[str, Any] = {}
    d["status"] = _field(lines, "Record Status")
    loc = _between(lines, "Work Location", ("Record Details", "*"))
    d["address"] = loc[0].rstrip(" *") if loc else ""
    pro_lines = _between(lines, "Licensed Professional:", ("Project Description:", "Owner:", "More Details"))
    pros = parse_professionals(pro_lines)
    d["professionals"] = pros
    c = pick_contractor(pros)
    if c:
        d["contractor"] = c
    desc = _between(lines, "Project Description:", ("More Details", "Owner:", "Application Information"))
    d["description"] = " ".join(desc)
    owner = _between(lines, "Owner:", ("More Details", "Application Information", "Project Description:"))
    if owner:
        d["owner_name"] = owner[0]
    jv = _field(lines, "Applicant Job Value", "Job Value", "Job Value($)", "Valuation", "Construction Value",
                "Estimated Job Value", "Total Job Value", "Declared Valuation")
    d["job_value"] = parse_money(jv)
    squares = _field(lines, "Number of Squares", "Roof Squares", "Squares")
    hints = []
    if squares and re.match(r"^\d+(\.\d+)?$", squares):
        hints.append(f"{squares} squares")
    for mat in ("Tile", "Metal", "Shingle", "Membrane"):
        if _field(lines, mat).lower() == "yes":
            hints.append(f"{mat.lower()} roof" if mat != "Membrane" else "flat membrane roof")
    if _field(lines, "Owner Performing Work?").lower() == "yes":
        hints.append("owner-builder")
        d["owner_builder"] = True
    for lab in ("Type of Work", "Work Type", "Scope of Work", "Type of Improvement", "Square Footage",
                "Total Square Footage", "Sq Ft"):
        v = _field(lines, lab)
        if v and len(v) < 80 and v.lower() not in ("no", "n/a"):
            hints.append(f"{lab}: {v}")
    d["hints"] = hints
    return d


class AccelaConnector(Connector):
    needs_detail_for_category = False
    supports_refresh = True

    def __init__(self, key, scfg, cfg):
        super().__init__(key, scfg, cfg)
        self.agency = scfg["agency"]
        self.module = scfg.get("module", "Building")
        self.lookback = int(scfg.get("lookback_days", cfg.get("lookback_days", 30)))
        self.page = None
        self._logged_in = False

    # ---------------------------------------------------------------------------------
    @property
    def search_url(self) -> str:
        return f"{BASE}/{self.agency}/Cap/CapHome.aspx?module={self.module}&TabName={self.module}"

    def _login(self) -> None:
        user = os.environ.get(self.scfg.get("login_user_env", ""), "")
        pw = os.environ.get(self.scfg.get("login_password_env", ""), "")
        if not user or not pw:
            raise RuntimeError(f"{self.label} requires a Citizen Access login. Set the environment variables "
                               f"{self.scfg.get('login_user_env')} and {self.scfg.get('login_password_env')}.")
        p = self.page
        p.goto(f"{BASE}/{self.agency}/Login.aspx", wait_until="domcontentloaded", timeout=90_000)
        p.wait_for_timeout(3000)
        # Newer ACA renders the login box inside an Angular iframe ("login-panel").
        targets = [f for f in p.frames if "login" in f.url.lower()] + [p.main_frame]
        for fr in targets:
            u = fr.locator("input[type=text], input[type=email], input[name*=user i], input[id*=user i]").first
            pwd = fr.locator("input[type=password]").first
            if u.count() and pwd.count():
                u.fill(user)
                pwd.fill(pw)
                btn = fr.locator("button[type=submit], button:has-text('Sign In'), button:has-text('Login'), "
                                 "a:has-text('Sign In'), input[type=submit]").first
                btn.click()
                p.wait_for_timeout(6000)
                break
        else:
            raise RuntimeError("Could not find the login form on the Accela login page")
        if "Login.aspx" in p.url:
            p.wait_for_timeout(4000)
        if "Login.aspx" in p.url:
            raise RuntimeError("Accela login failed (still on login page). Check username/password.")
        self._logged_in = True

    def _open_search(self) -> None:
        p = self.page
        p.goto(self.search_url, wait_until="domcontentloaded", timeout=90_000)
        if "Login.aspx" in p.url:
            if self._logged_in:
                raise RuntimeError("Accela session expired")
            self._login()
            p.goto(self.search_url, wait_until="domcontentloaded", timeout=90_000)
        p.wait_for_selector("[id$=btnNewSearch]", timeout=60_000)

    def _set_date(self, suffix: str, value: str) -> bool:
        sel = f"[id$=generalSearchForm_{suffix}]"
        if not self.page.locator(sel).count():
            return False
        # ACA's masked date inputs mangle typed/filled text; setting the value directly works.
        self.page.eval_on_selector(sel, """(el, v) => { el.value = v;
            el.dispatchEvent(new Event('change', {bubbles: true})); el.dispatchEvent(new Event('blur')); }""", value)
        return True

    def _search(self, record_type: str | None, start: date | None, end: date | None) -> str:
        """Run a search; returns 'grid', 'detail' (single hit redirect) or 'none'."""
        p = self.page
        self._open_search()
        if record_type:
            opts = p.eval_on_selector_all("[id$=generalSearchForm_ddlGSPermitType] option", "os => os.map(o => o.text.trim())")
            if record_type not in opts:
                log.warning("%s: record type %r not offered by portal; skipping", self.label, record_type)
                return "none"
            p.select_option("[id$=generalSearchForm_ddlGSPermitType]", label=record_type)
            p.wait_for_load_state("networkidle", timeout=30_000)
            p.wait_for_timeout(1200)
        if start and end:
            ok1 = self._set_date("txtGSStartDate", start.strftime("%m/%d/%Y"))
            ok2 = self._set_date("txtGSEndDate", end.strftime("%m/%d/%Y"))
            if not (ok1 and ok2):
                log.info("%s: no date fields on search form", self.label)
        p.click("[id$=btnNewSearch]")
        for _ in range(90):
            p.wait_for_timeout(1000)
            if "CapDetail.aspx" in p.url:
                return "detail"
            if p.locator("table[id$=gdvPermitList] tr.ACA_TabRow_Odd").count():
                return "grid"
            body = p.inner_text("body")
            if re.search(r"no records|returned no results|0 record", body, re.I):
                return "none"
            if "Error.aspx" in p.url or "An error has occurred" in body:
                raise RuntimeError(f"Portal error: {body[body.find('An error'):][:200]}")
        raise TimeoutError("Search results never appeared")

    def _rows_from_grid(self, data: dict) -> list[dict[str, str]]:
        heads = [h.strip() for h in data["heads"]]
        out = []
        for r in data["rows"]:
            cells = r["cells"]
            # Grid has a leading checkbox/blank column on some agencies; align from the right if needed.
            if heads and len(cells) == len(heads):
                rec = dict(zip(heads, cells))
            else:
                off = len(cells) - len(heads)
                rec = dict(zip(heads, cells[off:] if off > 0 else cells))
            rec["_href"] = r.get("href") or ""
            out.append(rec)
        return out

    def _walk_grid(self, cutoff: date, max_pages: int) -> list[dict[str, str]]:
        p = self.page
        rows: list[dict[str, str]] = []
        for page_no in range(max_pages):
            data = p.evaluate(GRID_JS)
            if not data:
                break
            page_rows = self._rows_from_grid(data)
            rows.extend(page_rows)
            dates = [parse_date(r.get("Date", "")) for r in page_rows]
            dates = [d for d in dates if d]
            if dates and min(dates) < cutoff:
                break
            nxt = p.locator("table[id$=gdvPermitList] a:has-text('Next')")
            if not nxt.count():
                break
            first_before = page_rows[0].get("Record Number") if page_rows else None
            nxt.first.click()
            for _ in range(30):
                p.wait_for_timeout(700)
                d2 = p.evaluate(GRID_JS)
                if d2 and d2["rows"] and self._rows_from_grid(d2)[0].get("Record Number") != first_before:
                    break
            self.polite_pause(0.3, 0.9)
        return rows

    def _export_csv(self) -> list[dict[str, str]] | None:
        p = self.page
        btn = p.locator("[id$=btnExport]")
        if not btn.count():
            return None
        try:
            with p.expect_download(timeout=180_000) as dl_info:
                btn.first.click()
            path = dl_info.value.path()
            with open(path, encoding="utf-8-sig", errors="replace") as fh:
                return list(csv.DictReader(fh))
        except Exception as e:  # big exports can time out: fall back to paging the grid
            log.warning("%s: CSV export failed (%s); falling back to grid", self.label, e)
            return None

    def _to_raw(self, r: dict[str, str]) -> RawPermit | None:
        rid = (r.get("Record Number") or r.get("Permit Number") or "").strip()
        if not rid:
            return None
        addr = (r.get("Address") or "").strip()
        href = r.get("_href") or ""
        return RawPermit(
            source=self.key, record_id=rid, jurisdiction=self.label,
            record_type=(r.get("Record Type") or "").strip(),
            status_raw=(r.get("Status") or "").strip(),
            applied_date=parse_date(r.get("Date")),
            address=addr, zip=extract_zip(addr),
            description=(r.get("Description") or "").strip(),
            project_name=(r.get("Project Name") or "").strip(),
            detail_url=(BASE + href) if href.startswith("/") else href,
            raw={k: v for k, v in r.items() if not k.startswith("_")},
        )

    # ---------------------------------------------------------------------------------
    def list_records(self) -> list[RawPermit]:
        self.page = self.context.new_page()
        end = date.today()
        start = end - timedelta(days=self.lookback)
        walk_to = max(start, self.since) if self.since else start
        types = self.scfg.get("record_types") or [None]
        use_dates = bool(self.scfg.get("use_date_filter", True))
        max_pages = int(self.scfg.get("max_pages_per_type", 15))
        found: dict[str, RawPermit] = {}
        for rt in types:
            try:
                kind = self._search(rt, start if use_dates else None, end if use_dates else None)
            except Exception as e:
                log.warning("%s: search for %s failed: %s", self.label, rt or "all", e)
                continue
            rows: list[dict[str, str]] = []
            if kind == "grid":
                exported = self._export_csv() if use_dates else None
                rows = exported if exported is not None else self._walk_grid(walk_to, max_pages)
            elif kind == "detail":
                rp = self._detail_from_current_page(None)
                if rp:
                    found[rp.record_id] = rp
            n = 0
            for r in rows:
                rp = self._to_raw(r)
                if rp and (rp.applied_date is None or rp.applied_date >= start):
                    found[rp.record_id] = rp
                    n += 1
            log.info("%s: %s → %d rows in window", self.label, rt or "all types", n)
            self.polite_pause()
        return list(found.values())

    def _detail_from_current_page(self, base: RawPermit | None) -> RawPermit | None:
        p = self.page
        p.wait_for_timeout(1500)
        # Expand "More Details", every collapsed section inside it, and additional licensed professionals.
        # Done in-page with JS: Playwright's click() waits on hidden links, which is very slow here.
        expand_js = """() => {
            const md = document.getElementById('lnkMoreDetail');
            if (md && (md.title || '').startsWith('Expand')) md.click();
            document.querySelectorAll("a[title^='Expand']").forEach(a => { try { a.click(); } catch (e) {} });
            [...document.querySelectorAll('a')].filter(a => /View Additional Licensed Professionals/.test(a.textContent))
                .forEach(a => { try { a.click(); } catch (e) {} });
        }"""
        try:
            p.evaluate(expand_js)
            p.wait_for_timeout(1200)
            p.evaluate(expand_js)   # sections inside "More Details" only exist once it is open
            p.wait_for_timeout(800)
        except Exception as e:
            log.debug("expand failed: %s", e)
        text = p.inner_text("body")
        d = parse_detail_text(text)
        m = re.search(r"Record\s+([A-Z0-9-]+)\s*:\s*\n?\s*(.+)", text)
        rid = base.record_id if base else (m.group(1) if m else "")
        if not rid:
            return None
        rp = base or RawPermit(source=self.key, record_id=rid, jurisdiction=self.label,
                               record_type=(m.group(2).strip() if m else ""))
        rp.status_raw = d.get("status") or rp.status_raw
        if d.get("address"):
            rp.address = d["address"]
            rp.zip = extract_zip(d["address"]) or rp.zip
        desc = d.get("description") or rp.description
        if d.get("hints"):
            desc = f"{desc} [{'; '.join(d['hints'])}]"
        rp.description = desc
        rp.job_value = d.get("job_value") or rp.job_value
        c = d.get("contractor")
        if c:
            rp.contractor_name = c.get("name", "")
            rp.contractor_company = c.get("company", "")
            rp.contractor_phone = c.get("phone", "")
            rp.contractor_email = c.get("email", "")
            rp.contractor_license = " ".join(x for x in (c.get("license_type"), c.get("license")) if x)
        if d.get("owner_builder") and not rp.contractor_company:
            rp.contractor_company = "OWNER-BUILDER"
        if d.get("owner_name"):
            rp.owner_name = d["owner_name"]
        rp.detail_url = p.url
        rp.raw = {**rp.raw, "professionals": d.get("professionals", [])}
        return rp

    def fetch_detail(self, rp: RawPermit) -> RawPermit | None:
        if "TMP" in rp.record_id.upper() and not rp.detail_url:
            return rp   # temporary applications have no public detail page; keep the list data
        p = self.page or self.context.new_page()
        self.page = p
        if rp.detail_url and "CapDetail.aspx" in rp.detail_url:
            p.goto(rp.detail_url, wait_until="domcontentloaded", timeout=90_000)
            if "Login.aspx" in p.url:
                self._login()
                p.goto(rp.detail_url, wait_until="domcontentloaded", timeout=90_000)
        else:
            self._open_search()
            p.fill("[id$=generalSearchForm_txtGSPermitNumber]", rp.record_id)
            p.click("[id$=btnNewSearch]")
            try:
                p.wait_for_url(re.compile("CapDetail"), timeout=25_000)
            except Exception:
                # Temporary (TMP) applications have no public detail page.
                return None
        out = self._detail_from_current_page(rp)
        self.polite_pause()
        return out
