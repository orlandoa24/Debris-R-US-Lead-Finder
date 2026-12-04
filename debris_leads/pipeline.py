"""Scrape → classify → estimate → score → store. Also records status-change events."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import traceback
from datetime import date, timedelta
from typing import Any

from . import db
from .classify import ACTIVE_STAGES, classify_categories, classify_stage
from .config import load_config
from .estimate import estimate
from .geo import extract_zip, in_service_area, road_miles_from_yard
from .models import RawPermit, contractor_key, normalize_phone
from .scoring import score_lead

log = logging.getLogger(__name__)

# Sources whose every address is inside the service area even when no ZIP is shown.
CITY_SOURCES_IN_AREA = {"city_of_sarasota", "city_of_venice", "city_of_bradenton", "city_of_palmetto"}

_FIELDS = ["jurisdiction", "record_type", "status_raw", "address", "city", "zip", "description", "project_name",
           "work_type", "job_value", "contractor_name", "contractor_company", "contractor_phone",
           "contractor_email", "contractor_license", "owner_name", "owner_phone", "detail_url", "review_steps"]


def enabled_categories(cfg: dict) -> set[str]:
    return {k for k, v in cfg.get("categories", {}).items() if v.get("enabled", True)}


def evaluate(row: dict[str, Any], cfg: dict, conn: sqlite3.Connection | None = None,
             today: date | None = None) -> dict[str, Any]:
    """Compute derived fields (categories, stage, estimate, score, is_lead) for a permit dict."""
    cats = classify_categories(row.get("record_type") or "", row.get("description") or "",
                               row.get("project_name") or "", row.get("work_type") or "")
    allowed = enabled_categories(cfg)
    cats = [c for c in cats if c in allowed or c.startswith("_")]
    real = [c for c in cats if not c.startswith("_")]
    stage = classify_stage(row.get("status_raw"), row.get("record_id") or "")

    zip_code = row.get("zip") or extract_zip(row.get("address"))
    biz = cfg.get("business", {})
    dist = road_miles_from_yard(zip_code, biz.get("yard_lat", 27.3364), biz.get("yard_lon", -82.5307))
    sa = cfg.get("service_area", {})
    area = in_service_area(zip_code, sa.get("zips", []), row.get("source") in CITY_SOURCES_IN_AREA)
    if area and dist is not None and dist > sa.get("max_miles", 999):
        area = False

    est = estimate(real or ["alteration"], " ".join(filter(None, [row.get("description"), row.get("project_name")])),
                   row.get("job_value"), cfg["pricing"]) if real else None

    count = 0
    key = contractor_key(row.get("contractor_company"), row.get("contractor_name"))
    if conn is not None and key:
        since = (date.today() - timedelta(days=180)).isoformat()
        count = conn.execute(
            "SELECT COUNT(*) FROM permits WHERE (UPPER(contractor_company)=UPPER(?) OR UPPER(contractor_name)=UPPER(?)) "
            "AND COALESCE(applied_date, first_seen) >= ?",
            (row.get("contractor_company") or "~", row.get("contractor_name") or "~", since)).fetchone()[0]
    owner_builder = bool(re.search(r"owner[\s/-]*builder|homeowner|\bowner\b", " ".join(
        str(row.get(k) or "") for k in ("contractor_name", "contractor_company", "contractor_license")), re.I))

    applied = row.get("applied_date")
    if isinstance(applied, str):
        applied = date.fromisoformat(applied) if applied else None
    score, why = score_lead(categories=cats, stage=stage, applied=applied, job_value=row.get("job_value"),
                            distance_mi=dist, in_area=area, has_contractor_phone=bool(row.get("contractor_phone")),
                            contractor_permit_count=count, owner_builder=owner_builder,
                            category_weights=cfg.get("categories", {}), today=today)
    is_lead = bool(real) and stage in ACTIVE_STAGES and area
    lookback = cfg.get("lookback_days", 30)
    if applied and (today or date.today()) - applied > timedelta(days=max(lookback, 90)):
        is_lead = False  # stale application that never moved: not worth a call
    return {
        "zip": zip_code,
        "categories": ",".join(cats),
        "primary_category": real[0] if real else None,
        "stage": stage,
        "in_area": int(area),
        "distance_mi": dist,
        "est_size": est.size if est else None,
        "est_hauls": est.hauls if est else None,
        "est_tons": est.tons if est else None,
        "est_days": est.days if est else None,
        "est_quote": est.quote if est else None,
        "est_breakdown": json.dumps({"lines": est.breakdown, "notes": est.notes}) if est else None,
        "score": score,
        "score_why": json.dumps(why),
        "is_lead": int(is_lead),
    }


def upsert(conn: sqlite3.Connection, rp: RawPermit, cfg: dict) -> tuple[int, str]:
    """Insert or update a permit. Returns (permit_id, outcome) where outcome is new|changed|same."""
    existing = conn.execute("SELECT * FROM permits WHERE source=? AND record_id=?", (rp.source, rp.record_id)).fetchone()
    row: dict[str, Any] = {k: getattr(rp, k) for k in _FIELDS}
    row["contractor_phone"] = normalize_phone(row["contractor_phone"])
    row["owner_phone"] = normalize_phone(row["owner_phone"])
    row["source"] = rp.source
    row["record_id"] = rp.record_id
    row["applied_date"] = rp.applied_date.isoformat() if rp.applied_date else None

    if existing:
        # Never blank out data we already have with an emptier scrape (list pages carry fewer fields).
        for k in _FIELDS + ["applied_date"]:
            if row.get(k) in (None, "") and existing[k] not in (None, ""):
                row[k] = existing[k]
        if not rp.raw and existing["raw_json"]:
            raw = json.loads(existing["raw_json"])
        else:
            raw = {**(json.loads(existing["raw_json"]) if existing["raw_json"] else {}), **rp.raw}
        detail_fetched = int(rp.detail_fetched or existing["detail_fetched"])
    else:
        raw = rp.raw
        detail_fetched = int(rp.detail_fetched)

    derived = evaluate(row, cfg, conn)
    row.update(derived)
    ts = db.now()

    if existing is None:
        cols = list(row.keys()) + ["detail_fetched", "first_seen", "last_seen", "last_stage_change", "raw_json"]
        vals = list(row.values()) + [detail_fetched, ts, ts, ts, json.dumps(raw, default=str)]
        cur = conn.execute(f"INSERT INTO permits({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
        pid = cur.lastrowid
        if row["is_lead"]:
            conn.execute("INSERT INTO events(permit_id, ts, kind, new_stage, new_status) VALUES(?,?,?,?,?)",
                         (pid, ts, "new_lead", row["stage"], row["status_raw"]))
        return pid, "new"

    pid = existing["id"]
    stage_changed = existing["stage"] != row["stage"]
    became_lead = row["is_lead"] and not existing["is_lead"]
    sets = {**row, "detail_fetched": detail_fetched, "last_seen": ts, "raw_json": json.dumps(raw, default=str)}
    if stage_changed:
        sets["last_stage_change"] = ts
    conn.execute(f"UPDATE permits SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", [*sets.values(), pid])
    if stage_changed and (existing["is_lead"] or row["is_lead"] or existing["crm_status"] not in ("new", None)):
        conn.execute("INSERT INTO events(permit_id, ts, kind, old_stage, new_stage, old_status, new_status) "
                     "VALUES(?,?,?,?,?,?,?)",
                     (pid, ts, "stage_change", existing["stage"], row["stage"], existing["status_raw"], row["status_raw"]))
    elif became_lead:
        conn.execute("INSERT INTO events(permit_id, ts, kind, new_stage, new_status) VALUES(?,?,?,?,?)",
                     (pid, ts, "new_lead", row["stage"], row["status_raw"]))
    changed = stage_changed or any(existing[k] != row[k] for k in ("status_raw", "description", "contractor_phone", "job_value"))
    return pid, "changed" if changed else "same"


def rescore_all(conn: sqlite3.Connection, cfg: dict | None = None) -> int:
    """Re-run classification/scoring on every stored permit (after editing config or rules)."""
    cfg = cfg or load_config()
    n = 0
    for r in conn.execute("SELECT * FROM permits").fetchall():
        d = evaluate(dict(r), cfg, conn)
        conn.execute(f"UPDATE permits SET {', '.join(f'{k}=?' for k in d)} WHERE id=?", [*d.values(), r["id"]])
        n += 1
    return n


def _is_detail_candidate(rp: RawPermit, cfg: dict, needs_detail_for_category: bool) -> bool:
    stage = classify_stage(rp.status_raw, rp.record_id)
    if stage not in ACTIVE_STAGES:
        return False
    zip_code = rp.zip or extract_zip(rp.address)
    if zip_code and zip_code not in cfg.get("service_area", {}).get("zips", []):
        return False
    if needs_detail_for_category:
        return True
    cats = [c for c in classify_categories(rp.record_type, rp.description, rp.project_name, rp.work_type)
            if c in enabled_categories(cfg)]
    return bool(cats)


def run_source(key: str, cfg: dict | None = None, conn: sqlite3.Connection | None = None,
               connector=None) -> dict[str, Any]:
    from .connectors import build_connector

    cfg = cfg or load_config()
    scfg = cfg["sources"][key]
    own = conn is None
    conn = conn or db.connect()
    started = db.now()
    stats = {"source": key, "fetched": 0, "new": 0, "new_leads": 0, "updated": 0, "details": 0, "ok": True, "message": ""}
    try:
        connector = connector or build_connector(key, scfg, cfg)
        # Only walk back to a few days before the last good run (first run: full lookback window).
        last_ok = conn.execute("SELECT MAX(started) FROM runs WHERE source=? AND ok=1 AND fetched>0", (key,)).fetchone()[0]
        lookback_start = date.today() - timedelta(days=int(scfg.get("lookback_days", cfg.get("lookback_days", 30))))
        connector.since = max(lookback_start, date.fromisoformat(last_ok[:10]) - timedelta(days=4)) if last_ok else lookback_start
        with connector:
            records = connector.list_records()
            stats["fetched"] = len(records)
            for rp in records:
                _, outcome = upsert(conn, rp, cfg)
                stats["new" if outcome == "new" else "updated" if outcome == "changed" else "same"] = \
                    stats.get("new" if outcome == "new" else "updated" if outcome == "changed" else "same", 0) + 1
            conn.commit()

            # Detail pages: only for in-progress candidates we haven't enriched yet.
            budget = int(scfg.get("details_per_run", 60))
            # Closest to issuance first: those contractors are about to order a dumpster.
            urgency = {"ready_to_issue": 0, "in_review": 1, "pre_submittal": 2}
            todo = []
            for rp in sorted(records, key=lambda r: urgency.get(classify_stage(r.status_raw, r.record_id), 3)):
                if len(todo) >= budget:
                    break
                row = conn.execute("SELECT detail_fetched FROM permits WHERE source=? AND record_id=?",
                                   (rp.source, rp.record_id)).fetchone()
                if row and row["detail_fetched"]:
                    continue
                if _is_detail_candidate(rp, cfg, connector.needs_detail_for_category):
                    todo.append(rp)
            for rp in todo:
                try:
                    full = connector.fetch_detail(rp)
                except Exception as e:  # keep going: one bad page shouldn't kill the run
                    log.warning("detail failed for %s %s: %s", key, rp.record_id, e)
                    continue
                if full:
                    full.detail_fetched = True
                    upsert(conn, full, cfg)
                    stats["details"] += 1
                    conn.commit()
            # Re-check tracked leads the list didn't show this time (e.g. Manatee only lists newest
            # pages), so we still catch them moving to ready-to-issue / issued.
            if connector.supports_refresh:
                seen = {rp.record_id for rp in records}
                stale = conn.execute(
                    "SELECT * FROM permits WHERE source=? AND (is_lead=1 OR crm_status IN ('contacted','quoted')) "
                    "AND last_seen < ? ORDER BY score DESC LIMIT ?",
                    (key, started, int(scfg.get("refresh_per_run", 40)))).fetchall()
                for row in stale:
                    if row["record_id"] in seen:
                        continue
                    rp = RawPermit(source=key, record_id=row["record_id"], jurisdiction=row["jurisdiction"] or "",
                                   record_type=row["record_type"] or "", status_raw=row["status_raw"] or "",
                                   address=row["address"] or "", zip=row["zip"], description="",
                                   detail_url=row["detail_url"] or "")
                    try:
                        full = connector.fetch_detail(rp)
                    except Exception as e:
                        log.warning("refresh failed for %s %s: %s", key, rp.record_id, e)
                        continue
                    if full:
                        full.description = full.description or row["description"] or ""
                        full.detail_fetched = True
                        upsert(conn, full, cfg)
                        stats["refreshed"] = stats.get("refreshed", 0) + 1
                        conn.commit()
        stats["new_leads"] = conn.execute(
            "SELECT COUNT(*) FROM events e JOIN permits p ON p.id=e.permit_id WHERE e.kind='new_lead' AND e.ts>=? AND p.source=?",
            (started, key)).fetchone()[0]
    except Exception as e:
        stats["ok"] = False
        stats["message"] = f"{type(e).__name__}: {e}"
        log.error("source %s failed: %s\n%s", key, e, traceback.format_exc())
    finally:
        conn.execute("INSERT INTO runs(source, started, finished, ok, fetched, new_leads, updated, message) VALUES(?,?,?,?,?,?,?,?)",
                     (key, started, db.now(), int(stats["ok"]), stats["fetched"], stats["new_leads"], stats["updated"],
                      stats["message"] or f"{stats['details']} detail pages, {stats.get('refreshed', 0)} leads re-checked"))
        conn.commit()
        if own:
            conn.close()
    return stats


def run_all(cfg: dict | None = None, only: list[str] | None = None) -> list[dict[str, Any]]:
    cfg = cfg or load_config()
    results = []
    for key, scfg in cfg["sources"].items():
        if only and key not in only:
            continue
        if not only and not scfg.get("enabled", True):
            continue
        log.info("running source %s", key)
        results.append(run_source(key, cfg))
    return results
