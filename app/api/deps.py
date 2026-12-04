"""FastAPI dependencies: how a route gets the objects it needs.

Long-lived clients (HubSpot, Claude extractor) are created once at startup (see
main.lifespan) and stored on app.state. A SQLite connection is opened per request.
Tests override these functions to inject mocks and an isolated database.
"""

import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request

from app.config import get_settings
from app.integrations.hubspot.client import HubSpotClient
from app.services.company_service import CompanyService
from app.services.district_service import DistrictService
from app.services.signal_service import SignalService
from app.storage.db import connect


def get_hubspot_client(request: Request) -> HubSpotClient:
    return request.app.state.hubspot_client


def get_company_service(request: Request) -> CompanyService:
    return CompanyService(get_hubspot_client(request))


def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect(get_settings().database_path)
    try:
        yield conn
    finally:
        conn.close()


DbDep = Annotated[sqlite3.Connection, Depends(get_db)]


def get_district_service(conn: DbDep) -> DistrictService:
    return DistrictService(conn)


def get_signal_service(request: Request, conn: DbDep) -> SignalService:
    return SignalService(conn, request.app.state.signal_extractor,
                         budget_usd=get_settings().claude_run_budget_usd)
