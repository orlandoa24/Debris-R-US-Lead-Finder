"""Turn a permit into a dumpster recommendation and a price quote.

The numbers are industry rules of thumb. They are meant to give the caller a confident
opening quote ("you're looking at a 20-yard, about $535 with the extra ton"), not an invoice.
Tune the constants below as you learn your own customers' jobs.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

# Roof tear-off per 100 sq ft ("square"): (pounds, loose cubic yards)
ROOF_MATERIALS = {
    "shingle": (250, 0.60),
    "tile": (950, 0.90),
    "metal": (120, 0.90),
    "flat": (300, 0.60),
}
MAX_TONS_PER_HAUL = 5.0       # what one truck/container can legally/safely carry
FILL_FACTOR = 0.95            # don't plan on filling a can past ~95%
DEFAULT_ROOF_SQUARES = 28     # ~2,200 sq ft single-story Florida home
ROOF_DOLLARS_PER_SQUARE = 650  # used to back into squares from job value


@dataclass
class Estimate:
    size: int                 # 10 / 20 / 30 yard
    hauls: int                # number of drop/pull cycles
    tons: float               # total estimated tonnage
    cubic_yards: float
    days: int                 # total rental days expected
    quote: float              # total dollars
    breakdown: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        h = f" × {self.hauls}" if self.hauls > 1 else ""
        return f"{self.size}-yard{h}"


_SQUARES = re.compile(
    r"(?<![\d,.])(\d{1,3}(?:\.\d+)?)\s*(?:squares?\b(?!\s*f(?:ee|oo)t)|sqs?\b(?!\.?\s*f)|sq\.(?!\s*f))", re.I)
_SQ_PREFIX = re.compile(r"\b(?:sq|squares?)\s*[:#=]?\s*(\d{1,3}(?:\.\d+)?)\b(?!\s*(?:sq|s\.?f|f(?:ee|oo)?t|')|,\d)", re.I)
_SQFT = re.compile(r"(\d{1,2},?\d{3}|\d{3})\s*(?:sq\.?\s*f(?:ee)?t|sf\b|square\s*f(?:ee|oo)t|sqft)", re.I)


def roof_squares(text: str, job_value: float | None) -> tuple[float, str]:
    m = _SQUARES.search(text or "") or _SQ_PREFIX.search(text or "")
    if m:
        v = float(m.group(1))
        if 3 <= v <= 400:
            return v, "from permit description"
    m = _SQFT.search(text or "")
    if m:
        v = float(m.group(1).replace(",", "")) / 100
        if 3 <= v <= 400:
            return v, "from square footage in description"
    if job_value and job_value > 2000:
        v = max(8.0, min(80.0, job_value / ROOF_DOLLARS_PER_SQUARE))
        return round(v), "estimated from job value"
    return DEFAULT_ROOF_SQUARES, "typical house (no size on permit)"


def roof_material(text: str) -> str:
    t = (text or "").lower()
    if re.search(r"\btile|\bclay|\bconcrete tile|\bbarrel", t):
        return "tile"
    if re.search(r"\bmetal|\bstanding seam|\b5[- ]?v\b|exposed fastener|\bgalvalume", t):
        return "metal"
    if re.search(r"\bflat|\bmod(ified)? ?bit|\btpo\b|\bbuilt[- ]?up|\bepdm|\bsingle[- ]ply|\blow slope", t):
        return "flat"
    return "shingle"


def _layers(text: str) -> int:
    m = re.search(r"(\d)\s*(?:layers|layer)", text or "", re.I)
    if m:
        return max(1, min(3, int(m.group(1))))
    if re.search(r"two layers|2 layers|double layer", text or "", re.I):
        return 2
    return 1


def _job(categories: list[str], text: str, value: float | None) -> tuple[float, float, int, list[str]]:
    """Return (cubic yards, tons, days, explanation lines) for the whole job."""
    v = value or 0
    cy = tons = 0.0
    days = 0
    why: list[str] = []
    cats = set(categories)
    t = text or ""

    if "roof" in cats:
        sq, src = roof_squares(t, value if cats <= {"roof", "storm_damage"} else None)
        mat = roof_material(t)
        layers = _layers(t)
        lb, cyps = ROOF_MATERIALS[mat]
        r_tons = sq * lb * layers / 2000
        r_cy = sq * cyps * layers
        cy += r_cy
        tons += r_tons
        days = max(days, 4)
        why.append(f"Roof: {sq:g} squares {mat}{' ×%d layers' % layers if layers > 1 else ''} ({src}) "
                   f"≈ {r_cy:.0f} yd³ / {r_tons:.1f} t")

    if "demolition" in cats:
        if re.search(r"mobile home|manufactured", t, re.I):
            d_cy, d_t = 40, 8
            why.append("Demo: mobile home ≈ 40 yd³ / 8 t")
        elif re.search(r"interior|partial|non[- ]?load|wall|kitchen|bath|shed|garage|pool enclosure|lanai", t, re.I):
            d_cy, d_t = 15, 2.5
            why.append("Demo: partial/interior ≈ 15 yd³ / 2.5 t")
        else:
            m = _SQFT.search(t)
            sqft = float(m.group(1).replace(",", "")) if m else 1600
            d_cy = round(sqft * 0.04)
            d_t = round(sqft * 0.012, 1)
            why.append(f"Demo: whole structure ~{sqft:.0f} sq ft ≈ {d_cy} yd³ / {d_t} t (frame only; slab/concrete extra)")
        cy += d_cy
        tons += d_t
        days = max(days, 5)

    if "addition" in cats:
        if v >= 150_000:
            a_cy, a_t = 40, 5
        elif v and v < 40_000:
            a_cy, a_t = 14, 2
        else:
            a_cy, a_t = 24, 3
        cy += a_cy
        tons += a_t
        days = max(days, 21)
        why.append(f"Addition{f' (${v:,.0f} job)' if v else ''} ≈ {a_cy} yd³ / {a_t} t")

    if "kitchen" in cats:
        if v and v < 20_000:
            k_cy, k_t = 8, 1.2
        elif v >= 60_000:
            k_cy, k_t = 22, 3
        else:
            k_cy, k_t = 14, 2
        cy += k_cy
        tons += k_t
        days = max(days, 10)
        why.append(f"Kitchen tear-out ≈ {k_cy} yd³ / {k_t} t")

    if "bathroom" in cats:
        multi = re.search(r"bathrooms|baths\b|\b(two|2|three|3|all) bath", t, re.I)
        b_cy, b_t = (12, 1.8) if multi else (6, 1.0)
        cy += b_cy
        tons += b_t
        days = max(days, 7)
        why.append(f"{'Multiple bathrooms' if multi else 'Bathroom'} (tile, tub, vanity) ≈ {b_cy} yd³ / {b_t} t")

    if ("remodel" in cats or "alteration" in cats) and not cats & {"kitchen", "bathroom", "addition"}:
        big = re.search(r"whole house|entire|gut|complete interior|full interior|all interior", t, re.I)
        if "_light" in cats:
            r_cy, r_t = 5, 0.6
        elif v and v < 15_000 and not big:
            r_cy, r_t = 7, 1
        elif (v and v < 60_000) or (not v and not big):
            r_cy, r_t = 14, 2
        elif v < 150_000 and not big:
            r_cy, r_t = 24, 3
        else:
            r_cy, r_t = 40, 5
        cy += r_cy
        tons += r_t
        days = max(days, 14)
        why.append(f"{'Remodel' if 'remodel' in cats else 'Alteration'}{f' (${v:,.0f} job)' if v else ''} ≈ {r_cy} yd³ / {r_t} t")

    if "storm_damage" in cats and "roof" not in cats:
        cy += 14
        tons += 2
        days = max(days, 7)
        why.append("Storm/water damage tear-out ≈ 14 yd³ / 2 t")

    if "new_construction" in cats:
        cy += 40
        tons += 4
        days = max(days, 60)
        why.append("New construction: ~2 pulls of a 30 over the build")

    if cy == 0:
        cy, tons, days = 10, 1.5, 7
        why.append("General job ≈ 10 yd³ / 1.5 t")
    return cy, tons, days or 7, why


def estimate(categories: list[str], description: str, job_value: float | None, pricing: dict) -> Estimate:
    cy, tons, days, why = _job(categories, description, job_value)
    sizes = sorted(pricing["sizes"])
    largest = sizes[-1]
    size = next((s for s in sizes if cy <= s * FILL_FACTOR), largest)
    hauls = max(1, math.ceil(cy / (size * FILL_FACTOR)))
    hauls = max(hauls, math.ceil(tons / MAX_TONS_PER_HAUL))
    # If the weight forces extra hauls anyway, a smaller can may be the better fit.
    while size != sizes[0]:
        smaller = sizes[sizes.index(size) - 1]
        if cy / hauls <= smaller * FILL_FACTOR:
            size = smaller
        else:
            break

    spec = pricing["sizes"][size]
    included_days = pricing.get("included_days", 7)
    extra_ton_rate = pricing.get("extra_ton", 85)
    extra_day_rate = pricing.get("extra_day", 15)
    days_per_haul = max(1, math.ceil(days / hauls))
    tons_per_haul = tons / hauls

    lines: list[str] = []
    total = 0.0
    base = spec["price"] * hauls
    total += base
    lines.append(f"{hauls} × {size}-yard @ ${spec['price']} = ${base:,.0f}")
    over_tons = max(0.0, tons_per_haul - spec["included_tons"])
    if over_tons > 0:
        billable = math.ceil(over_tons * 2) / 2  # quote in half-ton steps
        c = billable * extra_ton_rate * hauls
        total += c
        lines.append(f"Est. {billable:g} extra ton(s)/haul × ${extra_ton_rate} × {hauls} = ${c:,.0f}")
    over_days = max(0, days_per_haul - included_days)
    if over_days > 0:
        c = over_days * extra_day_rate * hauls
        total += c
        lines.append(f"Est. {over_days} extra day(s)/haul × ${extra_day_rate} × {hauls} = ${c:,.0f}")

    notes = []
    mat = roof_material(description) if "roof" in categories else None
    if mat == "tile":
        notes.append("Tile roof: very heavy. Fill the can no more than half full, or plan extra hauls.")
    if hauls > 1:
        notes.append(f"Plan {hauls} swaps. Offer a multi-haul package price.")
    if tons_per_haul > spec["included_tons"] + 1:
        notes.append("Heavy load: quote the overage up front so there are no surprises.")

    return Estimate(size=size, hauls=hauls, tons=round(tons, 1), cubic_yards=round(cy, 1), days=days,
                    quote=round(total, 2), breakdown=why + lines, notes=notes)


def quote(size: int, tons: float, days: int, pricing: dict) -> dict:
    """Simple price calculator used by the dashboard's quote widget."""
    spec = pricing["sizes"][int(size)]
    over_tons = max(0.0, tons - spec["included_tons"])
    over_days = max(0, days - pricing.get("included_days", 7))
    total = spec["price"] + over_tons * pricing.get("extra_ton", 85) + over_days * pricing.get("extra_day", 15)
    return {"size": int(size), "base": spec["price"], "extra_tons": round(over_tons, 2),
            "extra_days": over_days, "total": round(total, 2)}
