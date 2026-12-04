"""CentralSquare eTRAKiT (City of Venice). EXPERIMENTAL.

Venice requires a (free) public eTRAKiT account to search permits, so this connector could not be
tested end-to-end while it was being built. The login form IDs below were observed on the live site.
After logging in it runs the permit search configured in config.yaml:

    search_by: "Applied"        # text of the "Search By" dropdown option to use
    operator: "Greater Than"    # text of the operator option (falls back to the first option)
    search_value: "{start}"     # {start} is replaced with the lookback start date (MM/DD/YYYY)

If the search form doesn't match, the run fails with a message listing the options the portal
actually offers, so you can fix config.yaml without touching code. Fallback: export a CSV from
eTRAKiT and upload it on the Import page.
"""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta

from ..geo import extract_zip
from ..models import RawPermit, parse_date
from .base import Connector

log = logging.getLogger(__name__)

ROWS_JS = r"""
() => {
  const t = document.querySelector('table[id*=rgSearchRslts]');
  if (!t) return null;
  const heads = [...t.querySelectorAll('thead th')].map(th => th.innerText.trim());
  const rows = [...t.querySelectorAll('tbody tr.rgRow, tbody tr.rgAltRow')].map(tr =>
      [...tr.querySelectorAll('td')].map(td => td.innerText.trim()));
  return {heads, rows};
}
"""


class ETrakitConnector(Connector):
    def list_records(self) -> list[RawPermit]:
        base = self.scfg["base_url"].rstrip("/")
        user = os.environ.get(self.scfg.get("login_user_env", ""), "")
        pw = os.environ.get(self.scfg.get("login_password_env", ""), "")
        if not user or not pw:
            raise RuntimeError(f"{self.label}: set {self.scfg.get('login_user_env')} / "
                               f"{self.scfg.get('login_password_env')} (free eTRAKiT public account).")
        p = self.context.new_page()
        p.goto(f"{base}/login.aspx?lt=either&rd=~/Search/permit.aspx", wait_until="domcontentloaded", timeout=90_000)
        p.fill("#cplMain_txtPublicUserName", user)
        p.fill("#cplMain_txtPublicPassword", pw)
        p.click("#cplMain_btnPublicLogin")
        p.wait_for_timeout(5000)
        if "login.aspx" in p.url.lower():
            p.goto(f"{base}/Search/permit.aspx", wait_until="domcontentloaded", timeout=90_000)
            if "login.aspx" in p.url.lower():
                raise RuntimeError(f"{self.label}: eTRAKiT login failed")
        else:
            p.goto(f"{base}/Search/permit.aspx", wait_until="domcontentloaded", timeout=90_000)

        start = date.today() - timedelta(days=int(self.cfg.get("lookback_days", 30)))
        by_sel = "select[id*=ddSearchBy]"
        op_sel = "select[id*=ddSearchOper]"
        if not p.locator(by_sel).count():
            raise RuntimeError(f"{self.label}: permit search form not found at {p.url}")
        by_opts = p.eval_on_selector_all(f"{by_sel} option", "os => os.map(o => o.text.trim())")
        want = self.scfg.get("search_by", "Applied").lower()
        pick = next((o for o in by_opts if want in o.lower()), None)
        if not pick:
            raise RuntimeError(f"{self.label}: no 'Search By' option containing {want!r}. Options: {by_opts}")
        p.select_option(by_sel, label=pick)
        p.wait_for_timeout(1500)
        if p.locator(op_sel).count():
            op_opts = p.eval_on_selector_all(f"{op_sel} option", "os => os.map(o => o.text.trim())")
            op_want = self.scfg.get("operator", "Greater Than").lower()
            op = next((o for o in op_opts if op_want in o.lower()), op_opts[0] if op_opts else None)
            if op:
                p.select_option(op_sel, label=op)
        value = self.scfg.get("search_value", "{start}").format(start=start.strftime("%m/%d/%Y"))
        p.fill("input[id*=txtSearchString]", value)
        p.click("input[id*=btnSearch], a[id*=btnSearch]")
        p.wait_for_timeout(6000)

        out: dict[str, RawPermit] = {}
        for _ in range(int(self.scfg.get("max_pages", 20))):
            data = p.evaluate(ROWS_JS)
            if not data or not data["rows"]:
                break
            heads = [h.lower() for h in data["heads"]]
            for cells in data["rows"]:
                rec = dict(zip(heads, cells))
                rid = rec.get("permit #") or rec.get("permit number") or rec.get("permit no") or (cells[0] if cells else "")
                if not rid:
                    continue
                addr = rec.get("address") or rec.get("site address") or ""
                out[rid] = RawPermit(
                    source=self.key, record_id=rid, jurisdiction=self.label,
                    record_type=rec.get("permit type") or rec.get("type") or "",
                    status_raw=rec.get("status") or "", applied_date=parse_date(rec.get("applied") or rec.get("applied date")),
                    address=addr, city="VENICE", zip=extract_zip(addr),
                    description=rec.get("description") or rec.get("project description") or "",
                    raw=rec,
                )
            nxt = p.locator("input.rgPageNext, a.rgPageNext")
            if not nxt.count():
                break
            nxt.first.click()
            p.wait_for_timeout(3000)
        return list(out.values())
