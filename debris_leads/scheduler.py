"""Serve the dashboard and keep it up to date on a schedule (what the Docker image runs).

  python -m debris_leads.scheduler

Check times are 24h America/New_York times from Settings (config `schedule.times`), overridable with the
SCRAPE_TIMES env var. The default, 6:15am and 1:15pm, is the sweet spot: you see overnight status changes
before the first calls of the day, and the afternoon run catches same-day approvals. Weekly would miss
most permits' ready-to-issue window, which is often only a few days.

Each run: pull permits → weather alerts → bids → (first run of the day) email digest → database backup.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("scheduler")
TZ = ZoneInfo("America/New_York")
DEFAULT_TIMES = ["06:15", "13:15"]
KEEP_BACKUPS = 14
LOG_MAX_BYTES = 5_000_000      # app.log is moved to app.log.1 past this size (one old copy kept)


def schedule_times(cfg: dict) -> list[str]:
    env = os.environ.get("SCRAPE_TIMES", "").strip()
    times = env.split(",") if env else (cfg.get("schedule", {}) or {}).get("times") or DEFAULT_TIMES
    return [t.strip() for t in times if t and ":" in t]


def _next_run(times: list[str], now: datetime) -> datetime:
    cands = []
    for t in times:
        h, m = (int(x) for x in t.strip().split(":"))
        c = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if c <= now:
            c += timedelta(days=1)
        cands.append(c)
    return min(cands)


def backup_db(keep: int = KEEP_BACKUPS) -> str:
    """Copy the database to data/backups/leads-YYYY-MM-DD.db (one per day) and prune old copies."""
    from . import db
    from .config import data_dir
    folder = data_dir() / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"leads-{date.today().isoformat()}.db"
    with db.session() as conn:
        dst = sqlite3.connect(target)
        conn.backup(dst)
        dst.close()
    for old in sorted(folder.glob("leads-*.db"))[:-keep]:
        old.unlink()
    return str(target)


def rotate_log(force: bool = False) -> bool:
    """Send this process's output to DEBRIS_LOG_FILE, starting a fresh file once it's past LOG_MAX_BYTES.

    The Mac install sets DEBRIS_LOG_FILE; Docker doesn't (Docker keeps its own logs).
    """
    path = os.environ.get("DEBRIS_LOG_FILE")
    if not path:
        return False
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    big = p.exists() and p.stat().st_size > LOG_MAX_BYTES
    if big:
        p.replace(p.with_name(p.name + ".1"))
    if not (big or force):
        return False
    sys.stdout.flush()
    sys.stderr.flush()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)
    return True


def keep_awake() -> None:
    """On a Mac, stop the computer from sleeping while this process runs (the display can still turn off)."""
    if sys.platform == "darwin" and os.path.exists("/usr/bin/caffeinate"):
        subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-w", str(os.getpid())])


def daily_job() -> None:
    from . import db, digest, pipeline, storm
    from .config import load_config

    rotate_log()
    load_config.cache_clear()
    cfg = load_config()
    for r in pipeline.run_all(cfg):
        log.info("scrape result: %s", r)
    with db.session() as conn:
        try:
            storm.refresh(conn, cfg)
        except Exception as e:
            log.error("storm watch failed: %s", e)
        try:
            from .bids.run import run_bids
            for r in run_bids(conn, cfg):
                log.info("bids result: %s", r)
        except Exception as e:
            log.error("bids check failed: %s", e)
        today = date.today().isoformat()
        if db.kv_get(conn, "digest_sent") != today:      # one email a day, after the morning run
            try:
                log.info(digest.send(conn, cfg))
                db.kv_set(conn, "digest_sent", today)
            except Exception as e:
                log.error("digest failed: %s", e)
    try:
        log.info("backup: %s", backup_db())
    except Exception as e:
        log.error("backup failed: %s", e)


def _recently_updated(hours: float = 6) -> bool:
    from . import db
    with db.session() as conn:
        last = conn.execute("SELECT MAX(finished) FROM runs WHERE ok=1 AND source NOT LIKE 'bids_%'").fetchone()[0]
    return bool(last) and datetime.now() - datetime.fromisoformat(last) < timedelta(hours=hours)


def main() -> None:
    rotate_log(force=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    import uvicorn

    from . import keys
    from .config import load_config, load_env_file
    load_env_file()
    keys.load_saved()
    keep_awake()

    server = threading.Thread(target=uvicorn.run, args=("debris_leads.web.app:app",),
                              kwargs={"host": os.environ.get("HOST", "0.0.0.0"), "port": int(os.environ.get("PORT", 8000)),
                                      "proxy_headers": True}, daemon=True)
    server.start()
    if os.environ.get("SCRAPE_ON_START", "1") == "1" and not _recently_updated():
        daily_job()
    while True:
        load_config.cache_clear()
        nxt = _next_run(schedule_times(load_config()), datetime.now(TZ))
        log.info("next update at %s", nxt.isoformat())
        # Sleep in short steps so a schedule change in Settings takes effect without a restart.
        while (remaining := (nxt - datetime.now(TZ)).total_seconds()) > 0:
            time.sleep(min(remaining, 600))
            load_config.cache_clear()
            new = _next_run(schedule_times(load_config()), datetime.now(TZ))
            if new < nxt:
                nxt = new
        try:
            daily_job()
        except Exception:
            log.exception("update failed")


if __name__ == "__main__":
    main()
