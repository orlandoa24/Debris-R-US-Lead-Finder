"""SQLite storage. One file, no server: data/leads.db."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS permits (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    jurisdiction TEXT,
    record_id TEXT NOT NULL,
    record_type TEXT,
    status_raw TEXT,
    stage TEXT,
    applied_date TEXT,
    address TEXT,
    city TEXT,
    zip TEXT,
    description TEXT,
    project_name TEXT,
    work_type TEXT,
    job_value REAL,
    contractor_name TEXT,
    contractor_company TEXT,
    contractor_phone TEXT,
    contractor_email TEXT,
    contractor_license TEXT,
    owner_name TEXT,
    owner_phone TEXT,
    detail_url TEXT,
    review_steps TEXT,
    categories TEXT,
    primary_category TEXT,
    in_area INTEGER,
    distance_mi REAL,
    est_size INTEGER,
    est_hauls INTEGER,
    est_tons REAL,
    est_days INTEGER,
    est_quote REAL,
    est_breakdown TEXT,
    score INTEGER,
    score_why TEXT,
    is_lead INTEGER DEFAULT 0,
    detail_fetched INTEGER DEFAULT 0,
    first_seen TEXT,
    last_seen TEXT,
    last_stage_change TEXT,
    crm_status TEXT DEFAULT 'new',
    crm_notes TEXT DEFAULT '',
    follow_up TEXT,
    crm_updated TEXT,
    raw_json TEXT,
    UNIQUE(source, record_id)
);
CREATE INDEX IF NOT EXISTS ix_permits_lead ON permits(is_lead, score DESC);
CREATE INDEX IF NOT EXISTS ix_permits_contractor ON permits(contractor_company, contractor_name);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    permit_id INTEGER NOT NULL REFERENCES permits(id),
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,           -- new_lead | stage_change
    old_stage TEXT, new_stage TEXT,
    old_status TEXT, new_status TEXT,
    acknowledged INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts DESC);

CREATE TABLE IF NOT EXISTS contractors (
    key TEXT PRIMARY KEY,         -- normalized company/name
    display_name TEXT,
    account_status TEXT DEFAULT 'prospect',   -- prospect | contacted | customer | do_not_call
    phone TEXT,
    notes TEXT DEFAULT '',
    updated TEXT
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    permit_id INTEGER REFERENCES permits(id),
    customer TEXT,
    phone TEXT,
    address TEXT,
    size INTEGER NOT NULL,
    drop_date TEXT,
    pickup_date TEXT,
    status TEXT DEFAULT 'scheduled',    -- scheduled | on_rent | picked_up | cancelled
    price REAL,
    notes TEXT DEFAULT '',
    created TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    source TEXT,
    started TEXT,
    finished TEXT,
    ok INTEGER,
    fetched INTEGER DEFAULT 0,
    new_leads INTEGER DEFAULT 0,
    updated INTEGER DEFAULT 0,
    message TEXT
);

CREATE TABLE IF NOT EXISTS bids (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,          -- sam | inbox | manual | permits
    external_id TEXT NOT NULL,
    kind TEXT DEFAULT 'government',   -- government | private
    match_type TEXT,               -- direct (we bid it) | supplier (pitch the GCs bidding it)
    title TEXT,
    agency TEXT,
    solicitation_no TEXT,
    bid_type TEXT,                 -- ITB / RFP / RFQ / Sources Sought / ...
    posted_date TEXT,
    due_at TEXT,                   -- ISO date or datetime
    url TEXT,
    description TEXT,
    naics TEXT,
    set_aside TEXT,
    location TEXT,
    contact_name TEXT,
    contact_email TEXT,
    contact_phone TEXT,
    est_value REAL,
    relevance INTEGER DEFAULT 0,
    match_terms TEXT,
    status TEXT DEFAULT 'new',     -- new | reviewing | bidding | submitted | won | lost | pass
    notes TEXT DEFAULT '',
    our_price REAL,
    pricing_json TEXT,
    checklist_json TEXT,
    first_seen TEXT,
    updated TEXT,
    UNIQUE(source, external_id)
);
CREATE INDEX IF NOT EXISTS ix_bids_due ON bids(due_at);

CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT,
    updated TEXT
);
"""


def db_path() -> Path:
    return data_dir() / "leads.db"


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or db_path()), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def session(path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def kv_get(conn: sqlite3.Connection, k: str) -> Any:
    row = conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(row["v"]) if row else None


def kv_set(conn: sqlite3.Connection, k: str, v: Any) -> None:
    conn.execute("INSERT INTO kv(k,v,updated) VALUES(?,?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
                 (k, json.dumps(v), now()))
