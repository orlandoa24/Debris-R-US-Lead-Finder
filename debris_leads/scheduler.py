"""Serve the dashboard and run the daily scrape + digest on a schedule (used by the Docker image).

  python -m debris_leads.scheduler

SCRAPE_TIMES (env, default "06:15,13:15") are 24h times in America/New_York. Twice a day is
plenty: building departments update status a few times a day at most.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

log = logging.getLogger("scheduler")
TZ = ZoneInfo("America/New_York")


def _next_run(times: list[str], now: datetime) -> datetime:
    cands = []
    for t in times:
        h, m = (int(x) for x in t.strip().split(":"))
        c = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if c <= now:
            c += timedelta(days=1)
        cands.append(c)
    return min(cands)


def daily_job() -> None:
    from . import db, digest, pipeline, storm
    from .config import load_config

    load_config.cache_clear()
    cfg = load_config()
    for r in pipeline.run_all(cfg):
        log.info("scrape result: %s", r)
    with db.session() as conn:
        storm.refresh(conn, cfg)
        try:
            from .bids.run import run_bids
            for r in run_bids(conn, cfg):
                log.info("bids result: %s", r)
        except Exception as e:
            log.error("bids check failed: %s", e)
        try:
            log.info(digest.send(conn, cfg))
        except Exception as e:
            log.error("digest failed: %s", e)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    import uvicorn

    times = os.environ.get("SCRAPE_TIMES", "06:15,13:15").split(",")
    server = threading.Thread(target=uvicorn.run, args=("debris_leads.web.app:app",),
                              kwargs={"host": "0.0.0.0", "port": int(os.environ.get("PORT", 8000))}, daemon=True)
    server.start()
    if os.environ.get("SCRAPE_ON_START", "1") == "1":
        daily_job()
    while True:
        nxt = _next_run(times, datetime.now(TZ))
        log.info("next scrape at %s", nxt.isoformat())
        time.sleep(max(1, (nxt - datetime.now(TZ)).total_seconds()))
        try:
            daily_job()
        except Exception:
            log.exception("daily job failed")


if __name__ == "__main__":
    main()
