"""Command line:

  python -m debris_leads scrape [--source manatee_county ...]   pull permits from the portals
  python -m debris_leads daily                                  scrape + storm watch + email digest (cron this)
  python -m debris_leads serve [--port 8000]                    open the dashboard
  python -m debris_leads import FILE.csv --source palmetto --label "City of Palmetto"
  python -m debris_leads rescore                                re-apply rules after editing config.yaml
  python -m debris_leads digest                                 build/send the email digest now
  python -m debris_leads storm                                  refresh NWS alerts
  python -m debris_leads bids                                   check SAM.gov + the bid-alert mailbox
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="debris_leads", description="Debris R Us permit lead finder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scrape")
    s.add_argument("--source", action="append", help="source key from config.yaml (repeatable)")
    sub.add_parser("daily")
    sv = sub.add_parser("serve")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    im = sub.add_parser("import")
    im.add_argument("file")
    im.add_argument("--source", required=True)
    im.add_argument("--label", default="")
    sub.add_parser("rescore")
    sub.add_parser("digest")
    sub.add_parser("storm")
    sub.add_parser("bids")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    from . import keys
    from .config import load_env_file
    load_env_file()
    keys.load_saved()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from . import db, digest, pipeline, storm
    from .bids.run import run_bids
    from .config import load_config

    cfg = load_config()
    if args.cmd == "scrape":
        for r in pipeline.run_all(cfg, only=args.source):
            print(json.dumps(r))
    elif args.cmd == "daily":
        for r in pipeline.run_all(cfg):
            print(json.dumps(r))
        with db.session() as conn:
            storm.refresh(conn, cfg)
            for r in run_bids(conn, cfg):
                print(json.dumps(r))
            print(digest.send(conn, cfg))
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("debris_leads.web.app:app", host=args.host, port=args.port)
    elif args.cmd == "import":
        from .connectors.csv_import import parse_csv_text
        text = Path(args.file).read_text(encoding="utf-8-sig", errors="replace")
        recs = parse_csv_text(text, args.source, args.label or args.source)
        with db.session() as conn:
            outcomes = [pipeline.upsert(conn, r, cfg)[1] for r in recs]
        print(f"imported {len(recs)} rows: {outcomes.count('new')} new, {outcomes.count('changed')} changed")
    elif args.cmd == "rescore":
        with db.session() as conn:
            print(f"rescored {pipeline.rescore_all(conn, cfg)} permits")
    elif args.cmd == "digest":
        with db.session() as conn:
            print(digest.send(conn, cfg))
    elif args.cmd == "bids":
        with db.session() as conn:
            for r in run_bids(conn, cfg, only=["bids_sam", "bids_inbox"]):
                print(json.dumps(r))
    elif args.cmd == "storm":
        with db.session() as conn:
            print(json.dumps(storm.refresh(conn, cfg), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
