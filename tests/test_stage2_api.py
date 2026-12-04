"""Stage 2 endpoints through FastAPI, with mocked HubSpot and a fake extractor."""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.deps import DbDep, get_hubspot_client, get_signal_service
from app.main import create_app
from app.services.signal_service import SignalService
from tests.conftest import TODAY, FakeExtractor, hubspot_companies_json, make_client


@pytest.fixture
def client():
    extractor = FakeExtractor()
    hubspot = make_client(lambda r: httpx.Response(200, json=hubspot_companies_json()))

    def signal_service(conn: DbDep) -> SignalService:
        return SignalService(conn, extractor, today=TODAY)

    app = create_app()
    app.dependency_overrides[get_hubspot_client] = lambda: hubspot
    app.dependency_overrides[get_signal_service] = signal_service
    with TestClient(app) as c:  # runs lifespan: creates the isolated test DB
        yield c


def test_end_to_end_flow(client) -> None:
    ingest = client.post("/districts/ingest")
    assert ingest.status_code == 200 and ingest.json()["stored"] == 5

    match = client.post("/districts/match-hubspot")
    assert match.status_code == 200 and len(match.json()["matched"]) == 3

    processed = client.post("/signals/process")
    assert processed.status_code == 200
    assert processed.json()["signals_created"] == 4 and processed.json()["signals_duplicate"] == 1

    signals = client.get("/signals", params={"min_score": 70}).json()
    assert [s["district_id"] for s in signals] == ["SYN-AZ-0001", "SYN-GA-0005", "SYN-CO-0002"]
    assert signals[0]["score"]["explanation"]

    one = client.get(f"/signals/{signals[0]['id']}")
    assert one.status_code == 200 and one.json()["data_provenance"] == "synthetic"

    scores = client.get("/accounts/scores").json()
    assert scores[0]["district_id"] == "SYN-AZ-0001" and scores[0]["tier"] == "hot"

    assert client.get("/districts/SYN-TX-0003").json()["hubspot_match_method"] == "name_state"
    assert len(client.get("/districts/SYN-AZ-0001/signals").json()) == 1

    runs = client.get("/runs").json()
    assert [r["run_type"] for r in runs] == ["process_signals", "match_hubspot", "ingest_districts"]


def test_not_found_and_validation(client) -> None:
    assert client.get("/districts/NOPE").status_code == 404
    assert client.get("/districts/NOPE/signals").status_code == 404
    assert client.get("/signals/999").status_code == 404
    assert client.get("/signals", params={"min_score": 101}).status_code == 422


def test_process_without_claude_returns_503() -> None:
    with TestClient(create_app()) as c:  # real wiring: extraction disabled by test settings
        response = c.post("/signals/process")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "claude_not_configured"


def test_missing_dataset_returns_clear_error(monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("DISTRICTS_DATASET_PATH", "data/does-not-exist.json")
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        response = c.post("/districts/ingest")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "dataset_error"
