"""Tests for the explainable predictive signal-conversion model, API routes, and draft notes."""

from __future__ import annotations

import json
import math
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.api.deps import DbDep, get_hubspot_client, get_signal_service
from app.main import create_app
from app.services.crm_sync_service import _note_html
from app.services.predictive_model import (
    DEFAULT_MODEL_PATH,
    PredictionInput,
    explain_prediction,
    extract_features,
    generate_synthetic_outcomes,
    load_model_artifact,
    train_and_evaluate,
)
from app.services.signal_service import SignalService, SignalView
from scripts.train_predictive_model import check_gates
from tests.conftest import TODAY, FakeExtractor, hubspot_companies_json, make_client


def test_feature_extraction_handles_categories_deadlines_and_missing_values() -> None:
    hot_feats = extract_features(
        PredictionInput(
            product_categories=["literacy_curriculum", "assessment"],
            deadline="2026-12-20",
            estimated_value_usd=1_000_000,
            district_enrollment=15_000,
            in_crm=True,
            funding_source="Title I",
        ),
        today=TODAY,
    )
    assert hot_feats["core_category_fit"] == 1.0
    assert hot_feats["off_target_category"] == 0.0
    assert hot_feats["urgency_near_term"] == 1.0
    assert hot_feats["deadline_missing"] == 0.0
    assert hot_feats["in_crm"] == 1.0
    assert hot_feats["has_funding_source"] == 1.0

    sparse_feats = extract_features(
        PredictionInput(product_categories=["food_services"], deadline=None),
        today=TODAY,
    )
    assert sparse_feats["off_target_category"] == 1.0
    assert sparse_feats["core_category_fit"] == 0.0
    assert sparse_feats["deadline_missing"] == 1.0
    assert sparse_feats["in_crm"] == 0.0
    assert sparse_feats["has_funding_source"] == 0.0


def test_committed_model_artifact_passes_quality_and_additivity_gates() -> None:
    assert DEFAULT_MODEL_PATH.exists(), "Run scripts/train_predictive_model.py first"
    payload = json.loads(DEFAULT_MODEL_PATH.read_text(encoding="utf-8"))
    failures = check_gates(payload)
    assert failures == [], f"Model gates failed: {failures}"


def test_training_reproducible_and_beats_baseline() -> None:
    records = generate_synthetic_outcomes(600, seed=7)
    a1 = train_and_evaluate(records, seed=7)
    a2 = train_and_evaluate(records, seed=7)
    assert a1.weights == a2.weights
    assert a1.holdout_metrics["roc_auc"] > 0.80
    assert a1.holdout_metrics["brier_score"] < a1.baseline_metrics["brier_score"]


def test_exact_log_odds_and_pp_additivity_plus_seller_explanation() -> None:
    artifact = load_model_artifact()
    hot = explain_prediction(
        PredictionInput(
            product_categories=["literacy_curriculum"],
            deadline="2026-12-20",
            estimated_value_usd=1_500_000,
            district_enrollment=25_000,
            in_crm=True,
            funding_source="Title I",
        ),
        today=TODAY,
        artifact=artifact,
    )
    reconstructed_logit = hot.intercept + sum(c.log_odds_contribution for c in hot.contributions)
    assert math.isclose(reconstructed_logit, hot.logit, abs_tol=1e-4)

    reconstructed_prob = hot.baseline_probability + sum(c.pp_impact for c in hot.contributions) / 100.0
    assert math.isclose(reconstructed_prob, hot.probability, abs_tol=0.002)
    assert hot.probability > 0.70
    assert hot.top_positive_drivers
    assert "Prioritize" in hot.suggested_action
    assert "base rate" in hot.seller_summary

    off_target = explain_prediction(
        PredictionInput(
            product_categories=["food_services"],
            deadline="2027-01-05",
            estimated_value_usd=4_500_000,
            district_enrollment=31_500,
            in_crm=True,
        ),
        today=TODAY,
        artifact=artifact,
    )
    assert off_target.probability < hot.probability
    assert "Deprioritize" in off_target.suggested_action
    assert any("Off-target" in d for d in off_target.top_negative_drivers)


def test_note_html_embeds_predictive_explanation() -> None:
    artifact = load_model_artifact()
    pred = explain_prediction(
        PredictionInput(
            product_categories=["math_curriculum"],
            deadline="2027-01-05",
            estimated_value_usd=800_000,
            district_enrollment=12_000,
            in_crm=True,
        ),
        today=TODAY,
        artifact=artifact,
    )
    signal = SignalView(
        id=1,
        document_id="doc-1",
        data_provenance="synthetic",
        district_id="SYN-AZ-0001",
        district_name="Westbrook Unified",
        district_match_method="domain",
        signal_type="rfp",
        summary="Math curriculum adoption RFP.",
        reference_id="RFP-2027-01",
        product_categories=["math_curriculum"],
        estimated_value_usd=800_000,
        deadline="2027-01-05",
        funding_source="Title I",
        evidence="District requests math curriculum bids.",
        is_duplicate=False,
        duplicate_of=None,
        score={
            "total": 92,
            "tier": "hot",
            "relevance": 40,
            "urgency": 30,
            "opportunity_fit": 22,
            "explanation": ["Relevance 40/40: core product fit (math_curriculum)."],
        },
        prediction=pred.model_dump(),
    )
    html = _note_html(signal, "synthetic")
    assert "Why this score:" in html
    assert "Predictive qualified-pipeline probability:" in html
    assert "Why the model suggests this:" in html
    assert "Recommended action:" in html


def test_prediction_and_model_card_api_endpoints() -> None:
    extractor = FakeExtractor()
    hubspot = make_client(lambda r: httpx.Response(200, json=hubspot_companies_json()))

    def signal_service(conn: DbDep) -> SignalService:
        return SignalService(conn, extractor, today=TODAY)

    app = create_app()
    app.dependency_overrides[get_hubspot_client] = lambda: hubspot
    app.dependency_overrides[get_signal_service] = signal_service
    with TestClient(app) as client:
        assert client.post("/districts/ingest").status_code == 200
        assert client.post("/districts/match-hubspot").status_code == 200
        assert client.post("/signals/process").status_code == 200

        signals = client.get("/signals").json()
        assert signals[0]["prediction"] is not None
        sig_id = signals[0]["id"]

        pred_resp = client.get(f"/signals/{sig_id}/prediction")
        assert pred_resp.status_code == 200
        pred = pred_resp.json()["prediction"]
        assert 0.0 <= pred["probability"] <= 1.0
        assert pred["seller_summary"]
        assert len(pred["contributions"]) == 10

        assert client.get("/signals/9999/prediction").status_code == 404

        card_resp = client.get("/models/signal-conversion")
        assert card_resp.status_code == 200
        card = card_resp.json()
        assert card["algorithm"] == "l2_logistic_regression_irls"
        assert card["data_provenance"] == "synthetic"
        assert card["holdout_metrics"]["roc_auc"] >= 0.85
        assert Path(DEFAULT_MODEL_PATH).exists()
