"""Pydantic models for the HubSpot company payloads we send and receive."""

from datetime import datetime

from pydantic import BaseModel, Field


class HubSpotCompany(BaseModel):
    """One company record as HubSpot returns it."""

    id: str
    properties: dict[str, str | None] = Field(default_factory=dict)
    createdAt: datetime | None = None
    updatedAt: datetime | None = None
    archived: bool = False


class PagingNext(BaseModel):
    after: str
    link: str | None = None


class Paging(BaseModel):
    next: PagingNext | None = None


class HubSpotCompanyPage(BaseModel):
    """GET /companies list response. `paging` is absent on the last page."""

    results: list[HubSpotCompany]
    paging: Paging | None = None


class CompanyWrite(BaseModel):
    """Properties to set on create/update. HubSpot expects all values as strings."""

    properties: dict[str, str]
