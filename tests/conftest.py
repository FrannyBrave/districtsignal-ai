"""Shared test fixtures. No test here ever touches the real HubSpot API.

`httpx.MockTransport` takes a function (request -> response). The HubSpot client
sends its request through it instead of the network, so we control exactly what
"HubSpot" answers and can inspect what our code sent.
"""

from collections.abc import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_company_service
from app.config import Settings
from app.integrations.hubspot.client import HubSpotClient
from app.main import create_app
from app.services.company_service import CompanyService

FAKE_TOKEN = "pat-na1-test-token-not-real"

Handler = Callable[[httpx.Request], httpx.Response]


def make_settings(**overrides) -> Settings:
    # _env_file=None: ignore any real .env on disk, so tests never pick up a real token.
    values = {"hubspot_access_token": FAKE_TOKEN, **overrides}
    return Settings(_env_file=None, **values)


def make_client(handler: Handler, sleeps: list[float] | None = None, **setting_overrides) -> HubSpotClient:
    """`sleeps` (optional) records each retry backoff instead of actually waiting."""
    record = sleeps.append if sleeps is not None else (lambda _: None)
    return HubSpotClient(make_settings(**setting_overrides), transport=httpx.MockTransport(handler), sleep=record)


@pytest.fixture
def api_with_handler() -> Iterator[Callable[[Handler], TestClient]]:
    """Build a FastAPI TestClient whose HubSpot calls go to the given mock handler."""
    clients: list[TestClient] = []

    def _build(handler: Handler) -> TestClient:
        app = create_app()
        hubspot = make_client(handler)
        app.dependency_overrides[get_company_service] = lambda: CompanyService(hubspot)
        test_client = TestClient(app)
        clients.append(test_client)
        return test_client

    yield _build
    for c in clients:
        c.close()


def company_json(company_id: str = "101", name: str = "Springfield Unified School District") -> dict:
    return {
        "id": company_id,
        "properties": {
            "name": name,
            "domain": "springfield.k12.example",
            "city": "Springfield",
            "state": "IL",
            "industry": "PRIMARY_SECONDARY_EDUCATION",
            "hs_object_id": company_id,
        },
        "createdAt": "2026-11-01T10:00:00Z",
        "updatedAt": "2026-11-20T12:30:00Z",
        "archived": False,
    }


# ---------- Stage 2 fixtures ----------

import json as _json
import sqlite3
from datetime import date

from app.config import get_settings
from app.integrations.claude.extractor import DocumentInput, ExtractionOutcome, ExtractionResult
from app.storage.db import connect, init_db

TODAY = date(2026, 12, 4)


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch) -> Iterator[None]:
    """Every test gets its own SQLite file. Environment variables override the developer's real .env,
    so no test can use real credentials, call paid APIs or write to HubSpot."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    for name, value in {
        "CLAUDE_EXTRACTION_ENABLED": "false", "ANTHROPIC_API_KEY": "", "HUBSPOT_ACCESS_TOKEN": "",
        "HUBSPOT_ALLOW_WRITES": "false", "WEBHOOK_SECRET": "", "ADMIN_API_KEY": "",
        "ROUTING_DEFAULT_OWNER_ID": "", "DEMO_MODE": "false",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def db(tmp_path) -> Iterator[sqlite3.Connection]:
    conn = connect(str(tmp_path / "test.db"))
    init_db(conn)
    yield conn
    conn.close()


def hubspot_companies_json() -> dict:
    """The three synthetic companies exactly as the live test account returned them (2026-12-04)."""
    def company(cid, name, domain, city, state):
        return {"id": cid, "properties": {"name": name, "domain": domain, "city": city, "state": state,
                                          "industry": "PRIMARY_SECONDARY_EDUCATION"}, "archived": False}
    return {"results": [
        company("376515002048", "Westbrook Unified School District", "westbrook.example", "Phoenix", "Arizona"),
        company("376884264677", "Summit Valley Public Schools", "summitvalley.example", "Denver", "Colorado"),
        company("376917182140", "Oakridge Independent School District", "oakbridge.example", "Dallas", "Texas"),
    ]}


# Realistic structured outputs, one per synthetic document, as Claude would return them.
CANNED_EXTRACTIONS: dict[str, dict] = {
    "SYN-DOC-001": {"signals": [{
        "signal_type": "rfp", "district_name": "Westbrook Unified School District", "district_state": "Arizona",
        "summary": "K-5 literacy curriculum with integrated formative assessment platform and PD.",
        "reference_id": "RFP 2027-014",
        "product_categories": ["literacy_curriculum", "assessment", "professional_development"],
        "estimated_value_usd": 1200000, "deadline": "2027-01-15", "funding_source": None,
        "evidence": "The estimated contract value is $1,200,000 over three years."}]},
    "SYN-DOC-002": {"signals": [{
        "signal_type": "grant_award", "district_name": "Summit Valley Public Schools", "district_state": "Colorado",
        "summary": "State grant funds adaptive math intervention software, tutoring and coaching.",
        "reference_id": None, "product_categories": ["math_curriculum", "intervention", "professional_development"],
        "estimated_value_usd": 850000, "deadline": "2027-06-30",
        "funding_source": "Colorado Department of Education Math Acceleration Grant",
        "evidence": "Funds must be obligated by June 30, 2027"}]},
    "SYN-DOC-003": {"signals": [{
        "signal_type": "rfp", "district_name": "Oakridge Independent School District", "district_state": "Texas",
        "summary": "Supply and delivery of frozen and dry goods for student nutrition.",
        "reference_id": "RFP 27-031", "product_categories": ["food_services"],
        "estimated_value_usd": 4500000, "deadline": "2026-12-30", "funding_source": None,
        "evidence": "The estimated annual value is $4,500,000."}]},
    "SYN-DOC-004": {"signals": [{
        "signal_type": "rfp", "district_name": "Westbrook Unified School District", "district_state": "AZ",
        "summary": "Reposted K-5 literacy curriculum and formative assessment platform RFP.",
        "reference_id": "2027-014", "product_categories": ["literacy_curriculum", "assessment"],
        "estimated_value_usd": 1200000, "deadline": "2027-01-15", "funding_source": None,
        "evidence": "Proposals due January 15, 2027."}]},
    "SYN-DOC-005": {"signals": [{
        "signal_type": "budget_allocation", "district_name": "Lakeshore County Schools", "district_state": "Georgia",
        "summary": "Board approved $2.3M for reading assessment, devices and instructional tech coaching.",
        "reference_id": None, "product_categories": ["assessment", "devices_hardware", "professional_development"],
        "estimated_value_usd": 2300000, "deadline": None, "funding_source": "FY2027 district budget",
        "evidence": "approved $2.3 million from its FY2027 budget for digital learning"}]},
}


class FakeExtractor:
    """Stands in for ClaudeSignalExtractor: no network, no cost, records every call."""

    def __init__(self, results: dict[str, dict] | None = None, fail_on: set[str] | None = None,
                 cost_per_call: float = 0.01, max_cost: float = 0.05) -> None:
        self.results = results if results is not None else CANNED_EXTRACTIONS
        self.fail_on = fail_on or set()
        self.cost_per_call = cost_per_call
        self.max_cost = max_cost
        self.calls: list[str] = []

    def max_cost_usd(self, doc: DocumentInput) -> float:
        return self.max_cost

    def extract(self, doc: DocumentInput) -> ExtractionOutcome:
        from app.integrations.claude.extractor import ExtractionUnavailableError

        self.calls.append(doc.doc_id)
        if doc.doc_id in self.fail_on:
            raise ExtractionUnavailableError("simulated outage")
        result = ExtractionResult.model_validate(self.results.get(doc.doc_id, {"signals": []}))
        return ExtractionOutcome(result=result, model="claude-sonnet-5-5", input_tokens=1000,
                                 output_tokens=500, cost_usd=self.cost_per_call, latency_ms=1200)


def load_synthetic(name: str) -> dict:
    with open(f"data/synthetic/{name}.json") as f:
        return _json.load(f)
