"""Read-only company routes. Write routes are intentionally absent in Stage 1."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import get_company_service
from app.services.company_service import Company, CompanyList, CompanyService

router = APIRouter(prefix="/companies", tags=["companies"])

ServiceDep = Annotated[CompanyService, Depends(get_company_service)]


@router.get("", response_model=CompanyList)
def list_companies(
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    after: Annotated[str | None, Query(description="Cursor from a previous next_cursor")] = None,
) -> CompanyList:
    return service.list_companies(limit=limit, after=after)


@router.get("/{company_id}", response_model=Company)
def get_company(
    service: ServiceDep,
    company_id: Annotated[str, Path(pattern=r"^\d+$", description="HubSpot record ID")],
) -> Company:
    return service.get_company(company_id)
