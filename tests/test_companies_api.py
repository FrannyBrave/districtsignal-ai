"""End-to-end tests through FastAPI: route -> service -> client -> mocked HubSpot."""

import httpx

from tests.conftest import company_json


def test_list_companies_route(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"results": [company_json()], "paging": {"next": {"after": "next-1"}}}
        )

    response = api_with_handler(handler).get("/companies?limit=2")

    assert response.status_code == 200
    body = response.json()
    assert body["next_cursor"] == "next-1"
    assert body["companies"][0] == {
        "id": "101",
        "name": "Springfield Unified School District",
        "domain": "springfield.k12.example",
        "city": "Springfield",
        "state": "IL",
        "industry": "PRIMARY_SECONDARY_EDUCATION",
    }


def test_get_company_route(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=company_json("555"))

    response = api_with_handler(handler).get("/companies/555")

    assert response.status_code == 200
    assert response.json()["id"] == "555"


def test_invalid_limit_rejected_before_hubspot(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("HubSpot must not be called for an invalid request")

    assert api_with_handler(handler).get("/companies?limit=0").status_code == 422


def test_non_numeric_id_rejected(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("HubSpot must not be called for an invalid request")

    assert api_with_handler(handler).get("/companies/abc").status_code == 422


def test_hubspot_404_becomes_404(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Object not found", "correlationId": "c-9"})

    response = api_with_handler(handler).get("/companies/999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert response.json()["error"]["correlation_id"] == "c-9"


def test_hubspot_401_becomes_clear_502(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Authentication credentials not found."})

    response = api_with_handler(handler).get("/companies")

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "hubspot_auth_failed"
    assert error["hubspot_status"] == 401


def test_rate_limit_passes_retry_after(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "5"}, json={"message": "slow down"})

    response = api_with_handler(handler).get("/companies")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "5"


def test_write_routes_do_not_exist_in_stage_1(api_with_handler) -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no write must reach HubSpot")

    client = api_with_handler(handler)
    assert client.post("/companies", json={"name": "X"}).status_code == 405
    assert client.patch("/companies/1", json={"name": "X"}).status_code == 405
