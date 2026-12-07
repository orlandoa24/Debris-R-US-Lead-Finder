"""Read bid-alert emails from one mailbox and turn them into bids.

Why email: Sarasota County and the City of Sarasota post on OpenGov (behind a bot wall), Manatee County and
Venice on DemandStar (login), the Sarasota school board on Bonfire, and GCs send private invitations through
BuildingConnected / PlanHub / ConstructConnect. All of them send free email alerts once you register as a
vendor. Point those alerts at one mailbox (a Gmail just for bids works well) and this reads it.

Setup (.env):  BIDS_IMAP_HOST=imap.gmail.com  BIDS_IMAP_USER=bids@yourco.com  BIDS_IMAP_PASSWORD=<app password>
Gmail needs 2-step verification on, then an "app password" (Google Account → Security → App passwords).

Alert layouts differ by portal and change over time, so parsing is pattern-based and forgiving: if a
field isn't found, the email subject and link still land in the Bids list for you to fill in.
"""
from __future__ import annotations

import email
import email.policy
import html as html_lib
import imaplib
import logging
import os
import re
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from typing import Iterator

from .store import Bid, make_id

log = logging.getLogger(__name__)

PORTALS = {  # sender domain → (label, kind)
    "opengov.com": ("OpenGov", "government"), "demandstar.com": ("DemandStar", "government"),
    "bidnetdirect.com": ("BidNet", "government"), "bidnet.com": ("BidNet", "government"),
    "bonfirehub.com": ("Bonfire", "government"), "periscopeholdings.com": ("Periscope", "government"),
    "bidsync.com": ("BidSync", "government"), "sam.gov": ("SAM.gov", "government"),
    "myfloridamarketplace.com": ("MyFloridaMarketPlace", "government"), "vendorlink.com": ("VendorLink", "government"),
    "buildingconnected.com": ("BuildingConnected", "private"), "planhub.com": ("PlanHub", "private"),
    "constructconnect.com": ("ConstructConnect", "private"), "isqft.com": ("iSqFt", "private"),
    "smartbidnet.com": ("SmartBid", "private"), "procore.com": ("Procore", "private"),
    "pipelinesuite.com": ("Pipeline", "private"), "dodge.construction.com": ("Dodge", "private"),
}
SUBJECT_NOISE = re.compile(
    r"^\s*(?:\[[^\]]{1,40}\]\s*|(?:re|fw|fwd):\s*|(?:new )?(?:bid|solicitation|project|procurement) "
    r"(?:opportunity|notification|alert|invitation|posted|available)s?\s*[:\-–]\s*|"
    r"(?:you(?:'ve| have) been )?invit(?:ed|ation) to bid\s*(?:on|:|\-|–)?\s*|new (?:addendum|addenda)\s*[:\-–]\s*)+", re.I)
LABELS_DUE = r"(?:bid |proposal |response |submission |quote )?(?:due(?: date)?(?: and time)?|deadline|closing(?: date)?(?: and time)?|closes|bid opening|opening date|bids? due|proposals? due|responses? due)"
DATE_PAT = (r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+)?"
            r"(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\.?\s+\d{1,2},?\s+\d{4})"
            r"(?:\s*(?:at|@|,)?\s*(\d{1,2}(?::\d{2})?\s*[AaPp]\.?[Mm]\.?|\d{1,2}:\d{2}))?")
DUE_RE = re.compile(LABELS_DUE + r"\s*[:\-–]?\s*" + DATE_PAT, re.I)
SOL_RE = re.compile(r"(?:solicitation|bid|project|reference)\s*(?:no\.?|number|#|id)\s*[:#]?\s*([A-Z0-9][\w./-]{2,24})|"
                    r"\b((?:ITB|IFB|RFP|RFQ|RFI|ITN|RFQu)[\s#:-]*\d[\w./-]{1,20})", re.I)
TYPE_RE = re.compile(r"\b(ITB|IFB|RFP|RFQ|RFI|ITN|invitation to (?:bid|negotiate)|request for (?:proposals?|quot(?:e|ations?)|information|qualifications)|sources sought)\b", re.I)
FIELD_RE = {
    "agency": re.compile(r"^\s*(?:agency|organization|issuing (?:agency|organization)|issued by|buyer|owner|entity|"
                         r"general contractor|company)\s*[:\-–]\s*(.{3,100})$", re.I | re.M),
    "title": re.compile(r"^\s*(?:project(?: name)?|bid title|solicitation title|title|opportunity|description)\s*[:\-–]\s*(.{4,200})$",
                        re.I | re.M),
    "location": re.compile(r"^\s*(?:location|project location|address|city|place of performance)\s*[:\-–]\s*(.{3,120})$",
                           re.I | re.M),
    "contact": re.compile(r"^\s*(?:contact|buyer|procurement (?:officer|contact|agent)|estimator)\s*[:\-–]\s*(.{3,120})$",
                          re.I | re.M),
}
URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")


def html_to_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", h)
    h = re.sub(r"(?i)<a\s[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"\2 [\1]", h)
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d|table)>", "\n", h)
    h = re.sub(r"(?i)</t[dh]>", " ", h)
    h = re.sub(r"<[^>]+>", " ", h)
    h = html_lib.unescape(h)
    h = re.sub(r"[ \t ]+", " ", h)
    return re.sub(r"\n\s*\n+", "\n", h).strip()


def body_text(msg: EmailMessage) -> str:
    plain, rich = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment":
            continue
        try:
            payload = part.get_content()
        except Exception:
            raw = part.get_payload(decode=True) or b""
            payload = raw.decode(part.get_content_charset() or "utf-8", "replace")
        if ctype == "text/plain" and not plain:
            plain = payload
        elif ctype == "text/html" and not rich:
            rich = payload
    # Prefer HTML when it carries the links (most alert emails); fall back to plain text.
    return html_to_text(rich) if rich and (len(URL_RE.findall(rich)) >= len(URL_RE.findall(plain))) else plain


def parse_due(text: str) -> str:
    m = DUE_RE.search(text)
    if not m:
        return ""
    d_s, t_s = m.group(1), (m.group(2) or "")
    d = None
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y", "%b. %d, %Y"):
        try:
            d = datetime.strptime(d_s.replace("Sept", "Sep"), fmt)
            break
        except ValueError:
            continue
    if not d:
        return ""
    t_s = t_s.replace(".", "").upper().replace(" ", "")
    for fmt in ("%I:%M%p", "%I%p", "%H:%M"):
        try:
            t = datetime.strptime(t_s, fmt)
            return d.replace(hour=t.hour, minute=t.minute).isoformat(timespec="minutes")
        except ValueError:
            continue
    return d.date().isoformat()


def _portal(sender: str) -> tuple[str, str]:
    dom = sender.rsplit("@", 1)[-1].lower()
    for d, v in PORTALS.items():
        if dom == d or dom.endswith("." + d):
            return v
    return "", ""


def parse_message(msg: EmailMessage) -> Bid | None:
    name, addr = parseaddr(msg.get("From", ""))
    portal, kind = _portal(addr)
    subject = re.sub(r"\s+", " ", str(msg.get("Subject", ""))).strip()
    text = body_text(msg)
    if not portal and not re.search(r"invitation to bid|request for (?:proposal|quote)|bid (?:due|opportunity)|\bITB\b|\bRFP\b|\bRFQ\b",
                                    subject + " " + text[:2000], re.I):
        return None   # not a bid email
    kind = kind or ("private" if re.search(r"invitation to bid|bid invite", subject, re.I) else "government")

    fields = {k: (rx.search(text).group(1).strip(" *|") if rx.search(text) else "") for k, rx in FIELD_RE.items()}
    title = fields["title"] or SUBJECT_NOISE.sub("", subject) or subject
    agency = fields["agency"] or re.sub(r"\b(via|from|notifications?|alerts?|no-?reply|team)\b", "", name or "", flags=re.I).strip(" -|")
    if agency.lower() in (portal.lower(), ""):
        agency = ""
    sol = SOL_RE.search(subject + "\n" + text)
    sol_no = (sol.group(1) or sol.group(2)).strip(" .") if sol else ""
    btype = TYPE_RE.search(subject + " " + text[:3000])
    urls = [u.rstrip(".,;") for u in URL_RE.findall(text) if not re.search(r"unsubscribe|preferences|privacy|logo|\.png|\.jpg|facebook|twitter|linkedin", u, re.I)]
    portal_urls = [u for u in urls if any(d in u for d in PORTALS)]
    contact = fields["contact"]
    emails = [e for e in EMAIL_RE.findall(contact or text) if not re.search(r"no-?reply|notifications?@|support@", e, re.I)]
    phones = PHONE_RE.findall(contact or "")
    try:
        posted = parsedate_to_datetime(msg.get("Date")).date().isoformat() if msg.get("Date") else ""
    except (TypeError, ValueError):
        posted = ""
    mid = (msg.get("Message-ID") or "").strip("<> ") or make_id(subject, posted)
    return Bid(
        source="inbox", external_id=make_id(sol_no or "", title.lower()) if sol_no else mid, kind=kind,
        title=title[:200], agency=agency[:120], solicitation_no=sol_no, bid_type=(btype.group(1).upper() if btype and len(btype.group(1)) <= 4 else (btype.group(1).title() if btype else "")),
        posted_date=posted, due_at=parse_due(subject + "\n" + text), url=(portal_urls or urls or [""])[0],
        description=text[:1500], location=fields["location"][:120],
        contact_name=re.sub(EMAIL_RE.pattern + "|" + PHONE_RE.pattern, "", contact).strip(" ,-|")[:80],
        contact_email=emails[0] if emails else "", contact_phone=phones[0] if phones else "",
        extra={"portal": portal, "subject": subject},
    )


def fetch(cfg: dict) -> Iterator[Bid]:
    icfg = cfg.get("bids", {}).get("inbox", {})
    host = os.environ.get("BIDS_IMAP_HOST") or icfg.get("host", "imap.gmail.com")
    user, pw = os.environ.get("BIDS_IMAP_USER", ""), os.environ.get("BIDS_IMAP_PASSWORD", "")
    if not (user and pw):
        raise RuntimeError("BIDS_IMAP_USER / BIDS_IMAP_PASSWORD not set")
    since = (date.today() - timedelta(days=int(icfg.get("days", 21)))).strftime("%d-%b-%Y")
    with imaplib.IMAP4_SSL(host) as M:
        M.login(user, pw)
        M.select(icfg.get("folder", "INBOX"), readonly=True)
        _, data = M.search(None, "SINCE", since)
        ids = data[0].split()[-int(icfg.get("max_messages", 400)):]
        for i in ids:
            _, parts = M.fetch(i, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if not raw:
                continue
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            try:
                b = parse_message(msg)
            except Exception as e:  # one odd email shouldn't stop the rest
                log.warning("could not parse bid email %r: %s", msg.get("Subject"), e)
                continue
            if b:
                yield b
