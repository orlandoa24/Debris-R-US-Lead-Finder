"""Is this solicitation dumpster work, and how good a fit is it?

Two kinds of matches:
  direct    we bid it ourselves: roll-off rental, debris hauling, storm debris, demolition debris, cleanups
  supplier  a construction/renovation project: we don't bid it, we pitch the GCs who do (and the winner)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

DIRECT_TERMS: list[tuple[str, int]] = [
    (r"roll[- ]?off", 45), (r"dumpsters?", 45), (r"open[- ]top (?:containers?|boxes)", 40),
    (r"container (?:rental|service)s?", 35), (r"construction (?:and|&) demolition debris|c ?& ?d debris", 40),
    (r"(?:storm|disaster|hurricane|vegetative|vegetation) debris", 40), (r"debris (?:removal|hauling|management|monitoring)", 40),
    (r"(?:solid )?waste (?:hauling|removal|collection|disposal) services?", 30), (r"hauling services?", 25),
    (r"junk removal|trash removal|clean[- ]?out", 30), (r"demolition", 25), (r"clean[- ]?up", 15),
    (r"land clearing|site clearing|lot clearing", 20), (r"recycling services?", 15), (r"scrap metal", 10),
]
SUPPLIER_TERMS: list[tuple[str, int]] = [
    (r"re-?roof(?:ing)?|roof replacement|roofing", 25), (r"renovation|remodel(?:ing)?|rehabilitation", 20),
    (r"(?:building|facility) improvements?|interior build[- ]?out|tenant improvements?", 18),
    (r"new construction|construction of|design[- ]build|general contractor|construction manager", 15),
    (r"abatement", 12), (r"flooring replacement|restroom (?:renovation|remodel)", 15), (r"hardening|repairs?", 8),
]
NEGATIVE_TERMS = re.compile(
    r"software|licens(?:e|ing)|consult(?:ing|ant)|audit|insurance|medical|pharmac|uniforms?|vehicles? (?:purchase|lease)|"
    r"janitorial|food service|legal services|banking|printing|it services|telecom|elevator maintenance|"
    r"hazardous waste|biohazard|medical waste|septic|grease trap", re.I)
DIRECT_NAICS = {"562111", "562119", "562219", "562212", "562998", "238910", "484220"}
SUPPLIER_NAICS = {"236220", "236118", "236116", "238160", "238390", "238990", "237310"}


@dataclass
class Match:
    match_type: str = ""            # direct | supplier | "" (not relevant)
    relevance: int = 0              # 0-100
    terms: list[str] = field(default_factory=list)
    why: list[str] = field(default_factory=list)


def _local(text: str, cfg: dict) -> bool:
    places = [p.lower() for p in cfg.get("bids", {}).get("local_places", [])]
    t = text.lower()
    return any(p in t for p in places)


def due_date(due_at: str | None) -> date | None:
    if not due_at:
        return None
    try:
        return datetime.fromisoformat(due_at[:19]).date()
    except ValueError:
        try:
            return date.fromisoformat(due_at[:10])
        except ValueError:
            return None


def score_bid(title: str, description: str, agency: str, location: str, naics: str, set_aside: str,
              due_at: str | None, cfg: dict, kind: str = "government") -> Match:
    text = " ".join(x for x in (title, description) if x)
    m = Match()
    direct = sum(w for pat, w in DIRECT_TERMS if re.search(pat, text, re.I))
    supplier = sum(w for pat, w in SUPPLIER_TERMS if re.search(pat, text, re.I))
    m.terms = [re.search(pat, text, re.I).group(0).lower()
               for pat, _ in DIRECT_TERMS + SUPPLIER_TERMS if re.search(pat, text, re.I)]
    naics = (naics or "").strip()[:6]
    if naics in DIRECT_NAICS:
        direct += 30
        m.why.append(f"+30 NAICS {naics} (waste/site work)")
    elif naics in SUPPLIER_NAICS:
        supplier += 15
        m.why.append(f"+15 NAICS {naics} (construction)")
    if NEGATIVE_TERMS.search(title or "") and direct < 40:
        m.why.append("off-topic title")
        return m
    if direct >= 25:
        m.match_type, base = "direct", min(60, direct)
    elif supplier >= 15 or direct >= 15:
        m.match_type, base = "supplier", min(35, supplier + direct)
    else:
        return m
    m.why.insert(0, f"+{base} {'we can bid this' if m.match_type == 'direct' else 'project that will need dumpsters'}"
                    f" ({', '.join(m.terms[:4])})")
    score = base
    if _local(" ".join(x for x in (agency, location, title) if x), cfg):
        score += 20
        m.why.append("+20 in your service area")
    elif kind == "government" and location and not re.search(r"\bFL\b|florida", location, re.I):
        score -= 25
        m.why.append("-25 outside Florida")
    if set_aside and re.search(r"small business|sba|8\(a\)|hubzone|wosb|sdvosb|veteran", set_aside, re.I):
        score += 5
        m.why.append(f"+5 set-aside: {set_aside}")
    d = due_date(due_at)
    if d:
        days = (d - date.today()).days
        if days < 0:
            score -= 100
            m.why.append("closed")
        elif days < 3:
            score -= 15
            m.why.append(f"-15 due in {days}d (tight)")
        elif days <= 30:
            score += 10
            m.why.append(f"+10 due in {days}d")
    m.relevance = max(0, min(100, score))
    return m
