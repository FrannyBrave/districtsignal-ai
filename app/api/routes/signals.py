import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.deps import DbDep, get_signal_service
from app.config import get_settings
from app.services.predictive_model import DEFAULT_MODEL_PATH, ModelArtifact, load_model_artifact
from app.services.signal_service import AccountScore, ProcessResult, SignalService, SignalView
from app.storage import repository as repo

router = APIRouter(tags=["signals"])

SignalDep = Annotated[SignalService, Depends(get_signal_service)]


@router.post("/signals/process", response_model=ProcessResult)
def process_signals(service: SignalDep) -> ProcessResult:
    """Extract, match, de-duplicate and score signals from the configured document dataset.
    Calls the Claude API (paid) once per new, non-duplicate document."""
    return service.process_file(get_settings().documents_dataset_path)


@router.post("/signals/rescore")
def rescore_signals(service: SignalDep) -> dict:
    """Re-apply current scoring rules (and today's date) to stored signals. No Claude calls."""
    return service.rescore()


@router.get("/signals", response_model=list[SignalView])
def list_signals(
    service: SignalDep,
    district_id: str | None = None,
    min_score: Annotated[int | None, Query(ge=0, le=100)] = None,
    include_duplicates: bool = False,
) -> list[SignalView]:
    return service.list_signals(district_id=district_id, min_score=min_score,
                                include_duplicates=include_duplicates)


@router.get("/signals/{signal_id}", response_model=SignalView)
def get_signal(service: SignalDep, signal_id: int) -> SignalView:
    signal = service.get_signal(signal_id)
    if signal is None:
        raise HTTPException(status_code=404, detail=f"Signal {signal_id} not found")
    return signal


@router.get("/signals/{signal_id}/prediction")
def get_signal_prediction(service: SignalDep, signal_id: int) -> dict:
    """Calibrated qualification probability with exact additive feature explanations."""
    signal = service.get_signal(signal_id)
    if signal is None:
        raise HTTPException(status_code=404, detail=f"Signal {signal_id} not found")
    if signal.prediction is None:
        raise HTTPException(status_code=503, detail="Predictive model artifact not trained yet")
    return {"signal_id": signal_id, "prediction": signal.prediction}


@router.get("/models/signal-conversion", response_model=ModelArtifact)
def get_signal_conversion_model() -> ModelArtifact:
    """Model card, holdout/CV metrics, baseline comparison, and calibration bins."""
    if not DEFAULT_MODEL_PATH.exists():
        raise HTTPException(status_code=503, detail="Predictive model artifact not found")
    return load_model_artifact()


@router.get("/accounts/scores", response_model=list[AccountScore])
def account_scores(service: SignalDep) -> list[AccountScore]:
    """Districts ranked by their strongest buying signal."""
    return service.account_scores(default_owner_id=get_settings().routing_default_owner_id)


class Run(BaseModel):
    id: int
    run_type: str
    status: str
    started_at: str
    finished_at: str | None
    stats: dict | None
    error: str | None


@router.get("/runs", response_model=list[Run])
def list_runs(conn: DbDep, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[Run]:
    """Execution history of ingestion, matching and processing jobs."""
    return [
        Run(**{**dict(r), "stats": json.loads(r["stats"]) if r["stats"] else None})
        for r in repo.list_runs(conn, limit)
    ]


class Document(BaseModel):
    id: str
    doc_type: str
    title: str
    source_url: str | None
    published_date: str | None
    data_provenance: str
    status: str
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    latency_ms: int | None
    processed_at: str


@router.get("/documents/{document_id}", response_model=Document)
def get_document(conn: DbDep, document_id: str) -> Document:
    """Source document of a signal, with the extraction cost and latency it incurred."""
    row = repo.get_document(conn, document_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found")
    return Document(**{k: row[k] for k in Document.model_fields})
