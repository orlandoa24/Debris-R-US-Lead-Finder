"""Lead score 0-100: how worth a phone call this permit is right now."""
from __future__ import annotations

from datetime import date


def score_lead(*, categories: list[str], stage: str, applied: date | None, job_value: float | None,
               distance_mi: float | None, in_area: bool, has_contractor_phone: bool,
               contractor_permit_count: int, owner_builder: bool, category_weights: dict[str, dict],
               today: date | None = None) -> tuple[int, list[str]]:
    today = today or date.today()
    pts = 0
    why: list[str] = []

    real = [c for c in categories if not c.startswith("_")]
    if real:
        w = max(category_weights.get(c, {}).get("weight", 15) for c in real)
        pts += w
        why.append(f"+{w} job type ({', '.join(real)})")
    if "_light" in categories:
        pts -= 10
        why.append("-10 light job (pergola/deck), little to tear out")

    stage_pts = {"ready_to_issue": 25, "in_review": 18, "pre_submittal": 14, "unknown": 8}.get(stage, -40)
    pts += stage_pts
    why.append(f"{'+' if stage_pts >= 0 else ''}{stage_pts} stage ({stage.replace('_', ' ')})")

    if applied:
        age = (today - applied).days
        rec = 15 if age <= 3 else 10 if age <= 7 else 6 if age <= 14 else 3 if age <= 30 else 0
        if rec:
            pts += rec
            why.append(f"+{rec} applied {age}d ago")

    if job_value:
        vp = 15 if job_value >= 100_000 else 10 if job_value >= 50_000 else 6 if job_value >= 20_000 else 3 if job_value >= 8_000 else 0
        if vp:
            pts += vp
            why.append(f"+{vp} job value ${job_value:,.0f}")

    if not in_area:
        pts -= 30
        why.append("-30 outside service area")
    elif distance_mi is not None:
        dp = 10 if distance_mi <= 10 else 6 if distance_mi <= 20 else 3 if distance_mi <= 30 else -5
        pts += dp
        why.append(f"{'+' if dp >= 0 else ''}{dp} {distance_mi:.0f} mi from yard")

    if has_contractor_phone:
        pts += 5
        why.append("+5 contractor phone on file")
    if contractor_permit_count >= 3:
        pts += 5
        why.append(f"+5 repeat contractor ({contractor_permit_count} permits): account opportunity")
    if owner_builder:
        pts += 3
        why.append("+3 owner-builder (no hauler relationship)")

    return max(0, min(100, pts)), why
