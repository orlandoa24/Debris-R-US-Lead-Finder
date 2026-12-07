"""Bid records: save, list, update, plus private projects pulled from the permit data."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

from ..db import now
from .relevance import score_bid

STATUSES = ["new", "reviewing", "bidding", "submitted", "won", "lost", "pass"]
OPEN_STATUSES = ("new", "reviewing", "bidding")

# What Florida public bids usually ask for. Each bid gets its own copy to tick off.
DEFAULT_CHECKLIST = [
    "Read the full solicitation and all addenda (sign the addenda acknowledgment)",
    "Questions submitted before the Q&A deadline",
    "Pre-bid meeting attended (if mandatory)",
    "Bid form / price sheet filled in exactly as asked",
    "W-9",
    "Certificate of insurance (general liability, auto, workers' comp) naming the agency as needed",
    "Business tax receipt / local business license",
    "Sunbiz: company active with the Florida Division of Corporations",
    "E-Verify affidavit (Florida §448.095)",
    "Public entity crimes statement (Florida §287.133)",
    "Drug-free workplace form (Florida §287.087)",
    "Scrutinized companies certification (Florida §287.135)",
    "Non-collusion / conflict of interest affidavits",
    "References and similar-work list",
    "Bid bond / surety (if required)",
    "Signed by an authorized officer; notarized where asked",
    "Submitted before the deadline (upload confirmation saved)",
]


@dataclass
class Bid:
    source: str
    external_id: str
    title: str
    kind: str = "government"
    agency: str = ""
    solicitation_no: str = ""
    bid_type: str = ""
    posted_date: str = ""
    due_at: str = ""
    url: str = ""
    description: str = ""
    naics: str = ""
    set_aside: str = ""
    location: str = ""
    contact_name: str = ""
    contact_email: str = ""
    contact_phone: str = ""
    est_value: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def make_id(*parts: str) -> str:
    return hashlib.sha1("|".join(p or "" for p in parts).encode()).hexdigest()[:16]


def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    d["checklist"] = json.loads(d.get("checklist_json") or "[]")
    d["pricing"] = json.loads(d.get("pricing_json") or "null")
    d["terms"] = [t for t in (d.get("match_terms") or "").split(",") if t]
    due = (d.get("due_at") or "")[:10]
    try:
        d["days_left"] = (date.fromisoformat(due) - date.today()).days if due else None
    except ValueError:
        d["days_left"] = None
    return d


def upsert(conn: sqlite3.Connection, b: Bid, cfg: dict, keep_irrelevant: bool = False) -> tuple[int | None, str]:
    """Insert or refresh a bid. Never overwrites your status, notes, price or checklist."""
    m = score_bid(b.title, b.description, b.agency, b.location, b.naics, b.set_aside, b.due_at, cfg, b.kind)
    if not m.match_type and not keep_irrelevant:
        return None, "skipped"
    fields = {k: v for k, v in asdict(b).items() if k != "extra"}
    fields.update(match_type=m.match_type or "manual", relevance=m.relevance if m.match_type else 0,
                  match_terms=",".join(dict.fromkeys(m.terms)), updated=now())
    existing = conn.execute("SELECT id FROM bids WHERE source=? AND external_id=?", (b.source, b.external_id)).fetchone()
    if existing:
        keep = {k: v for k, v in fields.items() if v not in (None, "") or k in ("relevance",)}
        conn.execute(f"UPDATE bids SET {', '.join(f'{k}=?' for k in keep)} WHERE id=?", [*keep.values(), existing["id"]])
        return existing["id"], "updated"
    fields.update(first_seen=now(), status="new",
                  checklist_json=json.dumps([{"item": i, "done": False} for i in DEFAULT_CHECKLIST]))
    cur = conn.execute(f"INSERT INTO bids ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
                       list(fields.values()))
    return cur.lastrowid, "new"


def rescore(conn: sqlite3.Connection, cfg: dict) -> int:
    n = 0
    for r in conn.execute("SELECT * FROM bids").fetchall():
        m = score_bid(r["title"], r["description"], r["agency"], r["location"], r["naics"], r["set_aside"],
                      r["due_at"], cfg, r["kind"])
        conn.execute("UPDATE bids SET relevance=?, match_type=COALESCE(NULLIF(?, ''), match_type) WHERE id=?",
                     (m.relevance, m.match_type, r["id"]))
        n += 1
    return n


def list_bids(conn: sqlite3.Connection, *, kind: str = "", status: str = "", show: str = "open",
              q: str = "", min_relevance: int = 0) -> list[dict]:
    where, args = ["1=1"], []
    if kind:
        where.append("kind=?"); args.append(kind)
    if status:
        where.append("status=?"); args.append(status)
    elif show == "open":
        where.append(f"status IN ({','.join('?' for _ in OPEN_STATUSES)}) AND (due_at IS NULL OR due_at='' OR substr(due_at,1,10)>=?)")
        args += [*OPEN_STATUSES, date.today().isoformat()]
    elif show == "active":
        where.append("status IN ('bidding','submitted')")
    if q:
        where.append("(title LIKE ? OR agency LIKE ? OR description LIKE ?)"); args += [f"%{q}%"] * 3
    if min_relevance:
        where.append("(relevance>=? OR source='manual')"); args.append(min_relevance)
    rows = conn.execute(f"SELECT * FROM bids WHERE {' AND '.join(where)} "
                        "ORDER BY CASE WHEN due_at IS NULL OR due_at='' THEN 1 ELSE 0 END, due_at, relevance DESC", args)
    return [_row(r) for r in rows]


def get(conn: sqlite3.Connection, bid_id: int) -> dict | None:
    return _row(conn.execute("SELECT * FROM bids WHERE id=?", (bid_id,)).fetchone())


def due_soon(conn: sqlite3.Connection, days: int = 10) -> list[dict]:
    today = date.today()
    return [_row(r) for r in conn.execute(
        "SELECT * FROM bids WHERE status IN ('new','reviewing','bidding') AND due_at!='' "
        "AND substr(due_at,1,10) BETWEEN ? AND ? AND (relevance>=30 OR status!='new' OR source='manual') ORDER BY due_at",
        (today.isoformat(), (today + timedelta(days=days)).isoformat()))]


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    r = {s: n for s, n in conn.execute("SELECT status, COUNT(*) FROM bids GROUP BY status")}
    won = conn.execute("SELECT COALESCE(SUM(our_price),0) FROM bids WHERE status='won'").fetchone()[0]
    decided = r.get("won", 0) + r.get("lost", 0)
    return {"by_status": r, "won_value": won, "win_rate": (r.get("won", 0) / decided) if decided else None,
            "open": sum(r.get(s, 0) for s in OPEN_STATUSES)}


def update(conn: sqlite3.Connection, bid_id: int, **fields: Any) -> None:
    allowed = {"status", "notes", "our_price", "due_at", "url", "contact_name", "contact_email", "contact_phone",
               "pricing_json", "checklist_json", "title", "agency", "bid_type", "solicitation_no", "description"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if not sets:
        return
    sets["updated"] = now()
    conn.execute(f"UPDATE bids SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", [*sets.values(), bid_id])


# ----------------------------------------------------------------------------- private projects from permits
def private_projects(conn: sqlite3.Connection, cfg: dict, days: int = 180) -> list[dict]:
    """Big commercial / new-construction / demolition permits: months of hauling for whoever lands the GC.

    Not something you bid on a portal: you pitch the GC a service agreement (cans on site, swaps on call,
    one invoice a month). Includes issued permits, since those sites are being built now.
    """
    from ..classify import classify_categories
    bcfg = cfg.get("bids", {})
    min_value = float(bcfg.get("private_min_value", 150000))
    per_pull = float(bcfg.get("construction_value_per_pull", 40000))
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT * FROM permits WHERE in_area=1 AND applied_date>=? AND job_value>=? AND stage!='closed' "
        "ORDER BY job_value DESC LIMIT 400", (since, min_value)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        cats = [c for c in classify_categories(d["record_type"] or "", d["description"] or "", d["project_name"] or "",
                                               d["work_type"] or "") if not c.startswith("_")]
        commercial = "commercial" in f"{d['record_type']} {d['work_type']}".lower()
        is_home = "new_construction" in cats and not commercial
        if not cats or is_home or not ("new_construction" in cats or "demolition" in cats or commercial):
            continue   # single new homes go to builder accounts; no-debris jobs are dropped
        d["project_cats"] = cats
        d["contractor_display"] = d.get("contractor_company") or d.get("contractor_name") or "(no contractor listed yet)"
        d["est_pulls"] = min(400, max(1, round((d["job_value"] or 0) / per_pull)))
        d["est_value_to_us"] = d["est_pulls"] * cfg["pricing"]["sizes"][30]["price"]
        out.append(d)
        if len(out) >= 60:
            break
    return out


def builder_accounts(conn: sqlite3.Connection, cfg: dict, days: int = 180, min_homes: int = 3) -> list[dict]:
    """Production builders pulling many new-home permits: each lot needs a can. Pitch a per-lot price."""
    from ..classify import classify_categories
    from ..models import contractor_key
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT * FROM permits WHERE in_area=1 AND applied_date>=? AND stage!='closed' "
        "AND COALESCE(contractor_company, contractor_name, '')!=''", (since,)).fetchall()
    acc: dict[str, dict] = {}
    for r in rows:
        if "new_construction" not in classify_categories(r["record_type"] or "", r["description"] or "",
                                                         r["project_name"] or "", r["work_type"] or ""):
            continue
        if "commercial" in f"{r['record_type']} {r['work_type']}".lower():
            continue
        key = contractor_key(r["contractor_company"], r["contractor_name"])
        a = acc.setdefault(key, {"key": key, "name": r["contractor_company"] or r["contractor_name"],
                                 "phone": r["contractor_phone"] or "", "homes": 0, "value": 0.0, "latest": "",
                                 "places": set()})
        a["homes"] += 1
        a["value"] += r["job_value"] or 0
        a["latest"] = max(a["latest"], r["applied_date"] or "")
        a["phone"] = a["phone"] or (r["contractor_phone"] or "")
        if r["jurisdiction"]:
            a["places"].add(r["jurisdiction"])
    out = [a | {"places": ", ".join(sorted(a["places"]))} for a in acc.values() if a["homes"] >= min_homes]
    return sorted(out, key=lambda a: -a["homes"])
