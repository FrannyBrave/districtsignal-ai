"""Document processing pipeline: dedup document → Claude extraction → district match → signal dedup → score → store."""

import hashlib
import json
import logging
import re
import sqlite3
from datetime import date
from typing import Protocol

from pydantic import BaseModel, ValidationError

from app.integrations.claude.extractor import (
    DocumentInput,
    ExtractedSignal,
    ExtractionError,
    ExtractionBudgetError,
    ExtractionNotConfiguredError,
    ExtractionOutcome,
)
from app.services.datasets import load_dataset
from app.services.matching import MatchKey, find_match
from app.services.normalization import content_hash, normalize_name, normalize_state
from app.services.predictive_model import DEFAULT_MODEL_PATH, PredictionInput, explain_prediction
from app.services.runs import tracked_run
from app.services.scoring import ScoreInput, score_signal
from app.services.routing import RouteInput, route_signal
from app.storage import repository as repo

logger = logging.getLogger(__name__)


class Extractor(Protocol):
    def extract(self, doc: DocumentInput) -> ExtractionOutcome: ...

    def max_cost_usd(self, doc: DocumentInput) -> float: ...


class RawDocument(DocumentInput):
    source_url: str | None = None


class WebhookDocument(BaseModel):
    doc_id: str
    doc_type: str
    title: str
    source_url: str | None = None
    published_date: str | None = None


class ProcessResult(BaseModel):
    run_id: int
    data_provenance: str
    documents_received: int
    documents_processed: int
    documents_skipped_already_processed: int
    documents_duplicate_content: int
    documents_failed: list[dict]
    signals_created: int
    signals_duplicate: int
    signals_unmatched_district: int
    budget_usd: float
    cost_usd: float
    input_tokens: int
    output_tokens: int
    extractions: list[dict]  # per document: model, tokens, cost, latency, signal count


class SignalView(BaseModel):
    id: int
    document_id: str
    data_provenance: str
    district_id: str | None
    district_name: str | None
    district_match_method: str | None
    signal_type: str
    summary: str
    reference_id: str | None
    product_categories: list[str]
    estimated_value_usd: int | None
    deadline: str | None
    funding_source: str | None
    evidence: str
    is_duplicate: bool
    duplicate_of: int | None
    score: dict | None
    prediction: dict | None = None


class AccountScore(BaseModel):
    district_id: str
    district_name: str
    hubspot_company_id: str | None
    data_provenance: str
    top_score: int | None
    tier: str
    active_signals: int
    top_signal_id: int | None
    top_signal_summary: str | None
    route: str | None = None               # what the routing rules would do with the top signal today
    recommended_action: str | None = None


TIER_RANK = {"hot": 0, "warm": 1, "cold": 2}


def _rank_key(s: "SignalView") -> tuple[int, int]:
    """Tier first (an off-target signal is capped at cold whatever its total), then total."""
    if not s.score:
        return (9, 0)
    return (TIER_RANK.get(s.score["tier"], 9), -s.score["total"])


def signal_fingerprint(district_ref: str, s: ExtractedSignal) -> str:
    """Same district + same type + same solicitation (reference no., else deadline, else value) = same signal."""
    if s.reference_id:
        anchor = "ref:" + re.sub(r"[^a-z0-9]", "", s.reference_id.lower()).removeprefix("rfp")
    elif s.deadline:
        anchor = f"deadline:{s.deadline}"
    elif s.estimated_value_usd is not None:
        anchor = f"value:{s.estimated_value_usd}"
    else:
        anchor = "summary:" + normalize_name(s.summary)
    return hashlib.sha256(f"{district_ref}|{s.signal_type}|{anchor}".encode()).hexdigest()[:32]


def _compute_prediction(row: sqlite3.Row, *, today: date | None = None) -> dict | None:
    if not DEFAULT_MODEL_PATH.exists():
        return None
    row_keys = set(row.keys())
    enrollment = row["district_enrollment"] if "district_enrollment" in row_keys else None
    hubspot_id = row["district_hubspot_company_id"] if "district_hubspot_company_id" in row_keys else None
    pred = explain_prediction(
        PredictionInput(
            product_categories=json.loads(row["product_categories"]),
            deadline=row["deadline"],
            estimated_value_usd=row["estimated_value_usd"],
            district_enrollment=enrollment,
            in_crm=bool(hubspot_id),
            funding_source=row["funding_source"],
        ),
        today=today or date.today(),
    )
    return pred.model_dump()


def row_to_signal(row: sqlite3.Row, *, today: date | None = None) -> SignalView:
    score = None
    if row["total"] is not None:
        score = {
            "total": row["total"], "tier": row["tier"], "relevance": row["relevance"],
            "urgency": row["urgency"], "opportunity_fit": row["opportunity_fit"],
            "explanation": json.loads(row["explanation"]),
        }
    return SignalView(
        id=row["id"], document_id=row["document_id"], data_provenance=row["data_provenance"],
        district_id=row["district_id"], district_name=row["district_name"],
        district_match_method=row["district_match_method"], signal_type=row["signal_type"],
        summary=row["summary"], reference_id=row["reference_id"],
        product_categories=json.loads(row["product_categories"]),
        estimated_value_usd=row["estimated_value_usd"], deadline=row["deadline"],
        funding_source=row["funding_source"], evidence=row["evidence"],
        is_duplicate=bool(row["is_duplicate"]), duplicate_of=row["duplicate_of"],
        score=score, prediction=_compute_prediction(row, today=today),
    )


class SignalService:
    def __init__(
        self,
        conn: sqlite3.Connection,
        extractor: Extractor | None,
        *,
        today: date | None = None,
        budget_usd: float = 0.50,
    ) -> None:
        self._conn = conn
        self._extractor = extractor
        self._today = today or date.today()
        self._budget_usd = budget_usd

    def process_file(self, path: str) -> ProcessResult:
        records, provenance = load_dataset(path, "documents")
        return self.process(records, provenance=provenance)

    def process(self, documents: list[dict], *, provenance: str) -> ProcessResult:
        if self._extractor is None:
            raise ExtractionNotConfiguredError(
                "Claude extraction is disabled. Set ANTHROPIC_API_KEY and CLAUDE_EXTRACTION_ENABLED=true "
                "(this calls a paid API)."
            )
        with tracked_run(self._conn, "process_signals") as stats:
            counts = dict(processed=0, skipped=0, dup_content=0, created=0, dup_signals=0, unmatched=0)
            failed: list[dict] = []
            extractions: list[dict] = []
            spent = 0.0
            districts = {r["id"]: r for r in repo.list_districts(self._conn)}
            district_keys = [
                MatchKey(ref=r["id"], domain=r["domain"], normalized_name=r["normalized_name"], state=r["state"])
                for r in districts.values()
            ]

            for i, raw in enumerate(documents):
                try:
                    doc = RawDocument.model_validate(raw)
                except ValidationError as exc:
                    failed.append({"row": i, "error": f"invalid document: {exc.error_count()} errors"})
                    continue
                if repo.get_document(self._conn, doc.doc_id):
                    counts["skipped"] += 1
                    continue
                digest = content_hash(doc.text)
                original = repo.get_document_by_hash(self._conn, digest)
                doc_row = {"id": doc.doc_id, "content_hash": digest, "doc_type": doc.doc_type,
                           "title": doc.title, "source_url": doc.source_url,
                           "published_date": doc.published_date, "data_provenance": provenance}
                if original:
                    # Identical text already processed: store a pointer, don't pay for extraction again.
                    repo.insert_document(self._conn, {**doc_row, "status": "duplicate_content",
                                                      "duplicate_of": original["id"]})
                    counts["dup_content"] += 1
                    continue

                worst_case = self._extractor.max_cost_usd(doc)
                if spent + worst_case > self._budget_usd:
                    # Not stored, so the document is picked up by a later (separately approved) run.
                    failed.append({"doc_id": doc.doc_id, "error": str(ExtractionBudgetError(
                        f"skipped: worst-case ${worst_case:.4f} would exceed the remaining "
                        f"${self._budget_usd - spent:.4f} of the ${self._budget_usd:.2f} run budget"))})
                    continue
                try:
                    outcome = self._extractor.extract(doc)
                except ExtractionError as exc:
                    # Not stored, so the document is retried on the next run.
                    failed.append({"doc_id": doc.doc_id, "error": str(exc)})
                    continue

                spent += outcome.cost_usd
                metrics = {"model": outcome.model, "input_tokens": outcome.input_tokens,
                           "output_tokens": outcome.output_tokens, "cost_usd": round(outcome.cost_usd, 6),
                           "latency_ms": outcome.latency_ms}
                extractions.append({"doc_id": doc.doc_id, **metrics, "signals": len(outcome.result.signals)})
                repo.insert_document(self._conn, {**doc_row, "status": "processed", **metrics})
                counts["processed"] += 1
                for extracted in outcome.result.signals:
                    self._store_signal(doc.doc_id, extracted, districts, district_keys, counts)
                self._conn.commit()

            usage = {"cost_usd": round(spent, 6),
                     "input_tokens": sum(e["input_tokens"] for e in extractions),
                     "output_tokens": sum(e["output_tokens"] for e in extractions)}
            stats.update(counts, failed=len(failed), budget_usd=self._budget_usd, **usage)
            return ProcessResult(
                run_id=stats["run_id"], data_provenance=provenance, documents_received=len(documents),
                documents_processed=counts["processed"], documents_skipped_already_processed=counts["skipped"],
                documents_duplicate_content=counts["dup_content"], documents_failed=failed,
                signals_created=counts["created"], signals_duplicate=counts["dup_signals"],
                signals_unmatched_district=counts["unmatched"], budget_usd=self._budget_usd,
                extractions=extractions, **usage,
            )

    def _store_signal(self, doc_id: str, s: ExtractedSignal, districts: dict, keys: list[MatchKey],
                      counts: dict) -> None:
        match = find_match(MatchKey.build("", name=s.district_name, state=s.district_state), keys)
        district = districts.get(match.ref) if match else None
        if not match:
            counts["unmatched"] += 1
        district_ref = match.ref if match else f"{normalize_name(s.district_name)}|{normalize_state(s.district_state)}"

        fingerprint = signal_fingerprint(district_ref, s)
        original = repo.find_signal_by_fingerprint(self._conn, fingerprint)
        signal_id = repo.insert_signal(self._conn, {
            "fingerprint": fingerprint, "document_id": doc_id,
            "district_id": match.ref if match else None,
            "district_match_method": match.method if match else None,
            "signal_type": s.signal_type, "summary": s.summary, "reference_id": s.reference_id,
            "product_categories": json.dumps(s.product_categories),
            "estimated_value_usd": s.estimated_value_usd, "deadline": s.deadline,
            "funding_source": s.funding_source, "evidence": s.evidence,
            "extracted_json": s.model_dump_json(),
            "is_duplicate": 1 if original else 0, "duplicate_of": original["id"] if original else None,
        })
        if original:
            counts["dup_signals"] += 1
            return
        counts["created"] += 1
        score = score_signal(ScoreInput(
            product_categories=s.product_categories, deadline=s.deadline,
            estimated_value_usd=s.estimated_value_usd,
            district_enrollment=district["enrollment"] if district else None,
            in_crm=bool(district and district["hubspot_company_id"]),
        ), today=self._today)
        repo.insert_score(self._conn, signal_id, score.model_dump())

    def ingest_structured(
        self,
        doc: "WebhookDocument",
        signals: list[ExtractedSignal],
        *,
        provenance: str,
        commit: bool = True,
    ) -> dict:
        """Store signals that arrive already structured (e.g. via the webhook). No Claude call, no cost."""
        if repo.get_document(self._conn, doc.doc_id):
            return {"document_id": doc.doc_id, "status": "already_processed", "signal_ids": []}
        districts = {r["id"]: r for r in repo.list_districts(self._conn)}
        keys = [MatchKey(ref=r["id"], domain=r["domain"], normalized_name=r["normalized_name"], state=r["state"])
                for r in districts.values()]
        counts = dict(created=0, dup_signals=0, unmatched=0)
        canonical = json.dumps([s.model_dump() for s in signals], sort_keys=True)
        repo.insert_document(self._conn, {
            "id": doc.doc_id, "content_hash": content_hash(f"{doc.title}|{canonical}"), "doc_type": doc.doc_type,
            "title": doc.title, "source_url": doc.source_url, "published_date": doc.published_date,
            "data_provenance": provenance, "status": "processed",
        })
        before = {r["id"] for r in repo.list_signals(self._conn, include_duplicates=True)}
        for extracted in signals:
            self._store_signal(doc.doc_id, extracted, districts, keys, counts)
        if commit:
            self._conn.commit()
        new_ids = sorted({r["id"] for r in repo.list_signals(self._conn, include_duplicates=True)} - before)
        return {"document_id": doc.doc_id, "status": "processed", "signal_ids": new_ids,
                "signals_created": counts["created"], "signals_duplicate": counts["dup_signals"],
                "signals_unmatched_district": counts["unmatched"]}

    def rescore(self) -> dict:
        """Re-apply the current scoring rules to stored signals. Free: no Claude calls."""
        with tracked_run(self._conn, "rescore_signals") as stats:
            changed = 0
            for row in repo.list_scorable_signals(self._conn):
                before = repo.get_signal(self._conn, row["id"])
                score = score_signal(ScoreInput(
                    product_categories=json.loads(row["product_categories"]), deadline=row["deadline"],
                    estimated_value_usd=row["estimated_value_usd"], district_enrollment=row["enrollment"],
                    in_crm=bool(row["hubspot_company_id"]),
                ), today=self._today)
                if (before["total"], before["tier"]) != (score.total, score.tier):
                    changed += 1
                repo.insert_score(self._conn, row["id"], score.model_dump())
            stats.update(changed=changed)
            return {"run_id": stats["run_id"], "signals_changed": changed}

    # ---------- reads ----------

    def list_signals(self, *, district_id: str | None = None, min_score: int | None = None,
                     include_duplicates: bool = False) -> list[SignalView]:
        rows = repo.list_signals(self._conn, district_id=district_id, min_score=min_score,
                                 include_duplicates=include_duplicates)
        return [row_to_signal(r, today=self._today) for r in rows]

    def get_signal(self, signal_id: int) -> SignalView | None:
        row = repo.get_signal(self._conn, signal_id)
        return row_to_signal(row, today=self._today) if row else None

    def account_scores(self, default_owner_id: str | None = None) -> list[AccountScore]:
        """Account score = its highest-scoring non-duplicate signal; the recommendation comes from routing."""
        by_district: dict[str, list[SignalView]] = {}
        for s in self.list_signals():
            if s.district_id:
                by_district.setdefault(s.district_id, []).append(s)
        results = []
        for d in repo.list_districts(self._conn):
            signals = by_district.get(d["id"], [])
            top = min(signals, key=_rank_key, default=None)
            decision = route_signal(RouteInput(
                tier=top.score["tier"], relevance=top.score["relevance"], urgency=top.score["urgency"],
                hubspot_company_id=d["hubspot_company_id"], account_owner_id=d["hubspot_owner_id"],
                default_owner_id=default_owner_id,
            )) if top and top.score else None
            results.append(AccountScore(
                route=decision.route if decision else None,
                recommended_action=decision.reason if decision else "No buying signals yet.",
                district_id=d["id"], district_name=d["name"], hubspot_company_id=d["hubspot_company_id"],
                data_provenance=d["data_provenance"],
                top_score=top.score["total"] if top and top.score else None,
                tier=top.score["tier"] if top and top.score else "no_signals",
                active_signals=len(signals), top_signal_id=top.id if top else None,
                top_signal_summary=top.summary if top else None,
            ))
        return sorted(results, key=lambda a: (TIER_RANK.get(a.tier, 9), -(a.top_score or 0)))
