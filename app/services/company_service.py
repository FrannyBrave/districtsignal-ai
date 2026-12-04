"""Business logic for companies.

The service sits between the routes and the HubSpot client. It turns HubSpot's
record shape into DistrictSignal's own `Company` model, so a later change of CRM
(or of HubSpot's payload) touches this file and not the API contract.
"""

from pydantic import BaseModel

from app.integrations.hubspot.client import HubSpotClient
from app.integrations.hubspot.models import CompanyWrite, HubSpotCompany


class Company(BaseModel):
    id: str
    name: str | None = None
    domain: str | None = None
    city: str | None = None
    state: str | None = None
    industry: str | None = None


class CompanyList(BaseModel):
    companies: list[Company]
    next_cursor: str | None = None  # pass back as ?after= to get the next page


def _to_company(record: HubSpotCompany) -> Company:
    p = record.properties
    return Company(
        id=record.id,
        name=p.get("name"),
        domain=p.get("domain"),
        city=p.get("city"),
        state=p.get("state"),
        industry=p.get("industry"),
    )


class CompanyService:
    def __init__(self, hubspot: HubSpotClient) -> None:
        self._hubspot = hubspot

    def list_companies(self, *, limit: int = 10, after: str | None = None) -> CompanyList:
        page = self._hubspot.list_companies(limit=limit, after=after)
        next_cursor = page.paging.next.after if page.paging and page.paging.next else None
        return CompanyList(companies=[_to_company(r) for r in page.results], next_cursor=next_cursor)

    def get_company(self, company_id: str) -> Company:
        return _to_company(self._hubspot.get_company(company_id))

    # Prepared for later use. Not exposed as API routes in Stage 1, and the client
    # refuses them unless HUBSPOT_ALLOW_WRITES=true.
    def create_company(self, properties: dict[str, str]) -> Company:
        return _to_company(self._hubspot.create_company(CompanyWrite(properties=properties)))

    def update_company(self, company_id: str, properties: dict[str, str]) -> Company:
        return _to_company(
            self._hubspot.update_company(company_id, CompanyWrite(properties=properties))
        )
