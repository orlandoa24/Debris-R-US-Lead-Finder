"""Dashboard: FastAPI + server-rendered Jinja templates."""
from __future__ import annotations

import base64
import re
import csv
import json
import io
import os
import secrets
import threading
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, quote_plus

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import db, outreach, pipeline, queries, storm
from ..classify import STAGE_LABELS
from ..config import config_path, load_config
from ..estimate import quote as price_quote

HERE = Path(__file__).parent
app = FastAPI(title="Debris R Us Lead Finder")
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

CATEGORY_LABELS = {
    "roof": "Roof", "addition": "Addition", "kitchen": "Kitchen", "bathroom": "Bathroom", "remodel": "Remodel",
    "alteration": "Alteration", "demolition": "Demolition", "storm_damage": "Storm/Water damage",
    "new_construction": "New construction",
}
templates.env.globals.update(STAGE_LABELS=STAGE_LABELS, CATEGORY_LABELS=CATEGORY_LABELS,
                             CRM_STATUSES=queries.CRM_STATUSES, quote_plus=quote_plus, urlquote=quote,
                             today=date.today)
templates.env.filters["money"] = lambda v: f"${v:,.0f}" if v not in (None, "") else ""
def _clean(s: str | None) -> str:
    """Strip portal bookkeeping (e.g. '**PP/PR XYZ**', 'NCRQD:', 'FLOOD:') from descriptions for display."""
    s = re.sub(r"\*\*[^*]{0,60}\*\*", " ", s or "")
    s = re.sub(r"\b(NCRQD|FLOOD|PP/PR|PP)\s*:", " ", s)
    return re.sub(r"\s{2,}", " ", s).strip(" -/;")


templates.env.filters["clean"] = _clean
templates.env.filters["short"] = lambda s, n=120: (s[: n - 1] + "…") if s and len(s) > n else (s or "")

_scrape_state: dict = {"running": False, "last": None, "results": []}


# ---------------------------------------------------------------------------- auth
@app.middleware("http")
async def basic_auth(request: Request, call_next):
    """Set DASHBOARD_PASSWORD (and optionally DASHBOARD_USER) to require a login when hosted online."""
    pw = os.environ.get("DASHBOARD_PASSWORD")
    if pw and not request.url.path.startswith("/static"):
        user = os.environ.get("DASHBOARD_USER", "admin")
        hdr = request.headers.get("authorization", "")
        ok = False
        if hdr.lower().startswith("basic "):
            try:
                u, _, p = base64.b64decode(hdr[6:]).decode().partition(":")
                ok = secrets.compare_digest(u, user) and secrets.compare_digest(p, pw)
            except Exception:
                ok = False
        if not ok:
            return Response("Login required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="leads"'})
    return await call_next(request)


def ctx(request: Request, **kw):
    cfg = load_config()
    return {"request": request, "cfg": cfg, "scrape": _scrape_state, **kw}


def _bids_due_soon(conn):
    from ..bids.store import due_soon
    return due_soon(conn, 10)


# ---------------------------------------------------------------------------- pages
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    cfg = load_config()
    with db.session() as conn:
        data = dict(
            k=queries.kpis(conn),
            top=queries.leads(conn, min_score=1, limit=12),
            call_now=queries.call_now(conn),
            follow=queries.follow_ups_due(conn),
            events=queries.recent_events(conn, 15),
            health=queries.source_health(conn, cfg),
            fleet=queries.fleet_status(conn, cfg),
            storm=db.kv_get(conn, "storm") or {},
            bids_soon=_bids_due_soon(conn),
        )
    return templates.TemplateResponse(request, "dashboard.html", ctx(request, **data))


@app.get("/leads", response_class=HTMLResponse)
def leads_page(request: Request, category: str = "", stage: str = "", source: str = "", crm: str = "",
               min_score: int = 0, q: str = "", sort: str = "score", all: int = 0):
    cfg = load_config()
    with db.session() as conn:
        rows = queries.leads(conn, category=category, stage=stage, source=source, crm=crm, min_score=min_score,
                             q=q, include_inactive=bool(all), sort=sort)
    f = dict(category=category, stage=stage, source=source, crm=crm, min_score=min_score, q=q, sort=sort, all=all)
    return templates.TemplateResponse(request, "leads.html", ctx(request, rows=rows, f=f,
                                      sources=cfg["sources"], qs=str(request.url.query)))


@app.get("/leads.csv")
def leads_csv(category: str = "", stage: str = "", source: str = "", crm: str = "", min_score: int = 0,
              q: str = "", sort: str = "score", all: int = 0):
    with db.session() as conn:
        rows = queries.leads(conn, category=category, stage=stage, source=source, crm=crm, min_score=min_score,
                             q=q, include_inactive=bool(all), sort=sort, limit=5000)
    cols = ["score", "primary_category", "categories", "stage", "status_raw", "applied_date", "jurisdiction",
            "record_id", "address", "zip", "distance_mi", "description", "job_value", "contractor_company",
            "contractor_name", "contractor_phone", "contractor_email", "contractor_license", "owner_name",
            "owner_phone", "est_size", "est_hauls", "est_tons", "est_days", "est_quote", "crm_status", "crm_notes",
            "follow_up", "detail_url"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=leads-{date.today()}.csv"})


@app.get("/leads/{pid}", response_class=HTMLResponse)
def lead_page(request: Request, pid: int):
    cfg = load_config()
    with db.session() as conn:
        p = queries.lead(conn, pid)
        if not p:
            raise HTTPException(404)
        ev = queries.lead_events(conn, pid)
        bookings = [dict(r) for r in conn.execute("SELECT * FROM bookings WHERE permit_id=? ORDER BY id DESC", (pid,))]
        others = []
        if p.get("contractor_company") or p.get("contractor_name"):
            from ..models import contractor_key
            others = [o for o in queries.contractor_permits(conn, contractor_key(p.get("contractor_company"), p.get("contractor_name")))
                      if o["id"] != pid][:10]
    s = outreach.scripts(p, cfg) if p.get("primary_category") else None
    return templates.TemplateResponse(request, "lead.html", ctx(request, p=p, events=ev, scripts=s,
                                      bookings=bookings, others=others))


@app.post("/leads/{pid}/crm")
def lead_crm(pid: int, crm_status: str = Form(...), crm_notes: str = Form(""), follow_up: str = Form(""),
             next: str = Form("")):
    if crm_status not in queries.CRM_STATUSES:
        raise HTTPException(400, "bad status")
    with db.session() as conn:
        conn.execute("UPDATE permits SET crm_status=?, crm_notes=?, follow_up=?, crm_updated=? WHERE id=?",
                     (crm_status, crm_notes, follow_up or None, db.now(), pid))
    return RedirectResponse(next or f"/leads/{pid}", status_code=303)


@app.post("/leads/{pid}/quick")
def lead_quick(pid: int, crm_status: str = Form(...), next: str = Form("/leads")):
    if crm_status not in queries.CRM_STATUSES:
        raise HTTPException(400, "bad status")
    with db.session() as conn:
        conn.execute("UPDATE permits SET crm_status=?, crm_updated=? WHERE id=?", (crm_status, db.now(), pid))
    return RedirectResponse(next, status_code=303)


@app.post("/leads/{pid}/book")
def lead_book(pid: int, size: int = Form(...), drop_date: str = Form(""), pickup_date: str = Form(""),
              customer: str = Form(""), phone: str = Form(""), price: float = Form(0), notes: str = Form("")):
    with db.session() as conn:
        p = queries.lead(conn, pid)
        if not p:
            raise HTTPException(404)
        conn.execute("INSERT INTO bookings(permit_id, customer, phone, address, size, drop_date, pickup_date, status, price, notes, created) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (pid, customer or p["contractor_display"], phone or p.get("contractor_phone"), p.get("address"), size,
                      drop_date or None, pickup_date or None, "scheduled", price or p.get("est_quote"), notes, db.now()))
        conn.execute("UPDATE permits SET crm_status='won', crm_updated=? WHERE id=?", (db.now(), pid))
    return RedirectResponse("/fleet", status_code=303)


@app.get("/contractors", response_class=HTMLResponse)
def contractors_page(request: Request, days: int = 365, q: str = ""):
    with db.session() as conn:
        rows = queries.contractors(conn, days)
    if q:
        rows = [r for r in rows if q.lower() in (r["name"] or "").lower() or q.lower() in (r["contact"] or "").lower()]
    return templates.TemplateResponse(request, "contractors.html", ctx(request, rows=rows, days=days, q=q))


@app.get("/contractors/{key}", response_class=HTMLResponse)
def contractor_page(request: Request, key: str):
    with db.session() as conn:
        permits = queries.contractor_permits(conn, key)
        note = conn.execute("SELECT * FROM contractors WHERE key=?", (key,)).fetchone()
        summary = next((c for c in queries.contractors(conn, 3650) if c["key"] == key), None)
    if not permits and not note:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "contractor.html", ctx(request, key=key, permits=permits,
                                      note=dict(note) if note else {}, c=summary))


@app.post("/contractors/{key}")
def contractor_save(key: str, account_status: str = Form("prospect"), phone: str = Form(""), notes: str = Form(""),
                    display_name: str = Form("")):
    with db.session() as conn:
        conn.execute("INSERT INTO contractors(key, display_name, account_status, phone, notes, updated) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET display_name=excluded.display_name, account_status=excluded.account_status, "
                     "phone=excluded.phone, notes=excluded.notes, updated=excluded.updated",
                     (key, display_name, account_status, phone, notes, db.now()))
    return RedirectResponse(f"/contractors/{quote(key)}", status_code=303)


@app.get("/fleet", response_class=HTMLResponse)
def fleet_page(request: Request):
    cfg = load_config()
    with db.session() as conn:
        f = queries.fleet_status(conn, cfg)
    return templates.TemplateResponse(request, "fleet.html", ctx(request, fleet=f))


@app.post("/bookings")
def booking_new(size: int = Form(...), customer: str = Form(""), phone: str = Form(""), address: str = Form(""),
                drop_date: str = Form(""), pickup_date: str = Form(""), price: float = Form(0), notes: str = Form("")):
    with db.session() as conn:
        conn.execute("INSERT INTO bookings(customer, phone, address, size, drop_date, pickup_date, status, price, notes, created) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)", (customer, phone, address, size, drop_date or None, pickup_date or None,
                                                     "scheduled", price or None, notes, db.now()))
    return RedirectResponse("/fleet", status_code=303)


@app.post("/bookings/{bid}")
def booking_update(bid: int, status: str = Form(...)):
    if status not in ("scheduled", "on_rent", "picked_up", "cancelled"):
        raise HTTPException(400)
    with db.session() as conn:
        if status == "on_rent":
            conn.execute("UPDATE bookings SET status=?, drop_date=COALESCE(drop_date, ?), "
                         "pickup_date=COALESCE(pickup_date, ?) WHERE id=?",
                         (status, date.today().isoformat(), (date.today() + timedelta(days=7)).isoformat(), bid))
        else:
            conn.execute("UPDATE bookings SET status=? WHERE id=?", (status, bid))
    return RedirectResponse("/fleet", status_code=303)


@app.get("/quote", response_class=HTMLResponse)
def quote_page(request: Request, size: int = 20, tons: float = 2, days: int = 7):
    cfg = load_config()
    try:
        result = price_quote(size, tons, days, cfg["pricing"])
    except KeyError:
        result = None
    return templates.TemplateResponse(request, "quote.html", ctx(request, result=result, size=size, tons=tons, days=days))


@app.get("/api/quote")
def quote_api(size: int, tons: float = 0, days: int = 7):
    return JSONResponse(price_quote(size, tons, days, load_config()["pricing"]))


@app.get("/import", response_class=HTMLResponse)
def import_page(request: Request, msg: str = ""):
    return templates.TemplateResponse(request, "import.html", ctx(request, msg=msg))


@app.post("/import")
async def import_upload(file: UploadFile = File(...), source: str = Form(...), label: str = Form("")):
    from ..connectors.csv_import import parse_csv_text
    cfg = load_config()
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    key = "".join(ch if ch.isalnum() else "_" for ch in source.lower()).strip("_") or "import"
    try:
        recs = parse_csv_text(text, key, label or source)
    except ValueError as e:
        return RedirectResponse(f"/import?msg={quote_plus(str(e))}", status_code=303)
    with db.session() as conn:
        outcomes = [pipeline.upsert(conn, r, cfg)[1] for r in recs]
    msg = f"Imported {len(recs)} rows from {file.filename}: {outcomes.count('new')} new, {outcomes.count('changed')} updated."
    return RedirectResponse(f"/import?msg={quote_plus(msg)}", status_code=303)


@app.get("/runs", response_class=HTMLResponse)
def runs_page(request: Request):
    cfg = load_config()
    with db.session() as conn:
        r = queries.runs(conn)
        h = queries.source_health(conn, cfg)
    return templates.TemplateResponse(request, "runs.html", ctx(request, runs=r, health=h, config_file=str(config_path())))


def _scrape_worker(only: list[str] | None):
    try:
        _scrape_state["results"] = pipeline.run_all(load_config(), only=only)
        with db.session() as conn:
            storm.refresh(conn, load_config())
    finally:
        _scrape_state["running"] = False
        _scrape_state["last"] = db.now()


@app.post("/runs/start")
def runs_start(source: str = Form("")):
    if not _scrape_state["running"]:
        _scrape_state["running"] = True
        threading.Thread(target=_scrape_worker, args=([source] if source else None,), daemon=True).start()
    return RedirectResponse("/runs", status_code=303)


@app.post("/storm/refresh")
def storm_refresh():
    with db.session() as conn:
        storm.refresh(conn, load_config())
    return RedirectResponse("/", status_code=303)


@app.post("/events/{eid}/ack")
def event_ack(eid: int):
    with db.session() as conn:
        conn.execute("UPDATE events SET acknowledged=1 WHERE id=?", (eid,))
    return RedirectResponse("/", status_code=303)


@app.post("/rescore")
def rescore():
    load_config.cache_clear()
    with db.session() as conn:
        pipeline.rescore_all(conn, load_config())
    return RedirectResponse("/runs", status_code=303)


# ---------------------------------------------------------------------------- bids
from ..bids import pricing as bid_pricing  # noqa: E402
from ..bids import store as bid_store  # noqa: E402
from ..bids.relevance import score_bid  # noqa: E402

templates.env.globals.update(BID_STATUSES=bid_store.STATUSES)
_bid_state: dict = {"running": False, "results": []}


@app.get("/bids", response_class=HTMLResponse)
def bids_page(request: Request, kind: str = "", status: str = "", show: str = "open", q: str = "",
              all: int = 0, msg: str = ""):
    cfg = load_config()
    with db.session() as conn:
        rows = bid_store.list_bids(conn, kind=kind, status=status, show=show, q=q, min_relevance=0 if all else 20)
        hidden = 0 if all else len(bid_store.list_bids(conn, kind=kind, status=status, show=show, q=q)) - len(rows)
        data = dict(rows=rows, hidden=hidden, soon=bid_store.due_soon(conn, 10), st=bid_store.stats(conn),
                    projects=bid_store.private_projects(conn, cfg) if kind in ("", "private") else [],
                    builders=bid_store.builder_accounts(conn, cfg) if kind in ("", "private") else [],
                    health=[dict(r) for r in conn.execute(
                        "SELECT * FROM runs WHERE id IN (SELECT MAX(id) FROM runs WHERE source LIKE 'bids_%' GROUP BY source)")],
                    regs=db.kv_get(conn, "bid_registrations") or {})
    f = dict(kind=kind, status=status, show=show, q=q, all=all)
    return templates.TemplateResponse(request, "bids.html", ctx(request, f=f, msg=msg, bid_state=_bid_state,
                                                                  env_ok={"sam": bool(os.environ.get("SAM_API_KEY")),
                                                                          "inbox": bool(os.environ.get("BIDS_IMAP_USER"))},
                                                                  **data))


@app.post("/bids")
def bid_new(title: str = Form(...), kind: str = Form("private"), agency: str = Form(""), due_at: str = Form(""),
            url: str = Form(""), description: str = Form(""), contact_name: str = Form(""), contact_phone: str = Form(""),
            contact_email: str = Form(""), location: str = Form("")):
    cfg = load_config()
    b = bid_store.Bid(source="manual", external_id=bid_store.make_id(title, agency, db.now()), title=title, kind=kind,
                      agency=agency, due_at=due_at, url=url, description=description, contact_name=contact_name,
                      contact_phone=contact_phone, contact_email=contact_email, location=location,
                      posted_date=date.today().isoformat())
    with db.session() as conn:
        bid_id, _ = bid_store.upsert(conn, b, cfg, keep_irrelevant=True)
    return RedirectResponse(f"/bids/{bid_id}", status_code=303)


@app.get("/bids/calc", response_class=HTMLResponse)
def bid_calc_page(request: Request, size: int = 30, pulls_per_month: float = 4, tons_per_pull: float = 3,
                  months: float = 12, one_way_miles: float = 10, cans_on_site: int = 1, margin_pct: float | None = None):
    cfg = load_config()
    r = bid_pricing.price_contract(cfg, size=size, pulls_per_month=pulls_per_month, tons_per_pull=tons_per_pull,
                                   months=months, one_way_miles=one_way_miles, cans_on_site=cans_on_site,
                                   margin_pct=margin_pct)
    return templates.TemplateResponse(request, "bid_calc.html", ctx(request, r=r, b=None))


@app.get("/bids/{bid_id}", response_class=HTMLResponse)
def bid_page(request: Request, bid_id: int, size: int | None = None, pulls_per_month: float | None = None,
             tons_per_pull: float | None = None, months: float | None = None, one_way_miles: float | None = None,
             cans_on_site: int | None = None, margin_pct: float | None = None):
    cfg = load_config()
    with db.session() as conn:
        b = bid_store.get(conn, bid_id)
    if not b:
        raise HTTPException(404)
    m = score_bid(b["title"], b["description"], b["agency"], b["location"], b["naics"], b["set_aside"], b["due_at"],
                  cfg, b["kind"])
    saved = (b.get("pricing") or {}).get("inputs", {})
    args = {k: v for k, v in dict(size=size, pulls_per_month=pulls_per_month, tons_per_pull=tons_per_pull, months=months,
                                  one_way_miles=one_way_miles, cans_on_site=cans_on_site, margin_pct=margin_pct).items()
            if v is not None}
    inputs = {**{k: v for k, v in saved.items() if k != "days_per_pull"}, **args}
    r = bid_pricing.price_contract(cfg, **inputs)
    return templates.TemplateResponse(request, "bid.html", ctx(request, b=b, why=m.why, r=r, previewing=bool(args)))


@app.post("/bids/{bid_id}/update")
def bid_update(bid_id: int, status: str = Form(...), notes: str = Form(""), our_price: str = Form(""),
               due_at: str = Form(""), url: str = Form("")):
    price = float(our_price) if our_price.strip() else None
    with db.session() as conn:
        bid_store.update(conn, bid_id, status=status, notes=notes, our_price=price, due_at=due_at, url=url)
    return RedirectResponse(f"/bids/{bid_id}", status_code=303)


@app.post("/bids/{bid_id}/checklist")
async def bid_checklist(bid_id: int, request: Request):
    form = await request.form()
    with db.session() as conn:
        b = bid_store.get(conn, bid_id)
        if not b:
            raise HTTPException(404)
        items = [{"item": c["item"], "done": f"c{i}" in form} for i, c in enumerate(b["checklist"])]
        extra = str(form.get("new_item", "")).strip()
        if extra:
            items.append({"item": extra, "done": False})
        bid_store.update(conn, bid_id, checklist_json=json.dumps(items))
    return RedirectResponse(f"/bids/{bid_id}#checklist", status_code=303)


@app.post("/bids/{bid_id}/price")
def bid_price_save(bid_id: int, size: int = Form(30), pulls_per_month: float = Form(4), tons_per_pull: float = Form(3),
                   months: float = Form(12), one_way_miles: float = Form(10), cans_on_site: int = Form(1),
                   margin_pct: float = Form(25)):
    cfg = load_config()
    r = bid_pricing.price_contract(cfg, size=size, pulls_per_month=pulls_per_month, tons_per_pull=tons_per_pull,
                                   months=months, one_way_miles=one_way_miles, cans_on_site=cans_on_site,
                                   margin_pct=margin_pct)
    with db.session() as conn:
        bid_store.update(conn, bid_id, pricing_json=json.dumps(r), our_price=r["contract_value"])
    return RedirectResponse(f"/bids/{bid_id}#pricing", status_code=303)


@app.post("/bids/registrations")
async def bid_registrations(request: Request):
    form = await request.form()
    with db.session() as conn:
        db.kv_set(conn, "bid_registrations", {k: True for k in form.keys()})
    return RedirectResponse("/bids#registrations", status_code=303)


def _bid_worker() -> None:
    from ..bids.run import run_bids
    _bid_state["running"] = True
    try:
        load_config.cache_clear()
        with db.session() as conn:
            _bid_state["results"] = run_bids(conn, load_config(), only=["bids_sam", "bids_inbox"])
    finally:
        _bid_state["running"] = False


@app.post("/bids/refresh")
def bids_refresh():
    if not _bid_state["running"]:
        threading.Thread(target=_bid_worker, daemon=True).start()
    return RedirectResponse("/bids?msg=Checking+SAM.gov+and+the+bid+mailbox+now.+Refresh+in+a+minute.", status_code=303)
