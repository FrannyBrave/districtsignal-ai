"""CRM sync routes. All require X-API-Key. Execution additionally requires HUBSPOT_ALLOW_WRITES=true."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import DbDep, get_hubspot_client
from app.api.security import require_admin_key
from app.config import get_settings
from app.integrations.hubspot.client import HubSpotClient
from app.services.crm_sync_service import CrmAction, CrmSyncService, ExecuteResult, PlanResult

router = APIRouter(prefix="/crm", tags=["crm"], dependencies=[Depends(require_admin_key)])

HubSpotDep = Annotated[HubSpotClient, Depends(get_hubspot_client)]
Status = Literal["pending_approval", "approved", "rejected", "succeeded", "failed", "needs_reconciliation"]


def get_crm_service(conn: DbDep) -> CrmSyncService:
    s = get_settings()
    return CrmSyncService(conn, default_owner_id=s.routing_default_owner_id, max_attempts=s.crm_action_max_attempts)


CrmDep = Annotated[CrmSyncService, Depends(get_crm_service)]


class ReviewRequest(BaseModel):
    action_ids: list[int] = Field(min_length=1, max_length=200)
    reviewer: str = Field(min_length=2, max_length=100, description="Who is approving (recorded on each action)")
    note: str | None = Field(default=None, max_length=500)


@router.post("/plan", response_model=PlanResult)
def plan(service: CrmDep, hubspot: HubSpotDep) -> PlanResult:
    """Route scored signals into proposed CRM actions (reads HubSpot, writes nothing)."""
    return service.plan(hubspot)


@router.get("/actions", response_model=list[CrmAction])
def list_actions(service: CrmDep, status: Status | None = None) -> list[CrmAction]:
    return service.list_actions(status)


@router.post("/actions/approve")
def approve(service: CrmDep, body: ReviewRequest) -> dict:
    return service.review(body.action_ids, approve=True, reviewer=body.reviewer, note=body.note)


@router.post("/actions/reject")
def reject(service: CrmDep, body: ReviewRequest) -> dict:
    if not body.note:
        raise HTTPException(status_code=422, detail="A note explaining the rejection is required.")
    return service.review(body.action_ids, approve=False, reviewer=body.reviewer, note=body.note)


@router.post("/execute", response_model=ExecuteResult)
def execute(service: CrmDep, hubspot: HubSpotDep) -> ExecuteResult:
    """Send approved actions to HubSpot. Refused (403) while HUBSPOT_ALLOW_WRITES=false."""
    return service.execute(hubspot)
