"""Read-side queries shared by the dashboard, CSV export and email digest."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from typing import Any

from .models import contractor_key

CRM_STATUSES = ["new", "contacted", "quoted", "won", "lost", "not_interested"]


def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    for k in ("score_why", "est_breakdown"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    d["category_list"] = [c for c in (d.get("categories") or "").split(",") if c and not c.startswith("_")]
    d["contractor_display"] = d.get("contractor_company") or d.get("contractor_name") or ""
    d["contractor_key"] = contractor_key(d.get("contractor_company"), d.get("contractor_name"))
    return d


def kpis(conn: sqlite3.Connection) -> dict[str, Any]:
    today = date.today().isoformat()
    week = (date.today() - timedelta(days=7)).isoformat()
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]  # noqa: E731
    return {
        "active_leads": q("SELECT COUNT(*) FROM permits WHERE is_lead=1"),
        "hot_leads": q("SELECT COUNT(*) FROM permits WHERE is_lead=1 AND score>=60"),
        "new_today": q("SELECT COUNT(*) FROM events WHERE kind='new_lead' AND ts>=?", today),
        "new_week": q("SELECT COUNT(*) FROM events WHERE kind='new_lead' AND ts>=?", week),
        "ready_to_issue": q("SELECT COUNT(*) FROM permits WHERE is_lead=1 AND stage='ready_to_issue'"),
        "uncontacted": q("SELECT COUNT(*) FROM permits WHERE is_lead=1 AND crm_status='new'"),
        "pipeline_value": q("SELECT COALESCE(SUM(est_quote),0) FROM permits WHERE is_lead=1 AND crm_status NOT IN ('lost','not_interested')"),
        "won": q("SELECT COUNT(*) FROM permits WHERE crm_status='won'"),
        "permits_tracked": q("SELECT COUNT(*) FROM permits"),
    }


def leads(conn: sqlite3.Connection, *, category: str = "", stage: str = "", source: str = "", crm: str = "",
          min_score: int = 0, q: str = "", include_inactive: bool = False, sort: str = "score",
          limit: int = 500) -> list[dict[str, Any]]:
    where = ["1=1"]
    args: list[Any] = []
    if not include_inactive:
        where.append("(is_lead=1 OR crm_status IN ('contacted','quoted','won'))")
    if category:
        where.append("(',' || categories || ',') LIKE ?")
        args.append(f"%,{category},%")
    if stage:
        where.append("stage=?")
        args.append(stage)
    if source:
        where.append("source=?")
        args.append(source)
    if crm:
        where.append("crm_status=?")
        args.append(crm)
    if min_score:
        where.append("score>=?")
        args.append(min_score)
    if q:
        where.append("(address LIKE ? OR description LIKE ? OR contractor_company LIKE ? OR contractor_name LIKE ? "
                     "OR record_id LIKE ? OR owner_name LIKE ?)")
        args += [f"%{q}%"] * 6
    order = {
        "score": "score DESC, applied_date DESC",
        "newest": "applied_date DESC, score DESC",
        "value": "COALESCE(job_value,0) DESC",
        "quote": "COALESCE(est_quote,0) DESC",
        "distance": "COALESCE(distance_mi, 999) ASC",
        "follow_up": "CASE WHEN follow_up IS NULL OR follow_up='' THEN 1 ELSE 0 END, follow_up ASC",
    }.get(sort, "score DESC")
    rows = conn.execute(f"SELECT * FROM permits WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?",
                        [*args, limit]).fetchall()
    return [_row(r) for r in rows]


def lead(conn: sqlite3.Connection, pid: int) -> dict[str, Any] | None:
    return _row(conn.execute("SELECT * FROM permits WHERE id=?", (pid,)).fetchone())


def lead_events(conn: sqlite3.Connection, pid: int) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM events WHERE permit_id=? ORDER BY ts DESC", (pid,))]


def call_now(conn: sqlite3.Connection, days: int = 7) -> list[dict[str, Any]]:
    """Leads whose permit just moved to ready-to-issue or issued: the job is about to start."""
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT p.*, e.ts AS event_ts, e.old_stage, e.new_stage, e.old_status, e.new_status, e.id AS event_id "
        "FROM events e JOIN permits p ON p.id=e.permit_id "
        "WHERE e.kind='stage_change' AND e.new_stage IN ('ready_to_issue','issued') AND e.ts>=? "
        "AND p.crm_status NOT IN ('won','lost','not_interested') AND p.primary_category IS NOT NULL "
        "ORDER BY e.ts DESC LIMIT 50", (since,)).fetchall()
    return [_row(r) for r in rows]


def recent_events(conn: sqlite3.Connection, limit: int = 30) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.*, p.address, p.primary_category, p.score, p.jurisdiction, p.record_id "
        "FROM events e JOIN permits p ON p.id=e.permit_id ORDER BY e.ts DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def follow_ups_due(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM permits WHERE follow_up IS NOT NULL AND follow_up<>'' AND follow_up<=? "
                        "AND crm_status NOT IN ('won','lost','not_interested') ORDER BY follow_up",
                        (date.today().isoformat(),)).fetchall()
    return [_row(r) for r in rows]


def contractors(conn: sqlite3.Connection, days: int = 365) -> list[dict[str, Any]]:
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT contractor_company, contractor_name, contractor_phone, contractor_email, contractor_license, "
        "categories, is_lead, applied_date, est_quote, source, crm_status FROM permits "
        "WHERE (contractor_company<>'' OR contractor_name<>'') AND COALESCE(applied_date, first_seen)>=?", (since,)).fetchall()
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = contractor_key(r["contractor_company"], r["contractor_name"])
        if not key or key in ("OWNER BUILDER", "OWNER"):
            continue
        a = agg.setdefault(key, {"key": key, "name": r["contractor_company"] or r["contractor_name"],
                                 "contact": r["contractor_name"], "phone": "", "email": "", "license": "",
                                 "permits": 0, "active_leads": 0, "cats": {}, "last": "", "pipeline": 0.0,
                                 "sources": set(), "won": 0})
        a["permits"] += 1
        a["active_leads"] += r["is_lead"] or 0
        a["won"] += 1 if r["crm_status"] == "won" else 0
        a["phone"] = a["phone"] or r["contractor_phone"] or ""
        a["email"] = a["email"] or r["contractor_email"] or ""
        a["license"] = a["license"] or r["contractor_license"] or ""
        a["last"] = max(a["last"], r["applied_date"] or "")
        a["sources"].add(r["source"])
        if r["is_lead"]:
            a["pipeline"] += r["est_quote"] or 0
        for c in (r["categories"] or "").split(","):
            if c and not c.startswith("_"):
                a["cats"][c] = a["cats"].get(c, 0) + 1
    notes = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM contractors")}
    out = []
    for a in agg.values():
        n = notes.get(a["key"], {})
        a["account_status"] = n.get("account_status", "prospect")
        a["notes"] = n.get("notes", "")
        a["phone"] = n.get("phone") or a["phone"]
        a["sources"] = sorted(a["sources"])
        a["top_cats"] = sorted(a["cats"].items(), key=lambda kv: -kv[1])[:3]
        out.append(a)
    out.sort(key=lambda a: (-a["active_leads"], -a["permits"]))
    return out


def contractor_permits(conn: sqlite3.Connection, key: str) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM permits WHERE contractor_company<>'' OR contractor_name<>'' "
                        "ORDER BY applied_date DESC").fetchall()
    return [_row(r) for r in rows if contractor_key(r["contractor_company"], r["contractor_name"]) == key]


def fleet_status(conn: sqlite3.Connection, cfg: dict) -> dict[str, Any]:
    today = date.today().isoformat()
    horizon = (date.today() + timedelta(days=14)).isoformat()
    sizes = sorted(cfg["fleet"])
    out = []
    for s in sizes:
        total = cfg["fleet"][s]
        on_rent = conn.execute("SELECT COUNT(*) FROM bookings WHERE size=? AND status='on_rent'", (s,)).fetchone()[0]
        scheduled = conn.execute("SELECT COUNT(*) FROM bookings WHERE size=? AND status='scheduled' AND drop_date<=?",
                                 (s, horizon)).fetchone()[0]
        # "Starting soon": approved / ready-to-issue jobs, which will want a can within ~2 weeks.
        demand = conn.execute("SELECT COUNT(*) FROM permits WHERE is_lead=1 AND est_size=? AND stage='ready_to_issue' "
                              "AND crm_status NOT IN ('lost','not_interested','won')", (s,)).fetchone()[0]
        pipeline_n = conn.execute("SELECT COUNT(*) FROM permits WHERE is_lead=1 AND est_size=? "
                                  "AND crm_status NOT IN ('lost','not_interested','won')", (s,)).fetchone()[0]
        avail = total - on_rent - scheduled
        # Leads aren't bookings: only warn when the jobs you'd expect to win outnumber free cans.
        expected = round(demand * float(cfg.get("business", {}).get("expected_win_rate", 0.25)))
        out.append({"size": s, "total": total, "on_rent": on_rent, "scheduled": scheduled, "available": avail,
                    "hot_demand": demand, "expected": expected, "pipeline": pipeline_n,
                    "tight": expected > max(avail, 0)})
    bookings = [dict(r) for r in conn.execute(
        "SELECT b.*, p.record_id, p.primary_category FROM bookings b LEFT JOIN permits p ON p.id=b.permit_id "
        "WHERE b.status IN ('scheduled','on_rent') OR b.pickup_date>=? ORDER BY COALESCE(b.drop_date,'9999')",
        ((date.today() - timedelta(days=14)).isoformat(),))]
    overdue = [b for b in bookings if b["status"] == "on_rent" and b.get("pickup_date") and b["pickup_date"] < today]
    return {"sizes": out, "bookings": bookings, "overdue": overdue}


def runs(conn: sqlite3.Connection, limit: int = 40) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))]


def source_health(conn: sqlite3.Connection, cfg: dict) -> list[dict[str, Any]]:
    out = []
    for key, s in cfg["sources"].items():
        r = conn.execute("SELECT * FROM runs WHERE source=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        n = conn.execute("SELECT COUNT(*) FROM permits WHERE source=? AND is_lead=1", (key,)).fetchone()[0]
        out.append({"key": key, "label": s.get("label", key), "enabled": s.get("enabled", True),
                    "kind": s.get("kind"), "last": dict(r) if r else None, "active_leads": n})
    return out
