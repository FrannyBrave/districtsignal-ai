from fastapi import APIRouter
from pydantic import BaseModel

from app.config import get_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    service: str
    hubspot_configured: bool
    demo_mode: bool = False
    writes_enabled: bool = False


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness check. Deliberately does NOT call HubSpot, so it is fast and free."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        hubspot_configured=settings.hubspot_access_token is not None,
        demo_mode=settings.demo_mode,
        writes_enabled=settings.hubspot_allow_writes,
    )
