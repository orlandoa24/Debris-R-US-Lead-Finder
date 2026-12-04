"""Storm watch: National Weather Service alerts for the service-area counties.

After a hurricane, tropical storm or severe wind/hail event, roof and water-damage permits spike
two to six weeks later. The dashboard shows active alerts plus a 45-day history so you can
pre-position 20s and 30s and start calling roofers before the permit wave hits.
"""
from __future__ import annotations

import json
import logging
import ssl
import urllib.request
from datetime import datetime, timedelta, timezone

from . import db

log = logging.getLogger(__name__)

API = "https://api.weather.gov/alerts/active?area=FL"
SIGNIFICANT = ("Hurricane", "Tropical Storm", "Tornado", "Severe Thunderstorm", "High Wind", "Storm Surge",
               "Flood", "Flash Flood", "Extreme Wind", "Wind Advisory")


def _ssl_context() -> ssl.SSLContext:
    import os
    ctx = ssl.create_default_context()
    for path in (os.environ.get("SSL_CERT_FILE"), "/root/.ccr/ca-bundle.crt"):
        if path and os.path.exists(path):
            try:
                ctx.load_verify_locations(path)
            except Exception:
                pass
    return ctx


def fetch_alerts(counties: list[str]) -> list[dict]:
    req = urllib.request.Request(API, headers={"User-Agent": "DebrisLeadFinder/0.1 (storm watch)",
                                               "Accept": "application/geo+json"})
    with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp:
        data = json.load(resp)
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        area = p.get("areaDesc", "")
        if not any(c.lower() in area.lower() for c in counties):
            continue
        event = p.get("event", "")
        out.append({
            "id": p.get("id"), "event": event, "headline": p.get("headline"), "severity": p.get("severity"),
            "area": area, "onset": p.get("onset") or p.get("effective"), "ends": p.get("ends") or p.get("expires"),
            "significant": any(s.lower() in event.lower() for s in SIGNIFICANT),
        })
    return out


def refresh(conn, cfg: dict) -> dict:
    sw = cfg.get("storm_watch", {})
    if not sw.get("enabled", True):
        return {"active": [], "history": []}
    try:
        active = fetch_alerts(sw.get("counties", ["Sarasota", "Manatee"]))
        ok = True
    except Exception as e:  # network hiccup: keep the last good data
        log.warning("storm watch fetch failed: %s", e)
        active, ok = None, False
    state = db.kv_get(conn, "storm") or {"active": [], "history": []}
    if active is not None:
        state["active"] = active
        hist = {h["id"]: h for h in state.get("history", [])}
        for a in active:
            if a["significant"]:
                hist[a["id"]] = a
        cutoff = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
        state["history"] = sorted((h for h in hist.values() if (h.get("onset") or "") >= cutoff),
                                  key=lambda h: h.get("onset") or "", reverse=True)
        state["checked"] = db.now()
    state["ok"] = ok
    db.kv_set(conn, "storm", state)
    conn.commit()
    return state
