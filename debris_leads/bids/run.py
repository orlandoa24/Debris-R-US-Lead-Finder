"""Pull bids from SAM.gov and the bid-alert mailbox; log each run like the permit sources."""
from __future__ import annotations

import logging
import sqlite3
from typing import Any

from ..db import now
from . import inbox, sam
from .store import upsert

log = logging.getLogger(__name__)

SOURCES = {
    "bids_sam": ("SAM.gov (federal)", sam.fetch, False),
    "bids_inbox": ("Bid-alert mailbox", inbox.fetch, True),   # alerts you subscribed to: keep even low matches
}


def run_bids(conn: sqlite3.Connection, cfg: dict, only: list[str] | None = None) -> list[dict[str, Any]]:
    bcfg = cfg.get("bids", {})
    results = []
    for key, (label, fetch, keep_all) in SOURCES.items():
        sub = bcfg.get(key.removeprefix("bids_"), {})
        if only and key not in only:
            continue
        if not only and not sub.get("enabled", False):
            continue
        started = now()
        stats = {"source": key, "fetched": 0, "new": 0, "updated": 0, "relevant": 0, "ok": True, "message": ""}
        try:
            for b in fetch(cfg):
                stats["fetched"] += 1
                bid_id, outcome = upsert(conn, b, cfg, keep_irrelevant=keep_all)
                if outcome in ("new", "updated"):
                    stats[outcome] += 1
                if bid_id and conn.execute("SELECT relevance FROM bids WHERE id=?", (bid_id,)).fetchone()[0] >= 30:
                    stats["relevant"] += 1
            conn.commit()
        except Exception as e:
            log.warning("%s failed: %s", key, e)
            stats.update(ok=False, message=str(e)[:300])
        conn.execute("INSERT INTO runs(source, started, finished, ok, fetched, new_leads, updated, message) "
                     "VALUES (?,?,?,?,?,?,?,?)",
                     (key, started, now(), int(stats["ok"]), stats["fetched"], stats["new"], stats["updated"],
                      stats["message"] or f"{stats['relevant']} relevant to dumpster work"))
        conn.commit()
        results.append(stats)
    return results
