"""CRM synchronization with human approval.

  plan     (read-only)   scored signals -> routing -> proposed actions, stored as 'pending_approval'
  review   (human)       approve / reject each proposed action; the payload is frozen, so you approve
                         exactly what will be sent
  execute  (writes)      runs approved actions in order; requires HUBSPOT_ALLOW_WRITES=true

Duplicate prevention: every action has a unique dedupe key (re-planning is a no-op), and
create_company searches HubSpot by domain first, linking an existing company instead of creating one.
"""

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from html import escape

from pydantic import BaseModel

from app.integrations.hubspot.client import HubSpotClient
from app.integrations.hubspot.errors import HubSpotError, HubSpotWritesDisabledError
from app.integrations.hubspot.models import CompanyWrite
from app.services.normalization import US_STATES
from app.services.routing import RouteInput, route_signal
from app.services.runs import tracked_run
from app.services.signal_service import SignalService, SignalView
from app.storage import repository as repo

logger = logging.getLogger(__name__)

STATE_NAMES = {code: name.title() for name, code in US_STATES.items()}
# HubSpot search is eventually consistent; only conclude "the write did not happen" after this long.
RECONCILE_GRACE = timedelta(minutes=2)


def ref_token(action_id: int) -> str:
    """Single search token embedded in every note/task we create, so its existence can be checked later."""
    return f"DSREF{action_id:06d}"
COMPANY_READ_PROPERTIES = ["name", "domain", "city", "state", "industry", "hubspot_owner_id"]


class CrmAction(BaseModel):
    id: int
    action_type: str
    status: str
    district_id: str
    signal_id: int | None
    hubspot_company_id: str | None
    depends_on: int | None
    route: str
    routing_reason: str
    payload: dict
    attempts: int
    last_error: str | None
    hubspot_object_id: str | None
    reviewed_by: str | None
    reviewed_at: str | None
    review_note: str | None
    created_at: str
    executed_at: str | None


class PlanResult(BaseModel):
    run_id: int
    signals_considered: int
    routes: dict[str, int]
    actions_created: int
    actions_already_planned: int


class ExecuteResult(BaseModel):
    run_id: int
    succeeded: list[dict]
    failed: list[dict]
    waiting_on_dependency: list[int]
    reconciled: list[dict] = []          # ambiguous writes confirmed in HubSpot (not re-sent)
    needs_reconciliation: list[dict] = []  # outcome still unknown: never re-sent until resolved


def row_to_action(row: sqlite3.Row) -> CrmAction:
    return CrmAction(**{**dict(row), "payload": json.loads(row["payload"])})


def _note_html(s: SignalView, provenance: str) -> str:
    lines = [
        "<p><strong>[SYNTHETIC TEST DATA]</strong></p>" if provenance == "synthetic" else "",
        f"<p><strong>DistrictSignal buying signal: {escape(s.signal_type)}</strong> "
        f"(score {s.score['total']}/100, {escape(s.score['tier'])})</p>",
        f"<p>{escape(s.summary)}</p>",
        "<ul>",
        f"<li>Reference: {escape(s.reference_id or 'n/a')}</li>",
        f"<li>Deadline: {escape(s.deadline or 'not stated')}</li>",
        f"<li>Value: {f'${s.estimated_value_usd:,}' if s.estimated_value_usd else 'not stated'}</li>",
        f"<li>Funding: {escape(s.funding_source or 'n/a')}</li>",
        "</ul>",
        f"<p>Evidence: “{escape(s.evidence)}”</p>",
        "<p>Why this score:</p><ul>" + "".join(f"<li>{escape(x)}</li>" for x in s.score["explanation"]) + "</ul>",
    ]
    if s.prediction:
        p = s.prediction
        lines.extend([
            f"<p><strong>Predictive qualified-pipeline probability: {p['probability']:.0%}</strong> "
            f"(base rate {p['base_rate']:.0%}, {escape(p['confidence_band'])} confidence, "
            f"model v{escape(p['model_version'])}, {escape(p['data_provenance'])} training data)</p>",
            f"<p>Recommended action: {escape(p['suggested_action'])}</p>",
        ])
        drivers = p.get("top_positive_drivers", []) + p.get("top_negative_drivers", [])
        if drivers:
            lines.append(
                "<p>Why the model suggests this:</p><ul>"
                + "".join(f"<li>{escape(x)}</li>" for x in drivers)
                + "</ul>"
            )
    return "".join(lines)


class CrmSyncService:
    def __init__(self, conn: sqlite3.Connection, *, default_owner_id: str | None = None,
                 max_attempts: int = 3, today: date | None = None,
                 now: "Callable[[], datetime] | None" = None) -> None:
        self._conn = conn
        self._now = now or (lambda: datetime.now(UTC))
        self._default_owner_id = default_owner_id
        self._max_attempts = max_attempts
        self._today = today or date.today()

    # ---------- plan (read-only against HubSpot) ----------

    def plan(self, hubspot: HubSpotClient) -> PlanResult:
        with tracked_run(self._conn, "crm_plan") as stats:
            routes: dict[str, int] = {}
            created = existing = considered = 0
            companies: dict[str, dict] = {}

            for s in SignalService(self._conn, None, today=self._today).list_signals():
                if not s.score or not s.district_id:
                    continue
                considered += 1
                district = repo.get_district(self._conn, s.district_id)
                company_id = district["hubspot_company_id"]
                if company_id and company_id not in companies:
                    companies[company_id] = hubspot.get_company(company_id, properties=COMPANY_READ_PROPERTIES).properties
                props = companies.get(company_id, {})
                if company_id:
                    repo.set_hubspot_owner(self._conn, s.district_id, props.get("hubspot_owner_id"))

                decision = route_signal(RouteInput(
                    tier=s.score["tier"], relevance=s.score["relevance"], urgency=s.score["urgency"],
                    hubspot_company_id=company_id, account_owner_id=props.get("hubspot_owner_id"),
                    default_owner_id=self._default_owner_id,
                ))
                routes[decision.route] = routes.get(decision.route, 0) + 1
                base = {"district_id": s.district_id, "signal_id": s.id, "hubspot_company_id": company_id,
                        "route": decision.route, "routing_reason": decision.reason}
                proposals: list[dict] = []

                if decision.create_company:
                    proposals.append({**base, "signal_id": None, "dedupe_key": f"create_company:{s.district_id}",
                                      "action_type": "create_company", "payload": json.dumps({"properties": {
                                          "name": district["name"], "domain": district["domain"],
                                          "city": district["city"], "state": STATE_NAMES.get(district["state"]),
                                          "country": "United States", "industry": "PRIMARY_SECONDARY_EDUCATION",
                                          # new accounts are owned by the follow-up owner, so they don't
                                          # re-route as "unowned" on the next plan
                                          **({"hubspot_owner_id": decision.task_owner_id}
                                             if decision.task_owner_id else {})}})})
                elif company_id and (decision.add_note or decision.add_task):
                    fill = self._missing_fields(district, props)
                    if fill:
                        proposals.append({**base, "signal_id": None, "action_type": "update_company",
                                          "dedupe_key": f"update_company:{s.district_id}:{','.join(sorted(fill))}",
                                          "payload": json.dumps({"properties": fill}),
                                          "routing_reason": "Fill blank HubSpot fields from district data "
                                                            "(existing values are never overwritten)."})
                if decision.add_note:
                    proposals.append({**base, "dedupe_key": f"note:signal:{s.id}", "action_type": "create_note",
                                      "payload": json.dumps({"body_html": _note_html(s, s.data_provenance)})})
                if decision.add_task:
                    due = datetime.combine(self._today + timedelta(days=decision.task_due_in_days),
                                           time(15, 0), tzinfo=UTC)
                    synthetic = "[SYNTHETIC] " if s.data_provenance == "synthetic" else ""
                    proposals.append({**base, "dedupe_key": f"task:signal:{s.id}", "action_type": "create_task",
                                      "payload": json.dumps({
                                          "subject": f"{synthetic}Follow up: {s.signal_type} – {district['name']}"[:200],
                                          "body": f"{s.summary}\nScore {s.score['total']}/100 ({s.score['tier']}). "
                                                  f"{decision.reason}",
                                          "due": due.isoformat(), "priority": decision.task_priority,
                                          "owner_id": decision.task_owner_id})})

                create_id = None
                for proposal in proposals:
                    if proposal["action_type"] in ("create_note", "create_task") and decision.create_company:
                        proposal["depends_on"] = create_id
                    new_id = repo.insert_crm_action(self._conn, proposal)
                    if new_id is None:
                        existing += 1
                        new_id = repo.get_crm_action_by_key(self._conn, proposal["dedupe_key"])["id"]
                    else:
                        created += 1
                    if proposal["action_type"] == "create_company":
                        create_id = new_id

            stats.update(signals_considered=considered, routes=routes, actions_created=created,
                         actions_already_planned=existing)
            return PlanResult(run_id=stats["run_id"], signals_considered=considered, routes=routes,
                              actions_created=created, actions_already_planned=existing)

    @staticmethod
    def _missing_fields(district: sqlite3.Row, props: dict) -> dict[str, str]:
        ours = {"domain": district["domain"], "city": district["city"], "state": STATE_NAMES.get(district["state"]),
                "country": "United States"}  # every district is validated as a US state
        return {k: v for k, v in ours.items() if v and not (props.get(k) or "").strip()}

    # ---------- review (human approval) ----------

    def list_actions(self, status: str | None = None) -> list[CrmAction]:
        return [row_to_action(r) for r in repo.list_crm_actions(self._conn, status)]

    def review(self, action_ids: list[int], *, approve: bool, reviewer: str, note: str | None) -> dict:
        done, skipped = [], []
        for action_id in action_ids:
            ok = repo.review_crm_action(self._conn, action_id, status="approved" if approve else "rejected",
                                        by=reviewer, note=note)
            (done if ok else skipped).append(action_id)
        self._conn.commit()
        logger.info("crm actions %s by %s: %s (skipped, not pending: %s)",
                    "approved" if approve else "rejected", reviewer, done, skipped)
        return {"updated": done, "skipped_not_pending": skipped}

    # ---------- execute (HubSpot writes) ----------

    def execute(self, hubspot: HubSpotClient) -> ExecuteResult:
        if not hubspot.writes_enabled:
            raise HubSpotWritesDisabledError(
                "CRM writes are disabled (HUBSPOT_ALLOW_WRITES=false). Approved actions stay queued."
            )
        with tracked_run(self._conn, "crm_execute") as stats:
            succeeded, failed, waiting = [], [], []
            reconciled, unresolved = self._reconcile(hubspot)
            rows = [r for r in repo.list_crm_actions(self._conn)
                    if r["status"] == "approved"
                    or (r["status"] == "failed" and r["attempts"] < self._max_attempts)]
            for row in rows:
                company_id = row["hubspot_company_id"]
                if row["depends_on"]:
                    dep = repo.get_crm_action(self._conn, row["depends_on"])
                    if dep["status"] != "succeeded":
                        waiting.append(row["id"])
                        continue
                    company_id = dep["hubspot_object_id"]
                try:
                    object_id = self._run_action(hubspot, row, company_id)
                except HubSpotWritesDisabledError:
                    raise
                except HubSpotError as exc:
                    if exc.ambiguous:
                        # The write may have been applied. Never re-send blindly: reconcile next run.
                        repo.record_crm_attempt(self._conn, row["id"], status="needs_reconciliation",
                                                error=f"Outcome unknown: {exc.message}", company_id=company_id)
                        self._conn.commit()
                        unresolved.append({"id": row["id"], "action_type": row["action_type"], "error": exc.message})
                        continue
                    repo.record_crm_attempt(self._conn, row["id"], status="failed", error=exc.message)
                    self._conn.commit()
                    failed.append({"id": row["id"], "action_type": row["action_type"], "error": exc.message,
                                   "attempts": row["attempts"] + 1})
                    continue
                repo.record_crm_attempt(self._conn, row["id"], status="succeeded", object_id=object_id,
                                        company_id=company_id)
                self._conn.commit()
                succeeded.append({"id": row["id"], "action_type": row["action_type"], "hubspot_object_id": object_id})

            stats.update(succeeded=len(succeeded), failed=len(failed), waiting=len(waiting),
                         reconciled=len(reconciled), needs_reconciliation=len(unresolved))
            return ExecuteResult(run_id=stats["run_id"], succeeded=succeeded, failed=failed,
                                 waiting_on_dependency=waiting, reconciled=reconciled,
                                 needs_reconciliation=unresolved)

    def _reconcile(self, hubspot: HubSpotClient) -> tuple[list[dict], list[dict]]:
        """Resolve writes whose outcome was unknown by looking for them in HubSpot (reads only)."""
        reconciled, unresolved = [], []
        for row in repo.list_crm_actions(self._conn, "needs_reconciliation"):
            found = self._find_existing(hubspot, row)
            if found:
                self._conn.execute(
                    "UPDATE crm_actions SET status='succeeded', hubspot_object_id=?, last_error=? WHERE id=?",
                    (found, f"Reconciled: found in HubSpot after: {row['last_error']}", row["id"]))
                if row["action_type"] == "create_company":
                    repo.set_hubspot_match(self._conn, row["district_id"], found, "domain")
                reconciled.append({"id": row["id"], "action_type": row["action_type"], "hubspot_object_id": found})
            elif self._now() - datetime.fromisoformat(row["executed_at"]) >= RECONCILE_GRACE:
                # Not found well after the attempt: it did not happen, so it is safe to try again.
                self._conn.execute("UPDATE crm_actions SET status='failed', last_error=? WHERE id=?",
                                   (f"Not found in HubSpot after reconciliation; safe to retry. "
                                    f"({row['last_error']})", row["id"]))
            else:
                unresolved.append({"id": row["id"], "action_type": row["action_type"],
                                   "error": "Outcome unknown; waiting for HubSpot search to catch up."})
            self._conn.commit()
        return reconciled, unresolved

    @staticmethod
    def _find_existing(hubspot: HubSpotClient, row: sqlite3.Row) -> str | None:
        kind = row["action_type"]
        if kind == "create_company":
            domain = json.loads(row["payload"])["properties"].get("domain")
            matches = hubspot.find_companies_by_domain(domain) if domain else []
            return matches[0].id if matches else None
        if kind == "create_note":
            ids = hubspot.find_notes_with_token(ref_token(row["id"]))
            return ids[0] if ids else None
        if kind == "create_task":
            ids = hubspot.find_tasks_with_token(ref_token(row["id"]))
            return ids[0] if ids else None
        return None  # update_company is idempotent (PATCH) and is simply retried

    def _run_action(self, hubspot: HubSpotClient, row: sqlite3.Row, company_id: str | None) -> str:
        payload = json.loads(row["payload"])
        kind = row["action_type"]
        if kind == "create_company":
            props = {k: v for k, v in payload["properties"].items() if v}
            matches = hubspot.find_companies_by_domain(props["domain"]) if props.get("domain") else []
            if matches:
                object_id, method = matches[0].id, "domain"  # already exists: link, never duplicate
            else:
                object_id, method = hubspot.create_company(CompanyWrite(properties=props)).id, "created"
            repo.set_hubspot_match(self._conn, row["district_id"], object_id, method)
            return object_id
        if not company_id:
            raise HubSpotError(f"{kind} has no HubSpot company to attach to.")
        if kind == "update_company":
            return hubspot.update_company(company_id, CompanyWrite(properties=payload["properties"])).id
        token = ref_token(row["id"])
        if kind == "create_note":
            body = payload["body_html"] + f"<p>DistrictSignal ref: {token}</p>"
            return hubspot.create_note(company_id, body, datetime.now(UTC))
        if kind == "create_task":
            return hubspot.create_task(company_id, subject=payload["subject"],
                                       body=f"{payload['body']}\nDistrictSignal ref: {token}",
                                       due=datetime.fromisoformat(payload["due"]),
                                       priority=payload["priority"], owner_id=payload["owner_id"])
        raise HubSpotError(f"Unknown action type {kind}")
