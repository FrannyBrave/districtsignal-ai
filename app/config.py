"""Application settings, loaded from environment variables (and a local .env file).

The HubSpot token is a SecretStr, so it prints as '**********' in logs, reprs and
tracebacks. Read the real value only at the moment you build the Authorization header.
"""

from functools import lru_cache

import tempfile
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DistrictSignal AI"
    log_level: str = "INFO"

    hubspot_access_token: SecretStr | None = None
    hubspot_base_url: str = "https://api.hubapi.com"
    # Date-based CRM API version (verified current in HubSpot docs, Dec 2026).
    hubspot_api_version: str = "2026-09"
    hubspot_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # Safety switch: create/update calls are refused unless explicitly enabled.
    hubspot_allow_writes: bool = False
    hubspot_max_attempts: int = Field(default=3, ge=1, le=5)

    # Stage 2: storage and datasets
    database_path: str = "data/districtsignal.db"
    districts_dataset_path: str = "data/synthetic/districts.json"
    documents_dataset_path: str = "data/synthetic/documents.json"

    # Stage 2: Claude signal extraction. Paid API, so it is off unless explicitly enabled.
    anthropic_api_key: SecretStr | None = None
    claude_extraction_enabled: bool = False
    claude_model: str = "claude-sonnet-5-5"
    claude_effort: str = "medium"
    claude_max_tokens: int = Field(default=4000, ge=1000, le=16000)
    # Hard cap per processing run; a call is skipped if its worst-case cost could exceed what is left.
    claude_run_budget_usd: float = Field(default=0.50, gt=0, le=10)
    claude_timeout_seconds: float = Field(default=120.0, gt=0, le=600)

    # Stage 3: CRM sync and automation
    # Shared secret for HMAC-signed webhooks (n8n -> /webhooks/signals). Webhook is disabled until set.
    webhook_secret: SecretStr | None = None
    webhook_max_skew_seconds: int = Field(default=300, ge=30, le=3600)
    # Required in the X-API-Key header for CRM planning, approval and execution endpoints.
    admin_api_key: SecretStr | None = None
    # HubSpot owner ID for follow-up tasks on accounts that have no owner (unset = unassigned).
    routing_default_owner_id: str | None = None
    crm_action_max_attempts: int = Field(default=3, ge=1, le=10)

    # Stage 4: public demo. Read-only API over a recorded snapshot; every credential and live switch is
    # forced off here, whatever the environment says, so a visitor can never reach HubSpot or Claude.
    demo_mode: bool = False
    demo_snapshot_path: str = "data/demo/demo_snapshot.sql"
    demo_database_path: str = str(Path(tempfile.gettempdir()) / "districtsignal-demo.db")  # rebuilt each start

    @model_validator(mode="after")
    def _apply_demo_mode(self) -> "Settings":
        if self.demo_mode:
            self.hubspot_access_token = None
            self.hubspot_allow_writes = False
            self.anthropic_api_key = None
            self.claude_extraction_enabled = False
            self.webhook_secret = None
            self.admin_api_key = None
            self.database_path = self.demo_database_path
        return self

    @field_validator("routing_default_owner_id", mode="before")
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
