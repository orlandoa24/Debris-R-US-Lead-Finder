"""Price a bid from your costs instead of your retail sheet.

Public and GC bids are won on price per pull / per ton, so this works from what a pull costs you
(truck time + landfill fees + can wear) and adds your margin. Every cost input lives in
config.yaml under `costs:`. The defaults are placeholders: put in your real numbers.
"""
from __future__ import annotations

import math
from typing import Any

from ..estimate import quote as retail_quote

DEFAULT_COSTS = {
    "truck_hour": 95.0,            # driver + fuel + insurance + maintenance + payment, per truck-hour
    "disposal_per_ton": 0.0,       # landfill / transfer station tipping fee. SET THIS.
    "can_day": 4.0,                # container wear + depreciation per can per day on site
    "service_minutes": 35,         # on-site time per pull: swap, tarp, paperwork
    "dump_minutes": 25,            # time at the landfill / transfer station per load
    "avg_mph": 28,
    "landfill_extra_miles": 12,    # site → landfill → back, beyond the site's distance from the yard
    "truck_hours_per_week": 50,    # per truck
    "margin_pct": 25,
}


def costs(cfg: dict) -> dict[str, float]:
    return {**DEFAULT_COSTS, **(cfg.get("costs") or {})}


def price_contract(cfg: dict, *, size: int = 30, pulls_per_month: float = 4, tons_per_pull: float = 3.0,
                   months: float = 12, one_way_miles: float = 10, cans_on_site: int = 1,
                   margin_pct: float | None = None, days_per_pull: float | None = None) -> dict[str, Any]:
    """Recurring service (a can on site, swapped N times a month) or a one-off job (months=0, pulls=N)."""
    c = costs(cfg)
    margin = (c["margin_pct"] if margin_pct is None else margin_pct) / 100.0
    margin = min(max(margin, 0.0), 0.9)
    total_pulls = pulls_per_month * months if months else pulls_per_month
    drive_miles = 2 * one_way_miles + c["landfill_extra_miles"]
    hours_per_pull = drive_miles / max(c["avg_mph"], 1) + (c["service_minutes"] + c["dump_minutes"]) / 60.0
    truck_cost = hours_per_pull * c["truck_hour"]
    disposal = tons_per_pull * c["disposal_per_ton"]
    if days_per_pull is None:
        days_per_pull = (30.0 / pulls_per_month) if months and pulls_per_month else 7
    if months and pulls_per_month:
        # Cans sit on site all month; spread their cost over the month's pulls.
        can_cost = max(cans_on_site, 1) * 30 * c["can_day"] / pulls_per_month
    else:
        can_cost = days_per_pull * c["can_day"]
    cost_per_pull = truck_cost + disposal + can_cost
    price_per_pull = cost_per_pull / (1 - margin)
    # Overweight: never below your posted extra-ton rate.
    per_ton = max(cfg["pricing"].get("extra_ton", 85), c["disposal_per_ton"] / (1 - margin))
    retail = retail_quote(size, tons_per_pull, int(round(days_per_pull)), cfg["pricing"])["total"]

    weeks = (months * 4.345) if months else max(total_pulls / 5, 1)
    hours_needed_week = total_pulls * hours_per_pull / weeks
    hours_avail_week = cfg["business"].get("trucks", 2) * c["truck_hours_per_week"]
    fleet = cfg.get("fleet", {})
    owned = fleet.get(size) or fleet.get(str(size)) or 0

    warnings = []
    if not c["disposal_per_ton"]:
        warnings.append("Disposal cost per ton is 0. Set costs.disposal_per_ton in config.yaml to your landfill rate.")
    if hours_needed_week > 0.35 * hours_avail_week:
        warnings.append(f"This contract would use {hours_needed_week / hours_avail_week:.0%} of your truck hours.")
    if months and cans_on_site > owned * 0.4:
        warnings.append(f"Ties up {cans_on_site} of your {owned} {size}-yard cans for {months:g} months.")
    if price_per_pull < retail * 0.7:
        warnings.append(f"Bid price is {1 - price_per_pull / retail:.0%} under your retail ${retail:,.0f}: "
                        "fine for volume, but make sure the volume is guaranteed.")

    return {
        "inputs": {"size": size, "pulls_per_month": pulls_per_month, "tons_per_pull": tons_per_pull,
                   "months": months, "one_way_miles": one_way_miles, "cans_on_site": cans_on_site,
                   "margin_pct": round(margin * 100, 1), "days_per_pull": round(days_per_pull, 1)},
        "total_pulls": round(total_pulls, 1),
        "hours_per_pull": round(hours_per_pull, 2),
        "cost_lines": [
            ("Truck time", f"{hours_per_pull:.2f} h × ${c['truck_hour']:.0f}", round(truck_cost, 2)),
            ("Disposal", f"{tons_per_pull:g} t × ${c['disposal_per_ton']:.0f}", round(disposal, 2)),
            ("Container", (f"{max(cans_on_site, 1)} can(s) × 30 days × ${c['can_day']:.0f} ÷ {pulls_per_month:g} pulls"
                           if months and pulls_per_month else f"{days_per_pull:.1f} days × ${c['can_day']:.0f}"),
             round(can_cost, 2)),
        ],
        "cost_per_pull": round(cost_per_pull, 2),
        "price_per_pull": math.ceil(price_per_pull / 5) * 5,
        "price_per_ton_over": round(per_ton, 2),
        "price_per_yard": round(price_per_pull / size, 2),
        "retail_per_pull": retail,
        "contract_value": round(math.ceil(price_per_pull / 5) * 5 * total_pulls, 2),
        "profit": round((math.ceil(price_per_pull / 5) * 5 - cost_per_pull) * total_pulls, 2),
        "truck_hours_week": round(hours_needed_week, 1),
        "truck_hours_available_week": hours_avail_week,
        "warnings": warnings,
    }
