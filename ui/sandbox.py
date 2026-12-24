"""In-session interactive sandbox for the public Streamlit demo.

The FastAPI backend stays strictly read-only when DEMO_MODE=true (all non-GET requests return 403).
This module clones the recorded snapshot's CRM action queue into the visitor's browser session so
reviewers can safely test planning, approving, rejecting, and executing simulated HubSpot writes
without touching any external API or shared state.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from typing import Any


class DemoCrmSandbox:
    """Per-session simulated CRM approval and execution queue."""

    def __init__(self, initial_actions: list[dict[str, Any]]) -> None:
        self._initial = deepcopy(initial_actions)
        self.actions: list[dict[str, Any]] = deepcopy(initial_actions)
        self._next_sim_id = 900100

    def reset(self) -> None:
        self.actions = deepcopy(self._initial)
        self._next_sim_id = 900100

    def list_actions(self, status: str | None = None) -> list[dict[str, Any]]:
        if not status:
            return deepcopy(self.actions)
        return [deepcopy(a) for a in self.actions if a["status"] == status]

    def counts_by_status(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for a in self.actions:
            st = a["status"]
            counts[st] = counts.get(st, 0) + 1
        return counts

    def plan(self) -> dict[str, Any]:
        """Re-planning over already-planned signals is idempotent and creates zero duplicates."""
        return {
            "mode": "demo_sandbox",
            "actions_created": 0,
            "actions_already_planned": len(self.actions),
            "message": "All scored signals are already planned. Re-planning never creates duplicate proposals.",
        }

    def review(
        self,
        action_ids: list[int],
        *,
        approve: bool,
        reviewer: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        reviewer_clean = (reviewer or "").strip()
        if not reviewer_clean:
            raise ValueError("Please enter a reviewer name before approving or rejecting.")
        note_clean = (note or "").strip() or None
        if not approve and not note_clean:
            raise ValueError("A rejection note is required so the audit log explains why an action was blocked.")

        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        updated: list[int] = []
        skipped: list[int] = []
        target = "approved" if approve else "rejected"
        by_id = {a["id"]: a for a in self.actions}

        for aid in action_ids:
            row = by_id.get(aid)
            if not row or row["status"] != "pending_approval":
                skipped.append(aid)
                continue
            row["status"] = target
            row["reviewed_by"] = reviewer_clean
            row["reviewed_at"] = now
            row["review_note"] = note_clean
            updated.append(aid)

        return {"mode": "demo_sandbox", "updated": updated, "skipped_not_pending": skipped}

    def execute(self) -> dict[str, Any]:
        """Simulate executing approved actions in dependency order against a fake HubSpot sandbox."""
        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        by_id = {a["id"]: a for a in self.actions}
        succeeded: list[dict[str, Any]] = []
        waiting: list[int] = []

        for row in self.actions:
            if row["status"] != "approved":
                continue
            dep_id = row.get("depends_on")
            if dep_id:
                dep = by_id.get(dep_id)
                if not dep or dep["status"] != "succeeded":
                    waiting.append(row["id"])
                    continue
                if dep.get("hubspot_object_id"):
                    row["hubspot_company_id"] = dep["hubspot_object_id"]

            prefix = {
                "create_company": "sim-hs-co",
                "update_company": "sim-hs-co",
                "create_note": "sim-hs-note",
                "create_task": "sim-hs-task",
            }.get(row["action_type"], "sim-hs-obj")

            if row["action_type"] == "update_company" and row.get("hubspot_company_id"):
                obj_id = row["hubspot_company_id"]
            else:
                self._next_sim_id += 1
                obj_id = f"{prefix}-{self._next_sim_id}"

            row["status"] = "succeeded"
            row["attempts"] = int(row.get("attempts") or 0) + 1
            row["hubspot_object_id"] = obj_id
            row["executed_at"] = now
            row["last_error"] = None
            if row["action_type"] == "create_company":
                row["hubspot_company_id"] = obj_id
            succeeded.append(
                {
                    "id": row["id"],
                    "action_type": row["action_type"],
                    "simulated_hubspot_id": obj_id,
                }
            )

        return {
            "mode": "demo_sandbox",
            "succeeded": succeeded,
            "waiting_on_dependency": waiting,
            "note": "Simulated in-session execution only. No live HubSpot API calls were made.",
        }
