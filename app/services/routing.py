"""Rule-based routing: decides which CRM actions a scored signal deserves, and who owns the follow-up.

Inputs: tier (from relevance + urgency + fit), urgency, whether the district is a HubSpot account, and
that account's owner. Every decision carries a plain-English reason that is stored with the action.
"""

from pydantic import BaseModel

from app.services.scoring import OFF_TARGET_RELEVANCE


class RouteInput(BaseModel):
    tier: str  # hot | warm | cold
    relevance: int
    urgency: int
    hubspot_company_id: str | None
    account_owner_id: str | None
    default_owner_id: str | None


class RouteDecision(BaseModel):
    route: str
    create_company: bool = False
    add_note: bool = False
    add_task: bool = False
    task_owner_id: str | None = None
    task_priority: str | None = None  # HubSpot: LOW | MEDIUM | HIGH
    task_due_in_days: int | None = None
    reason: str


def route_signal(r: RouteInput) -> RouteDecision:
    in_crm = r.hubspot_company_id is not None

    if r.relevance <= OFF_TARGET_RELEVANCE:
        return RouteDecision(route="ignore", reason="Outside our offering: no CRM activity.")
    if r.tier == "cold":
        if in_crm:
            return RouteDecision(route="note_only", add_note=True,
                                 reason="Cold but relevant: log context on the account, no task.")
        return RouteDecision(route="ignore", reason="Cold signal on a district not in HubSpot: no CRM activity.")
    if r.tier == "warm" and not in_crm:
        return RouteDecision(route="watchlist",
                             reason="Warm signal on a district not in HubSpot: watch, create the account only when hot.")

    hot = r.tier == "hot"
    # Hot with a deadline inside 90 days (urgency >= 22) gets next-day follow-up.
    due = 1 if hot and r.urgency >= 22 else 2 if hot else 5
    priority = "HIGH" if hot else "MEDIUM"

    if not in_crm:
        return RouteDecision(
            route="new_account", create_company=True, add_note=True, add_task=True,
            task_owner_id=r.default_owner_id, task_priority=priority, task_due_in_days=due,
            reason="Hot signal on a district not in HubSpot: create the account and assign follow-up to the "
                   + ("default owner." if r.default_owner_id else "unassigned queue (no default owner set)."),
        )
    if r.account_owner_id:
        return RouteDecision(
            route="account_owner", add_note=True, add_task=True, task_owner_id=r.account_owner_id,
            task_priority=priority, task_due_in_days=due,
            reason=f"{r.tier.capitalize()} signal on an owned account: task to the account owner, due in {due} day(s).",
        )
    return RouteDecision(
        route="unowned_account", add_note=True, add_task=True, task_owner_id=r.default_owner_id,
        task_priority=priority, task_due_in_days=due,
        reason=f"{r.tier.capitalize()} signal on an account with no owner: task to the "
               + ("default owner" if r.default_owner_id else "unassigned queue") + f", due in {due} day(s).",
    )
