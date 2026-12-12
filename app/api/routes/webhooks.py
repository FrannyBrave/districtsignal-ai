"""Inbound webhook for buying signals that arrive already structured (e.g. from n8n).

It never calls Claude (no cost per request) and never writes to HubSpot: signals are matched, de-duplicated,
scored and stored. CRM actions still go through /crm/plan -> human approval -> /crm/execute.
"""

import asyncio
import json
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from app.api.deps import DbDep
from app.api.security import verify_webhook
from app.integrations.claude.extractor import ExtractedSignal
from app.services.signal_service import SignalService, WebhookDocument
from app.storage import repository as repo

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

MAX_BODY_BYTES = 64 * 1024
_WEBHOOK_WRITE_LOCK = asyncio.Lock()


class SignalWebhook(BaseModel):
    event_id: str = Field(min_length=8, max_length=100)
    source: str = Field(min_length=1, max_length=50)
    data_provenance: Literal["synthetic", "verified_public"]
    document: WebhookDocument
    signals: list[ExtractedSignal] = Field(min_length=1, max_length=20)


@router.post("/signals")
async def receive_signals(
    request: Request,
    conn: DbDep,
    x_districtsignal_timestamp: Annotated[str | None, Header()] = None,
    x_districtsignal_signature: Annotated[str | None, Header()] = None,
) -> dict:
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail=f"Body exceeds {MAX_BODY_BYTES} bytes.")
    # Verify the signature over the exact raw bytes before parsing anything.
    verify_webhook(body, x_districtsignal_timestamp, x_districtsignal_signature)
    try:
        event = SignalWebhook.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=json.loads(exc.json(include_url=False))) from None

    async with _WEBHOOK_WRITE_LOCK:
        previous = repo.get_webhook_event(conn, event.event_id)
        if previous:
            return {**json.loads(previous["result"]), "duplicate_event": True}

        try:
            conn.execute("BEGIN IMMEDIATE")
            previous = repo.get_webhook_event(conn, event.event_id)
            if previous:
                conn.rollback()
                return {**json.loads(previous["result"]), "duplicate_event": True}

            result = SignalService(conn, None).ingest_structured(
                event.document,
                event.signals,
                provenance=event.data_provenance,
                commit=False,
            )
            repo.insert_webhook_event(conn, event.event_id, event.source, result)
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            previous = repo.get_webhook_event(conn, event.event_id)
            if previous:
                return {**json.loads(previous["result"]), "duplicate_event": True}
            raise

    return {**result, "event_id": event.event_id, "duplicate_event": False}
