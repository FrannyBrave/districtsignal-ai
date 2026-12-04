"""Unit tests for HubSpotClient against a mocked HubSpot."""

import logging

import httpx
import pytest

from app.integrations.hubspot.errors import (
    HubSpotAuthError,
    HubSpotConfigError,
    HubSpotNotFoundError,
    HubSpotPermissionError,
    HubSpotRateLimitError,
    HubSpotTimeoutError,
    HubSpotUnavailableError,
    HubSpotWritesDisabledError,
)
from app.integrations.hubspot.models import CompanyWrite
from tests.conftest import FAKE_TOKEN, company_json, make_client


def test_list_companies_sends_auth_and_parses_page() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"results": [company_json()], "paging": {"next": {"after": "abc123"}}},
        )

    page = make_client(handler).list_companies(limit=5)

    req = seen[0]
    assert req.method == "GET"
    assert req.url.path == "/crm/objects/2026-09/companies"
    assert req.url.params["limit"] == "5"
    assert "name" in req.url.params["properties"]
    assert req.headers["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert page.results[0].properties["name"] == "Springfield Unified School District"
    assert page.paging.next.after == "abc123"


def test_list_companies_clamps_limit_and_passes_cursor() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": []})  # last page: no `paging`

    page = make_client(handler).list_companies(limit=500, after="cursor-1")

    assert seen[0].url.params["limit"] == "100"
    assert seen[0].url.params["after"] == "cursor-1"
    assert page.paging is None


def test_get_company_uses_id_in_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/crm/objects/2026-09/companies/101"
        return httpx.Response(200, json=company_json("101"))

    assert make_client(handler).get_company("101").id == "101"


def test_api_version_is_configurable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/crm/objects/2026-03/companies"
        return httpx.Response(200, json={"results": []})

    make_client(handler, hubspot_api_version="2026-03").list_companies()


def test_missing_token_fails_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request should be sent without a token")

    with pytest.raises(HubSpotConfigError):
        make_client(handler, hubspot_access_token=None).list_companies()


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (401, HubSpotAuthError),
        (403, HubSpotPermissionError),
        (404, HubSpotNotFoundError),
        (500, HubSpotUnavailableError),
        (503, HubSpotUnavailableError),
    ],
)
def test_http_errors_map_to_typed_exceptions(status: int, error_type: type) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={"status": "error", "message": "boom", "correlationId": "corr-1", "category": "X"},
        )

    with pytest.raises(error_type) as exc_info:
        make_client(handler).get_company("1")
    assert exc_info.value.status_code == status
    assert exc_info.value.correlation_id == "corr-1"


def test_rate_limit_keeps_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "10"},
            json={"status": "error", "message": "limit", "errorType": "RATE_LIMIT"},
        )

    with pytest.raises(HubSpotRateLimitError) as exc_info:
        make_client(handler).list_companies()
    assert exc_info.value.retry_after == "10"


def test_non_json_error_body_is_handled() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>Bad Gateway</html>")

    with pytest.raises(HubSpotUnavailableError):
        make_client(handler).list_companies()


def test_404_with_empty_body_is_handled() -> None:
    # Observed live (Dec 2026): GET .../companies/{missing id} returns 404 with no body.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with pytest.raises(HubSpotNotFoundError) as exc_info:
        make_client(handler).get_company("1")
    assert exc_info.value.message == "Not Found"
    assert exc_info.value.correlation_id is None


def test_timeout_becomes_typed_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(HubSpotTimeoutError):
        make_client(handler).list_companies()


def test_network_failure_becomes_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failed", request=request)

    with pytest.raises(HubSpotUnavailableError):
        make_client(handler).list_companies()


def test_token_never_appears_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Authentication credentials not found."})

    caplog.set_level(logging.DEBUG)
    with pytest.raises(HubSpotAuthError):
        make_client(handler).list_companies()
    assert caplog.records, "expected the client to log the call"
    assert FAKE_TOKEN not in caplog.text


# ---------- write safety ----------


def test_writes_are_refused_by_default() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no write request may be sent while writes are disabled")

    client = make_client(handler)
    with pytest.raises(HubSpotWritesDisabledError):
        client.create_company(CompanyWrite(properties={"name": "X"}))
    with pytest.raises(HubSpotWritesDisabledError):
        client.update_company("1", CompanyWrite(properties={"name": "X"}))


def test_create_company_when_enabled_sends_expected_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=company_json("202", "New District"))

    created = make_client(handler, hubspot_allow_writes=True).create_company(
        CompanyWrite(properties={"name": "New District", "domain": "new.k12.example"})
    )

    assert seen[0].method == "POST"
    assert seen[0].url.path == "/crm/objects/2026-09/companies"
    assert seen[0].read() == (
        b'{"properties":{"name":"New District","domain":"new.k12.example"},"associations":[]}'
    )
    assert created.id == "202"


def test_update_company_when_enabled_uses_patch() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=company_json("101"))

    make_client(handler, hubspot_allow_writes=True).update_company(
        "101", CompanyWrite(properties={"city": "Shelbyville"})
    )

    assert seen[0].method == "PATCH"
    assert seen[0].url.path == "/crm/objects/2026-09/companies/101"
    assert seen[0].read() == b'{"properties":{"city":"Shelbyville"}}'
