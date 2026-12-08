"""Morning email: new hot leads + permits that just moved to ready-to-issue/issued."""
from __future__ import annotations

import html
import logging
import os
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path

from . import db, queries
from .config import data_dir

log = logging.getLogger(__name__)


def build(conn, cfg: dict) -> tuple[str, str, str]:
    min_score = cfg.get("digest", {}).get("min_score", 50)
    since = (date.today() - timedelta(days=1)).isoformat()
    new = [dict(r) for r in conn.execute(
        "SELECT p.* FROM events e JOIN permits p ON p.id=e.permit_id WHERE e.kind='new_lead' AND e.ts>=? "
        "AND p.score>=? AND p.is_lead=1 ORDER BY p.score DESC LIMIT 40", (since, min_score))]
    hot = queries.call_now(conn, days=1)
    follow = queries.follow_ups_due(conn)
    storm = (db.kv_get(conn, "storm") or {}).get("active", [])
    k = queries.kpis(conn)

    subject = f"{cfg['business'].get('name', 'Lead Finder')}: {len(new)} new leads, {len(hot)} permits about to start"

    def row(p):
        cats = ", ".join(c for c in (p.get("categories") or "").split(",") if c and not c.startswith("_"))
        return (f"<tr><td><b>{p['score']}</b></td><td>{html.escape(cats)}</td><td>{html.escape(p.get('address') or '')}</td>"
                f"<td>{html.escape(p.get('contractor_company') or p.get('contractor_name') or '')}<br>"
                f"{html.escape(p.get('contractor_phone') or '')}</td><td>{p.get('est_size') or ''}yd"
                f"{' ×' + str(p['est_hauls']) if (p.get('est_hauls') or 1) > 1 else ''} · ${p.get('est_quote') or 0:,.0f}</td>"
                f"<td>{html.escape(p.get('status_raw') or '')}</td></tr>")

    th = "<tr><th>Score</th><th>Job</th><th>Address</th><th>Contractor</th><th>Rec. / quote</th><th>Status</th></tr>"
    from .health import issues
    problems = issues(conn, cfg)
    parts = [f"<h2>{html.escape(subject)}</h2>"]
    if problems:
        parts.append("<div style='background:#fdecea;padding:8px'><b>Needs attention</b><ul>" + "".join(
            f"<li>{html.escape(h['text'])}</li>" for h in problems) + "</ul></div>")
    parts += [
             f"<p>{k['active_leads']} active leads · {k['hot_leads']} hot · est. pipeline ${k['pipeline_value']:,.0f}</p>"]
    if storm:
        parts.append("<p style='background:#fff3cd;padding:8px'><b>Weather alert:</b> " +
                     "; ".join(html.escape(s['event']) for s in storm) + ". Expect roof/water-damage permits to spike.</p>")
    if hot:
        parts.append("<h3>Call now: permit ready to issue / just issued</h3><table border=1 cellpadding=4>" + th +
                     "".join(row(p) for p in hot) + "</table>")
    if new:
        parts.append("<h3>New leads (last 24h)</h3><table border=1 cellpadding=4>" + th +
                     "".join(row(p) for p in new) + "</table>")
    from .bids.store import due_soon
    bids_due = due_soon(conn, 7)
    new_bids = [dict(r) for r in conn.execute(
        "SELECT * FROM bids WHERE first_seen>=? AND relevance>=40 AND status='new' ORDER BY relevance DESC LIMIT 15", (since,))]
    if new_bids or bids_due:
        parts.append("<h3>Bids</h3><ul>" + "".join(
            f"<li><b>New:</b> {html.escape(b['title'] or '')} ({html.escape(b['agency'] or '')}), due "
            f"{html.escape((b['due_at'] or '?')[:16].replace('T', ' '))}</li>" for b in new_bids) + "".join(
            f"<li><b>Due in {b['days_left']}d:</b> {html.escape(b['title'] or '')} ({b['status']})</li>" for b in bids_due)
            + "</ul>")
    if follow:
        parts.append("<h3>Follow-ups due</h3><ul>" + "".join(
            f"<li>{html.escape(p.get('address') or '')}: {html.escape(p.get('contractor_display') or '')} "
            f"({p.get('follow_up')})</li>" for p in follow) + "</ul>")
    body_html = "<html><body style='font-family:sans-serif'>" + "".join(parts) + "</body></html>"
    body_text = subject + "\n\n" + "".join(f"NEEDS ATTENTION: {h['text']}\n" for h in problems) + "\n".join(
        f"[{p['score']}] {p.get('address')}: {p.get('contractor_company') or p.get('contractor_name') or ''} "
        f"{p.get('contractor_phone') or ''} ({p.get('status_raw')})" for p in hot + new)
    return subject, body_text, body_html


def send(conn, cfg: dict) -> str:
    subject, text, body_html = build(conn, cfg)
    out = data_dir() / f"digest-{date.today().isoformat()}.html"
    Path(out).write_text(body_html, encoding="utf-8")
    dcfg = cfg.get("digest", {})
    if not dcfg.get("enabled"):
        return f"Digest written to {out} (email disabled in config)"
    pw = os.environ.get("SMTP_PASSWORD", "")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = dcfg.get("smtp_user")
    msg["To"] = ", ".join(dcfg.get("to", []))
    msg.set_content(text)
    msg.add_alternative(body_html, subtype="html")
    with smtplib.SMTP(dcfg.get("smtp_host", "smtp.gmail.com"), int(dcfg.get("smtp_port", 587)), timeout=30) as s:
        s.starttls()
        if pw:
            s.login(dcfg.get("smtp_user"), pw)
        s.send_message(msg)
    return f"Digest emailed to {msg['To']} (copy at {out})"
