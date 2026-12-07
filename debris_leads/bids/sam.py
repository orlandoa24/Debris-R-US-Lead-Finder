"""SAM.gov: federal contract opportunities (official API).

Get a free key: sign in at sam.gov → Account Details → Public API Key. Put it in .env as SAM_API_KEY.

A key from an account with no role at a registered entity gets only 10 requests a day (1,000 once the
account has a role), so we make as few as possible: one search for every Florida notice posted since the
last check (paged, at most `max_requests`), once a day, and do the matching ourselves with score_bid
(title words, NAICS codes, location). Federal work nearby is rare but not zero (VA, Army Corps,
National Guard, FEMA-related debris), and set-asides favor small firms.
"""
from __future__ import annotations

import json
import logging
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any, Iterator

from .store import Bid

log = logging.getLogger(__name__)
URL = "https://api.sam.gov/opportunities/v2/search"
PTYPES = "o,k,p,r"   # solicitation, combined synopsis/solicitation, presolicitation, sources sought


def _ssl() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    bundle = "/root/.ccr/ca-bundle.crt"
    if os.path.exists(bundle):
        ctx.load_verify_locations(bundle)
    return ctx


class RateLimited(RuntimeError):
    pass


def _get(params: dict[str, Any], key: str) -> dict:
    q = urllib.parse.urlencode({**params, "api_key": key})
    req = urllib.request.Request(f"{URL}?{q}", headers={"Accept": "application/json", "User-Agent": "debris-leads/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60, context=_ssl()) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RateLimited("SAM.gov daily request limit reached; it resets tomorrow. Keys get 10 requests a day "
                              "until your SAM.gov account has a role at your registered business, then 1,000.") from e
        if e.code in (401, 403):
            raise RuntimeError(f"SAM.gov refused the API key (HTTP {e.code}). Check SAM_API_KEY; keys expire every 90 days "
                               "and are renewed on sam.gov → Account Details.") from e
        raise


def _iso(s: str | None) -> str:
    if not s:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s[:25], fmt).replace(tzinfo=None).isoformat(timespec="minutes")
        except ValueError:
            continue
    return s[:16]


def parse_opportunity(o: dict) -> Bid:
    pop = o.get("placeOfPerformance") or {}
    city = ((pop.get("city") or {}).get("name") or "") if isinstance(pop.get("city"), dict) else (pop.get("city") or "")
    state = ((pop.get("state") or {}).get("code") or "") if isinstance(pop.get("state"), dict) else (pop.get("state") or "")
    poc = (o.get("pointOfContact") or [{}])[0] or {}
    desc = o.get("description") or ""
    if desc.startswith("http"):   # the API returns a link to the description, not the text
        desc = ""
    agency = o.get("fullParentPathName") or o.get("department") or o.get("organizationName") or ""
    return Bid(
        source="sam", external_id=o.get("noticeId") or o.get("solicitationNumber") or "",
        title=o.get("title") or "", agency=agency.replace(".", " › "),
        solicitation_no=o.get("solicitationNumber") or "", bid_type=o.get("type") or o.get("baseType") or "",
        posted_date=(o.get("postedDate") or "")[:10], due_at=_iso(o.get("responseDeadLine")),
        url=o.get("uiLink") or f"https://sam.gov/opp/{o.get('noticeId', '')}/view", description=desc,
        naics=o.get("naicsCode") or "", set_aside=o.get("typeOfSetAsideDescription") or o.get("typeOfSetAside") or "",
        location=", ".join(x for x in (city, state, pop.get("zip") or "") if x),
        contact_name=poc.get("fullName") or "", contact_email=poc.get("email") or "", contact_phone=poc.get("phone") or "",
    )


def fetch(cfg: dict, key: str | None = None, since: date | None = None) -> Iterator[Bid]:
    """Every Florida notice posted since `since` (default: the last `days` days). Matching happens in upsert."""
    key = key or os.environ.get("SAM_API_KEY", "")
    if not key:
        raise RuntimeError("SAM_API_KEY not set (free key: sam.gov → Account Details → Public API Key)")
    scfg = cfg.get("bids", {}).get("sam", {})
    start = since or (date.today() - timedelta(days=int(scfg.get("days", 30))))
    params = {"postedFrom": start.strftime("%m/%d/%Y"), "postedTo": date.today().strftime("%m/%d/%Y"),
              "ptype": PTYPES, "limit": 1000, "offset": 0, "state": scfg.get("state", "FL")}
    seen: set[str] = set()
    for _ in range(int(scfg.get("max_requests", 4))):
        data = _get(params, key)
        rows = data.get("opportunitiesData") or data.get("data") or []
        for o in rows:
            b = parse_opportunity(o)
            if b.external_id and b.external_id not in seen:
                seen.add(b.external_id)
                yield b
        params["offset"] += len(rows)
        if len(rows) < params["limit"] or params["offset"] >= int(data.get("totalRecords") or 0):
            return
    log.warning("SAM.gov: stopped after %s requests; older notices in the window were skipped", scfg.get("max_requests", 4))
