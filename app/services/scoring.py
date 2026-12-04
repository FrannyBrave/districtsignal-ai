"""Rule-based signal scoring: relevance (0-40) + urgency (0-30) + opportunity fit (0-30) = 0-100.

Every point awarded comes with a plain-English reason, so a rep can see why a signal ranks where it does.
The ideal customer profile below describes a K-12 literacy/math curriculum and assessment vendor.
"""

from datetime import date

from pydantic import BaseModel

CORE_CATEGORIES = {"literacy_curriculum", "math_curriculum", "assessment", "intervention"}
ADJACENT_CATEGORIES = {"professional_development", "edtech_platform"}

HOT_THRESHOLD = 70
WARM_THRESHOLD = 45
OFF_TARGET_RELEVANCE = 5  # relevance score given when no product category fits our offering


class ScoreInput(BaseModel):
    product_categories: list[str]
    deadline: str | None
    estimated_value_usd: int | None
    district_enrollment: int | None
    in_crm: bool


class Score(BaseModel):
    relevance: int
    urgency: int
    opportunity_fit: int
    total: int
    tier: str
    explanation: list[str]


def _relevance(categories: list[str]) -> tuple[int, str]:
    core = sorted(CORE_CATEGORIES.intersection(categories))
    adjacent = sorted(ADJACENT_CATEGORIES.intersection(categories))
    if core:
        return 40, f"Relevance 40/40: core product fit ({', '.join(core)})."
    if adjacent:
        return 25, f"Relevance 25/40: adjacent fit only ({', '.join(adjacent)})."
    return 5, f"Relevance 5/40: outside our offering ({', '.join(categories) or 'no categories'})."


def _urgency(deadline: str | None, today: date) -> tuple[int, str]:
    if not deadline:
        return 6, "Urgency 6/30: no dated deadline stated."
    try:
        due = date.fromisoformat(deadline)
    except ValueError:
        return 6, f"Urgency 6/30: deadline {deadline!r} is not a valid date."
    days = (due - today).days
    if days < 0:
        return 0, f"Urgency 0/30: deadline {deadline} has passed."
    for limit, points in ((30, 30), (90, 22), (180, 14)):
        if days <= limit:
            return points, f"Urgency {points}/30: deadline {deadline} is {days} days away (≤{limit})."
    return 8, f"Urgency 8/30: deadline {deadline} is {days} days away."


def _opportunity_fit(value: int | None, enrollment: int | None, in_crm: bool) -> tuple[int, list[str]]:
    reasons: list[str] = []
    if value is None:
        v = 3
        reasons.append("Fit +3: contract value not stated.")
    else:
        v = 15 if value >= 1_000_000 else 10 if value >= 250_000 else 5
        reasons.append(f"Fit +{v}: stated value ${value:,}.")
    if enrollment is None:
        e = 2
        reasons.append("Fit +2: district enrollment unknown.")
    else:
        e = 10 if enrollment >= 20_000 else 7 if enrollment >= 5_000 else 4
        reasons.append(f"Fit +{e}: enrollment {enrollment:,}.")
    c = 5 if in_crm else 0
    reasons.append("Fit +5: district is an existing HubSpot account." if in_crm
                   else "Fit +0: district is not yet in HubSpot.")
    return min(v + e + c, 30), reasons


def score_signal(data: ScoreInput, *, today: date) -> Score:
    relevance, r_reason = _relevance(data.product_categories)
    urgency, u_reason = _urgency(data.deadline, today)
    fit, f_reasons = _opportunity_fit(data.estimated_value_usd, data.district_enrollment, data.in_crm)
    total = relevance + urgency + fit
    tier = "hot" if total >= HOT_THRESHOLD else "warm" if total >= WARM_THRESHOLD else "cold"
    tier_reason = f"Total {total}/100 → {tier}."
    if relevance <= OFF_TARGET_RELEVANCE and tier != "cold":
        # Found in the live run: a large, urgent food-services RFP scored "warm". Urgency and deal size
        # must not promote a signal we cannot sell into.
        tier_reason = f"Total {total}/100, but capped at cold: outside our offering."
        tier = "cold"
    return Score(relevance=relevance, urgency=urgency, opportunity_fit=fit, total=total, tier=tier,
                 explanation=[r_reason, u_reason, *f_reasons, tier_reason])
