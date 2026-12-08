"""Problems worth a banner on every page and a line at the top of the morning email.

Each check is cheap (a few small queries), so this runs on every page load.
"""
from __future__ import annotations

import os
import shutil
from datetime import date, datetime, timedelta
from typing import Any

from . import db, keys
from .config import data_dir

STALE_HOURS = 26          # twice-a-day checks: one missed run is fine, a missed day is not
FAIL_STREAK = 3
SAM_KEY_DAYS = 90
LOW_DISK_GB = 2


def _ago(ts: str, now: datetime) -> str:
    h = int((now - datetime.fromisoformat(ts)).total_seconds() // 3600)
    return f"{h} hours" if h < 48 else f"{h // 24} days"


def issues(conn, cfg: dict, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now()
    out: list[dict[str, Any]] = []

    def add(level: str, text: str, link: str = "/runs") -> None:
        out.append({"level": level, "text": text, "link": link})

    # 1. Updates stopped (Mac asleep, logged out, or every source failing).
    last = conn.execute("SELECT MAX(finished) FROM runs WHERE ok=1 AND source NOT LIKE 'bids_%'").fetchone()[0]
    if last and now - datetime.fromisoformat(last) > timedelta(hours=STALE_HOURS):
        add("error", f"No new permit data for {_ago(last, now)}. Check that the computer running the lead finder is "
                     "on, awake, plugged in and logged in, and that the internet is working.")

    # 2. A source failing again and again.
    labels = {k: (v or {}).get("label", k) for k, v in (cfg.get("sources") or {}).items() if (v or {}).get("enabled")}
    bcfg = cfg.get("bids", {}) or {}
    if (bcfg.get("sam") or {}).get("enabled"):
        labels["bids_sam"] = "SAM.gov (federal bids)"
    if (bcfg.get("inbox") or {}).get("enabled"):
        labels["bids_inbox"] = "Bid-alert mailbox"
    for src, label in labels.items():
        rows = conn.execute("SELECT ok, message FROM runs WHERE source=? ORDER BY id DESC LIMIT ?",
                            (src, FAIL_STREAK)).fetchall()
        if len(rows) == FAIL_STREAK and not any(r["ok"] for r in rows):
            msg = (rows[0]["message"] or "").strip()
            add("warn", f"{label} has failed its last {FAIL_STREAK} checks" + (f": {msg[:160]}" if msg else "."))

    # 3. Switched on but missing its key.
    need = {"bids_sam": ["SAM_API_KEY"], "bids_inbox": ["BIDS_IMAP_USER", "BIDS_IMAP_PASSWORD"],
            "sarasota_county": ["SARASOTA_COUNTY_ACA_USER", "SARASOTA_COUNTY_ACA_PASSWORD"]}
    for src, names in need.items():
        if src in labels and not all(os.environ.get(n) for n in names):
            add("warn", f"{labels[src]} is turned on but its login or key isn't entered.", "/settings#keys")

    # 4. SAM.gov key age (keys expire every 90 days). Keys set outside Settings are dated when first seen.
    if os.environ.get("SAM_API_KEY"):
        saved = keys.saved_on(conn, "SAM_API_KEY")
        if not saved:
            keys.mark_saved(conn, ["SAM_API_KEY"], now.date())
            saved = now.date().isoformat()
        expires = date.fromisoformat(saved) + timedelta(days=SAM_KEY_DAYS)
        left = (expires - now.date()).days
        if left <= 10:
            add("error" if left <= 0 else "warn",
                (f"The SAM.gov API key probably expired on {expires:%b %-d}." if left <= 0 else
                 f"The SAM.gov API key expires around {expires:%b %-d}.")
                + " Get a new one at sam.gov → your profile → Account Details → Public API Key, then paste it in "
                  "Settings.", "/settings#keys")

    # 5. SAM.gov registration renewal (yearly).
    reg = str((bcfg.get("sam") or {}).get("registration_expires") or "").strip()
    if reg:
        try:
            left = (date.fromisoformat(reg) - now.date()).days
        except ValueError:
            left = None
        if left is not None and left <= 30:
            add("error" if left <= 0 else "warn",
                f"Your SAM.gov registration {'expired' if left <= 0 else 'expires'} on {date.fromisoformat(reg):%b %-d, %Y}. "
                "Renew it at sam.gov (it's free). Without it you can't be paid on federal contracts.", "/settings#keys")

    # 6. Disk space for the database and its backups.
    try:
        free_gb = shutil.disk_usage(data_dir()).free / 1e9
        if free_gb < LOW_DISK_GB:
            add("warn", f"Only {free_gb:.1f} GB of disk space left on the computer running the lead finder.", "/settings")
    except OSError:
        pass
    return out


def safe_issues(cfg: dict) -> list[dict[str, Any]]:
    """issues() for page headers: never let a health check break a page."""
    try:
        with db.session() as conn:
            return issues(conn, cfg)
    except Exception:
        return []
