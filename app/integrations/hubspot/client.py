"""Reusable HubSpot CRM client (companies only, for Stage 1).

Responsibilities:
  * build authenticated requests (Bearer token, never logged)
  * enforce a request timeout
  * translate HubSpot/HTTP failures into typed HubSpotError subclasses
  * parse JSON into Pydantic models

Endpoints (HubSpot docs, CRM API version 2026-09):
  GET   /crm/objects/2026-09/companies               list (cursor paging via `after`)
  GET   /crm/objects/2026-09/companies/{companyId}   read one
  POST  /crm/objects/2026-09/companies               create   (write — gated)
  PATCH /crm/objects/2026-09/companies/{companyId}   update   (write — gated)
"""

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx

from app.config import Settings
from app.integrations.hubspot.errors import (
    HubSpotAuthError,
    HubSpotConfigError,
    HubSpotError,
    HubSpotNotFoundError,
    HubSpotPermissionError,
    HubSpotRateLimitError,
    HubSpotTimeoutError,
    HubSpotUnavailableError,
    HubSpotValidationError,
    HubSpotWritesDisabledError,
)
from app.integrations.hubspot.models import CompanyWrite, HubSpotCompany, HubSpotCompanyPage

logger = logging.getLogger(__name__)

DEFAULT_COMPANY_PROPERTIES = ["name", "domain", "city", "state", "industry"]
# HubSpot's 2026-09 spec states no maximum for `limit`; 100 is the long-standing v3
# maximum, so we cap there to stay safe.
MAX_PAGE_SIZE = 100

# Association type IDs (HubSpot-defined), verified in the associations docs, Dec 2026.
NOTE_TO_COMPANY = 190
TASK_TO_COMPANY = 192

# Retry policy. A request is retried only when repeating it cannot create a duplicate:
#  * 429 (rejected before processing) and connection failures (request never sent): any method
#  * read timeouts and 500/502/503/504: idempotent methods only (GET, PATCH). A POST that may have been
#    processed is never repeated blindly; the caller sees the error and HubSpot is checked first next time.
IDEMPOTENT_METHODS = {"GET", "PATCH"}
RETRYABLE_FOR_IDEMPOTENT = {500, 502, 503, 504}
MAX_BACKOFF_SECONDS = 10.0


_ID_SEGMENT = re.compile(r"/\d+(?=/|$)")


class HubSpotClient:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        on_call: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        """`transport` and `sleep` let tests run without network or real waiting.
        `on_call` receives the shape of every HTTP attempt (for monitoring); it never sees headers or bodies."""
        self._on_call = on_call
        self._allow_writes = settings.hubspot_allow_writes
        self._token = settings.hubspot_access_token
        self._max_attempts = settings.hubspot_max_attempts
        self._sleep = sleep
        version = settings.hubspot_api_version
        self._companies_path = f"/crm/objects/{version}/companies"
        self._notes_path = f"/crm/objects/{version}/notes"
        self._tasks_path = f"/crm/objects/{version}/tasks"
        self._http = httpx.Client(
            base_url=settings.hubspot_base_url,
            timeout=httpx.Timeout(settings.hubspot_timeout_seconds),
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._http.close()

    @property
    def writes_enabled(self) -> bool:
        return self._allow_writes

    # ---------- read operations ----------

    def list_companies(
        self,
        *,
        limit: int = 10,
        after: str | None = None,
        properties: list[str] | None = None,
    ) -> HubSpotCompanyPage:
        params: dict[str, Any] = {
            "limit": max(1, min(limit, MAX_PAGE_SIZE)),
            "properties": ",".join(properties or DEFAULT_COMPANY_PROPERTIES),
        }
        if after:
            params["after"] = after
        data = self._request("GET", self._companies_path, params=params)
        return HubSpotCompanyPage.model_validate(data)

    def get_company(self, company_id: str, *, properties: list[str] | None = None) -> HubSpotCompany:
        params = {"properties": ",".join(properties or DEFAULT_COMPANY_PROPERTIES)}
        data = self._request("GET", f"{self._companies_path}/{company_id}", params=params)
        return HubSpotCompany.model_validate(data)

    def find_companies_by_domain(self, domain: str) -> list[HubSpotCompany]:
        """Read-only search, used before creating a company so we never create a duplicate."""
        body = {
            "filterGroups": [{"filters": [{"propertyName": "domain", "operator": "EQ", "value": domain}]}],
            "properties": DEFAULT_COMPANY_PROPERTIES,
            "limit": 10,
        }
        # Search is a POST but read-only, so it is safe to retry like a GET.
        data = self._request("POST", f"{self._companies_path}/search", json=body, idempotent=True)
        return HubSpotCompanyPage.model_validate(data).results

    def find_notes_with_token(self, token: str) -> list[str]:
        return self._search_ids(self._notes_path, "hs_note_body", token)

    def find_tasks_with_token(self, token: str) -> list[str]:
        return self._search_ids(self._tasks_path, "hs_task_body", token)

    def _search_ids(self, path: str, prop: str, token: str) -> list[str]:
        """Read-only lookup used to reconcile a write whose outcome is unknown."""
        body = {"filterGroups": [{"filters": [{"propertyName": prop, "operator": "CONTAINS_TOKEN", "value": token}]}],
                "properties": [prop], "limit": 10}
        data = self._request("POST", f"{path}/search", json=body, idempotent=True)
        return [str(r["id"]) for r in data.get("results", []) if token in (r.get("properties", {}).get(prop) or "")]

    # ---------- write operations (gated by HUBSPOT_ALLOW_WRITES) ----------

    def create_company(self, payload: CompanyWrite) -> HubSpotCompany:
        self._ensure_writes_allowed("create_company")
        # The 2026-09 schema marks `associations` as required, so send an empty list.
        body = {"properties": payload.properties, "associations": []}
        data = self._request("POST", self._companies_path, json=body)
        return HubSpotCompany.model_validate(data)

    def update_company(self, company_id: str, payload: CompanyWrite) -> HubSpotCompany:
        self._ensure_writes_allowed("update_company")
        body = {"properties": payload.properties}
        data = self._request("PATCH", f"{self._companies_path}/{company_id}", json=body)
        return HubSpotCompany.model_validate(data)

    def create_note(self, company_id: str, body_html: str, timestamp: datetime) -> str:
        self._ensure_writes_allowed("create_note")
        payload = {
            "properties": {"hs_note_body": body_html, "hs_timestamp": timestamp.isoformat()},
            "associations": [_association(company_id, NOTE_TO_COMPANY)],
        }
        return str(self._request("POST", self._notes_path, json=payload)["id"])

    def create_task(
        self,
        company_id: str,
        *,
        subject: str,
        body: str,
        due: datetime,
        priority: str,
        owner_id: str | None,
    ) -> str:
        self._ensure_writes_allowed("create_task")
        properties = {
            "hs_task_subject": subject,
            "hs_task_body": body,
            "hs_timestamp": due.isoformat(),  # for tasks, hs_timestamp is the due date
            "hs_task_status": "NOT_STARTED",
            "hs_task_priority": priority,  # LOW | MEDIUM | HIGH
            "hs_task_type": "TODO",
        }
        if owner_id:
            properties["hubspot_owner_id"] = owner_id
        payload = {"properties": properties, "associations": [_association(company_id, TASK_TO_COMPANY)]}
        return str(self._request("POST", self._tasks_path, json=payload)["id"])

    # ---------- internals ----------

    def _ensure_writes_allowed(self, operation: str) -> None:
        if not self._allow_writes:
            raise HubSpotWritesDisabledError(
                f"{operation} refused: CRM writes are disabled (set HUBSPOT_ALLOW_WRITES=true to enable)."
            )

    def _auth_headers(self) -> dict[str, str]:
        if self._token is None or not self._token.get_secret_value().strip():
            raise HubSpotConfigError("HUBSPOT_ACCESS_TOKEN is not set. Add it to your .env file.")
        return {"Authorization": f"Bearer {self._token.get_secret_value().strip()}"}

    def _request(self, method: str, path: str, *, idempotent: bool | None = None, **kwargs: Any) -> dict[str, Any]:
        headers = self._auth_headers()
        safe_to_repeat = method in IDEMPOTENT_METHODS if idempotent is None else idempotent

        for attempt in range(1, self._max_attempts + 1):
            last = attempt == self._max_attempts
            started = time.perf_counter()
            try:
                response = self._http.request(method, path, headers=headers, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                self._emit(method, path, None, started, attempt, type(exc).__name__)
                # The request never reached HubSpot, so repeating it cannot duplicate anything.
                logger.warning("hubspot %s %s attempt %s: %s", method, path, attempt, type(exc).__name__)
                if last:
                    raise HubSpotUnavailableError(f"Could not reach HubSpot ({type(exc).__name__}).") from exc
                self._backoff(attempt, None)
                continue
            except httpx.TimeoutException as exc:
                self._emit(method, path, None, started, attempt, type(exc).__name__)
                logger.warning("hubspot %s %s attempt %s timed out", method, path, attempt)
                if last or not safe_to_repeat:
                    raise HubSpotTimeoutError("HubSpot did not respond before the timeout.",
                                              ambiguous=not safe_to_repeat) from exc
                self._backoff(attempt, None)
                continue
            except httpx.RequestError as exc:
                self._emit(method, path, None, started, attempt, type(exc).__name__)
                logger.warning("hubspot %s %s network error: %s", method, path, type(exc).__name__)
                raise HubSpotUnavailableError(f"Network error talking to HubSpot ({type(exc).__name__}).",
                                              ambiguous=not safe_to_repeat) from exc

            elapsed_ms = self._emit(method, path, response.status_code, started, attempt, None)
            # Log the shape of the call, never headers or bodies (they can hold tokens or PII).
            logger.info("hubspot %s %s -> %s (%.0f ms, attempt %s)", method, path, response.status_code,
                        elapsed_ms, attempt)
            if response.is_success:
                return response.json()

            retryable = response.status_code == 429 or (
                safe_to_repeat and response.status_code in RETRYABLE_FOR_IDEMPOTENT
            )
            if retryable and not last:
                self._backoff(attempt, response.headers.get("Retry-After"))
                continue
            error = self._error_from_response(response)
            error.ambiguous = not safe_to_repeat and response.status_code >= 500
            raise error
        raise AssertionError("unreachable")  # pragma: no cover

    def _emit(self, method: str, path: str, status: int | None, started: float, attempt: int,
              error: str | None) -> float:
        elapsed_ms = (time.perf_counter() - started) * 1000
        if self._on_call is not None:
            try:
                self._on_call({"service": "hubspot", "method": method, "path": _ID_SEGMENT.sub("/{id}", path),
                               "status_code": status, "latency_ms": round(elapsed_ms), "attempt": attempt,
                               "error": error})
            except Exception:  # monitoring must never break a CRM call
                logger.exception("api call recorder failed")
        return elapsed_ms

    def _backoff(self, attempt: int, retry_after: str | None) -> None:
        delay = 0.5 * 2 ** (attempt - 1)
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                pass
        self._sleep(min(delay, MAX_BACKOFF_SECONDS))

    @staticmethod
    def _error_from_response(response: httpx.Response) -> HubSpotError:
        try:
            body = response.json()
        except ValueError:
            body = {}
        message = body.get("message") or response.reason_phrase or "Unknown HubSpot error"
        common = {"status_code": response.status_code, "correlation_id": body.get("correlationId")}
        status = response.status_code

        logger.warning(
            "hubspot error status=%s category=%s correlationId=%s",
            status,
            body.get("category") or body.get("errorType"),
            body.get("correlationId"),
        )

        if status == 401:
            return HubSpotAuthError(f"HubSpot rejected the access token: {message}", **common)
        if status == 403:
            return HubSpotPermissionError(f"Token lacks permission (check scopes): {message}", **common)
        if status == 404:
            return HubSpotNotFoundError(message, **common)
        if status == 429:
            return HubSpotRateLimitError(
                message, retry_after=response.headers.get("Retry-After"), **common
            )
        if status in (400, 409, 422):
            return HubSpotValidationError(message, **common)
        if status >= 500:
            return HubSpotUnavailableError(f"HubSpot server error: {message}", **common)
        return HubSpotError(message, **common)


def _association(company_id: str, type_id: int) -> dict[str, Any]:
    return {
        "to": {"id": company_id},
        "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}],
    }
