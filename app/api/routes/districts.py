from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_district_service, get_hubspot_client, get_signal_service
from app.config import get_settings
from app.integrations.hubspot.client import HubSpotClient
from app.services.district_service import District, DistrictService, IngestResult, MatchResult
from app.services.signal_service import SignalService, SignalView

router = APIRouter(prefix="/districts", tags=["districts"])

DistrictDep = Annotated[DistrictService, Depends(get_district_service)]


@router.post("/ingest", response_model=IngestResult)
def ingest_districts(service: DistrictDep) -> IngestResult:
    """Load, normalize and de-duplicate the configured district dataset."""
    return service.ingest_file(get_settings().districts_dataset_path)


@router.post("/match-hubspot", response_model=MatchResult)
def match_hubspot(service: DistrictDep, hubspot: Annotated[HubSpotClient, Depends(get_hubspot_client)]) -> MatchResult:
    """Read-only HubSpot pass: link each district to a HubSpot company."""
    return service.match_hubspot(hubspot)


@router.get("", response_model=list[District])
def list_districts(service: DistrictDep) -> list[District]:
    return service.list()


@router.get("/{district_id}", response_model=District)
def get_district(service: DistrictDep, district_id: str) -> District:
    district = service.get(district_id)
    if district is None:
        raise HTTPException(status_code=404, detail=f"District {district_id} not found")
    return district


@router.get("/{district_id}/signals", response_model=list[SignalView])
def district_signals(
    district_id: str,
    districts: DistrictDep,
    signals: Annotated[SignalService, Depends(get_signal_service)],
) -> list[SignalView]:
    if districts.get(district_id) is None:
        raise HTTPException(status_code=404, detail=f"District {district_id} not found")
    return signals.list_signals(district_id=district_id)
