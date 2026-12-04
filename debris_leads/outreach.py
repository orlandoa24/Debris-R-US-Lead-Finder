"""Ready-to-use call script, text message and email for a lead."""
from __future__ import annotations

import re


def _first_name(name: str) -> str:
    name = (name or "").strip()
    if not name or re.search(r"\b(inc|llc|corp|company|co\.?|construction|roofing|homes)\b", name, re.I):
        return "there"
    return name.split()[0].title()


JOB_WORDS = {
    "roof": "re-roof", "addition": "addition", "kitchen": "kitchen remodel", "bathroom": "bathroom remodel",
    "remodel": "remodel", "alteration": "renovation", "demolition": "demo job", "storm_damage": "storm repair",
    "new_construction": "new build",
}


def scripts(p: dict, cfg: dict) -> dict[str, str]:
    biz = cfg.get("business", {})
    company = biz.get("name", "Debris R Us")
    phone = biz.get("phone", "")
    who = _first_name(p.get("contractor_name") or p.get("owner_name") or "")
    job = JOB_WORDS.get(p.get("primary_category") or "", "project")
    street = (p.get("address") or "").split(",")[0].title()
    size = p.get("est_size")
    hauls = p.get("est_hauls") or 1
    size_txt = f"{size}-yard" + (f" (about {hauls} hauls)" if hauls > 1 else "") if size else "dumpster"
    price = p.get("est_quote")
    price_txt = f"${price:,.0f}" if price else "a flat rate"
    sizes = cfg["pricing"]["sizes"]
    base = sizes.get(size, {}) if size else {}
    incl = f"{base.get('included_tons')} ton{'s' if base.get('included_tons', 1) > 1 else ''}" if base else "tonnage"
    stage = p.get("stage")
    timing = {
        "ready_to_issue": "Looks like the permit is about ready to issue",
        "in_review": "I saw the permit is in plan review now",
        "pre_submittal": "I saw the application just went in",
    }.get(stage, "I saw the permit application")

    call = (
        f"Hi {who}, this is ___ with {company}, the local roll-off dumpster company here in Sarasota.\n"
        f"{timing} for the {job} at {street}, and I wanted to get ahead of it for you.\n"
        f"For that job most crews use a {size_txt}. Ours is ${base.get('price', '')} with {incl}, a full week, "
        f"drop-off and pickup included. For this one I'd estimate about {price_txt} all-in.\n"
        f"We're local with our own trucks, so same-day or next-day drops are usually no problem.\n"
        f"Want me to pencil you in for when the permit issues? What's the best number to text the drop details to?"
    )
    sms = (
        f"Hi {who}, {company} here (local roll-off dumpsters). Saw the {job} permit at {street}. "
        f"{size_txt} est. {price_txt} incl. {incl}, 7 days, delivery & pickup. "
        f"Want us to hold one for your start date? {phone}"
    )
    email = (
        f"Subject: Dumpster for the {job} at {street}\n\n"
        f"Hi {who},\n\n"
        f"I'm with {company}, a locally owned roll-off dumpster service covering Palmetto through Venice. "
        f"{timing} for the {job} at {street}, so I wanted to reach out before you start.\n\n"
        f"Recommended: {size_txt}\nEstimated total: {price_txt}\n"
        f"Includes {incl}, up to 7 days, drop-off and pickup. "
        f"Extra tons ${cfg['pricing'].get('extra_ton', 85)}/ton, extra days ${cfg['pricing'].get('extra_day', 15)}/day.\n\n"
        f"Reply or call/text {phone} and we'll schedule the drop for your start date.\n\n"
        f"Thanks,\n{company}\n{phone}"
    )
    return {"call": call, "sms": sms, "email": email}
