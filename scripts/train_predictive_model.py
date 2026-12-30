"""Train, evaluate, and persist DistrictSignal's explainable predictive model.

  python scripts/train_predictive_model.py --check-gates

Generates synthetic K-12 pipeline outcome records (clearly tagged synthetic), fits an
L2-regularized Logistic Regression via IRLS, computes 5-fold CV and holdout calibration
metrics, and optionally enforces CI quality gates.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.predictive_model import (  # noqa: E402
    DEFAULT_MODEL_PATH,
    PredictionInput,
    explain_prediction,
    generate_synthetic_outcomes,
    save_json,
    train_and_evaluate,
)

DATASET_PATH = ROOT / "data" / "synthetic" / "historical_outcomes.json"


def check_gates(artifact_dict: dict) -> list[str]:
    failures: list[str] = []
    hm = artifact_dict["holdout_metrics"]
    bm = artifact_dict["baseline_metrics"]
    if hm["roc_auc"] < 0.85:
        failures.append(f"Holdout ROC-AUC {hm['roc_auc']} < 0.85")
    if hm["pr_auc"] < 0.70:
        failures.append(f"Holdout PR-AUC {hm['pr_auc']} < 0.70")
    if hm["brier_score"] > 0.14 or hm["brier_score"] >= bm["brier_score"]:
        failures.append(
            f"Holdout Brier {hm['brier_score']} must be <= 0.14 and beat baseline {bm['brier_score']}"
        )
    if hm["ece"] > 0.06:
        failures.append(f"Holdout ECE {hm['ece']} > 0.06")

    # Verify exact additivity in log-odds space on a representative sample
    from app.services.predictive_model import ModelArtifact

    artifact = ModelArtifact.model_validate(artifact_dict)
    pred = explain_prediction(
        PredictionInput(
            product_categories=["literacy_curriculum", "assessment"],
            deadline="2027-01-15",
            estimated_value_usd=1_200_000,
            district_enrollment=18_400,
            in_crm=True,
            funding_source="Title I",
        ),
        today=date(2026, 12, 30),
        artifact=artifact,
    )
    reconstructed = pred.intercept + sum(c.log_odds_contribution for c in pred.contributions)
    if abs(reconstructed - pred.logit) > 1e-4:
        failures.append(f"Additivity check failed: reconstructed={reconstructed}, logit={pred.logit}")
    return failures


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=1200)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--check-gates", action="store_true")
    ap.add_argument("--out", type=Path, default=DEFAULT_MODEL_PATH)
    args = ap.parse_args()

    records = generate_synthetic_outcomes(args.samples, seed=args.seed)
    save_json({"data_provenance": "synthetic", "records": records}, DATASET_PATH)

    artifact = train_and_evaluate(records, seed=args.seed)
    payload = artifact.model_dump()
    save_json(payload, args.out)

    hm = artifact.holdout_metrics
    cv = artifact.cv_metrics
    bm = artifact.baseline_metrics
    print(f"Trained {artifact.algorithm} v{artifact.model_version} on {len(records)} synthetic records")
    print(f"  Holdout (n={artifact.test_size}): ROC-AUC={hm['roc_auc']} PR-AUC={hm['pr_auc']} "
          f"Brier={hm['brier_score']} (baseline {bm['brier_score']}) ECE={hm['ece']}")
    print(f"  5-fold CV: ROC-AUC={cv['roc_auc_mean']} PR-AUC={cv['pr_auc_mean']} Brier={cv['brier_score_mean']}")
    print(f"  Saved dataset -> {DATASET_PATH.relative_to(ROOT)}")
    print(f"  Saved model   -> {args.out.relative_to(ROOT)}")

    if args.check_gates:
        failures = check_gates(payload)
        if failures:
            print("GATE FAILURES:", file=sys.stderr)
            for f in failures:
                print(f"  - {f}", file=sys.stderr)
            return 1
        print("[PASS] Predictive model quality & additivity gates passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
