"""Integration monitoring: workflow history, HubSpot API performance, failures, AI cost, webhook activity."""

from fastapi import APIRouter

from app.api.deps import DbDep
from app.services import monitoring

router = APIRouter(tags=["monitoring"])


@router.get("/monitoring/summary")
def monitoring_summary(conn: DbDep) -> dict:
    return monitoring.summary(conn)
