"""Typed errors for the HubSpot integration.

Routes never see raw httpx exceptions or HTTP status codes from HubSpot. They see
one of these, each of which says clearly what went wrong.
"""


class HubSpotError(Exception):
    """Base class for all HubSpot integration failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        correlation_id: str | None = None,
        ambiguous: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.correlation_id = correlation_id  # HubSpot's ID, useful when contacting their support
        # True when a non-idempotent write may have been applied even though we saw an error
        # (timeout after sending, 5xx). Such writes must be reconciled, never blindly retried.
        self.ambiguous = ambiguous


class HubSpotConfigError(HubSpotError):
    """No token configured, so we never even called HubSpot."""


class HubSpotAuthError(HubSpotError):
    """401: token missing, invalid, expired or revoked."""


class HubSpotPermissionError(HubSpotError):
    """403: token is valid but lacks a required scope."""


class HubSpotNotFoundError(HubSpotError):
    """404: record does not exist (or is archived)."""


class HubSpotValidationError(HubSpotError):
    """400/409/422: HubSpot rejected the request body or parameters."""


class HubSpotRateLimitError(HubSpotError):
    """429: too many requests."""

    def __init__(self, message: str, *, retry_after: str | None = None, **kwargs) -> None:
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class HubSpotTimeoutError(HubSpotError):
    """HubSpot did not respond within the configured timeout."""


class HubSpotUnavailableError(HubSpotError):
    """5xx from HubSpot, or a network failure before we got any response."""


class HubSpotWritesDisabledError(HubSpotError):
    """A write was attempted while HUBSPOT_ALLOW_WRITES is false."""
