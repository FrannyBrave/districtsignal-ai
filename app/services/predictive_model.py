"""Explainable predictive model for K-12 buying-signal qualification probability.

Model: L2-regularized Logistic Regression trained via Newton-Raphson / IRLS in pure Python
(zero extra ML runtime dependencies, keeping Docker lean and `pip-audit --strict` clean).

Why Logistic Regression for seller-facing explanations?
  1. Exact additivity in log-odds space: intercept + sum_j(contribution_j) == logit(p).
     No surrogate approximations are needed to explain why the model predicted a score.
  2. Well-calibrated probabilities for prioritization (verified via Brier score & ECE).
  3. Monotonic, auditable drivers that map directly to plain-English seller recommendations.

IMPORTANT: Training outcomes in `data/synthetic/historical_outcomes.json` are synthetic
portfolio data generated for reproducible offline evaluation — no real customer outcomes.
"""

from __future__ import annotations

import json
import math
import random
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.services.scoring import ADJACENT_CATEGORIES, CORE_CATEGORIES

MODEL_VERSION = "1.0.0"
DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "data" / "models" / "signal_conversion_model.json"

FEATURE_NAMES: tuple[str, ...] = (
    "core_category_fit",
    "adjacent_category_fit",
    "off_target_category",
    "urgency_near_term",
    "urgency_mid_term",
    "deadline_missing",
    "log_estimated_value",
    "log_enrollment",
    "in_crm",
    "has_funding_source",
)

FEATURE_LABELS: dict[str, str] = {
    "core_category_fit": "Core product fit (literacy/math/assessment/intervention)",
    "adjacent_category_fit": "Adjacent category fit only (PD / EdTech platform)",
    "off_target_category": "Off-target category (outside offering)",
    "urgency_near_term": "Urgent deadline (<= 30 days)",
    "urgency_mid_term": "Near-term deadline (31-90 days)",
    "deadline_missing": "No dated deadline stated",
    "log_estimated_value": "Estimated contract value (log scale)",
    "log_enrollment": "District enrollment size (log scale)",
    "in_crm": "Existing HubSpot account",
    "has_funding_source": "Named funding source / approved budget",
}

# Ground-truth log-odds weights used ONLY to synthesize realistic K-12 historical outcomes.
_SYNTHETIC_TRUE_WEIGHTS: dict[str, float] = {
    "core_category_fit": 1.65,
    "adjacent_category_fit": 0.45,
    "off_target_category": -2.60,
    "urgency_near_term": 1.15,
    "urgency_mid_term": 0.55,
    "deadline_missing": -0.45,
    "log_estimated_value": 0.55,
    "log_enrollment": 0.35,
    "in_crm": 0.70,
    "has_funding_source": 0.65,
}
_SYNTHETIC_TRUE_INTERCEPT = -5.65


class PredictionInput(BaseModel):
    product_categories: list[str]
    deadline: str | None = None
    estimated_value_usd: int | None = None
    district_enrollment: int | None = None
    in_crm: bool = False
    funding_source: str | None = None


class FeatureContribution(BaseModel):
    feature: str
    label: str
    raw_value: float
    standardized_value: float
    weight: float
    log_odds_contribution: float
    pp_impact: float = Field(description="Exact additive contribution in percentage points from base rate.")
    direction: str  # "positive" | "negative" | "neutral"


class SignalPrediction(BaseModel):
    model_version: str
    data_provenance: str
    probability: float
    base_rate: float
    baseline_probability: float = Field(description="Model prediction at mean features: sigmoid(intercept).")
    logit: float
    intercept: float
    predicted_label: int
    confidence_band: str  # "high" | "medium" | "low"
    suggested_action: str
    seller_summary: str
    contributions: list[FeatureContribution]
    top_positive_drivers: list[str]
    top_negative_drivers: list[str]


class CalibrationBin(BaseModel):
    bin_low: float
    bin_high: float
    count: int
    mean_predicted: float
    observed_rate: float


class ModelArtifact(BaseModel):
    model_version: str
    algorithm: str
    data_provenance: str
    feature_names: list[str]
    means: list[float]
    stds: list[float]
    weights: list[float]
    intercept: float
    l2_lambda: float
    base_rate: float
    train_size: int
    test_size: int
    holdout_metrics: dict[str, Any]
    cv_metrics: dict[str, Any]
    baseline_metrics: dict[str, Any]
    calibration_bins: list[CalibrationBin]
    coefficients_by_feature: dict[str, float]


def _sigmoid(z: float) -> float:
    if z >= 35.0:
        return 1.0 - 1e-15
    if z <= -35.0:
        return 1e-15
    return 1.0 / (1.0 + math.exp(-z))


def extract_features(data: PredictionInput, *, today: date) -> dict[str, float]:
    """Map raw signal and district attributes into the ordered numeric feature dict."""
    cats = set(data.product_categories)
    has_core = bool(CORE_CATEGORIES.intersection(cats))
    has_adj = bool(ADJACENT_CATEGORIES.intersection(cats)) and not has_core
    off_target = not has_core and not has_adj

    near_term = 0.0
    mid_term = 0.0
    deadline_missing = 1.0
    if data.deadline:
        try:
            days = (date.fromisoformat(data.deadline) - today).days
            deadline_missing = 0.0
            if 0 <= days <= 30:
                near_term = 1.0
            elif 31 <= days <= 90:
                mid_term = 1.0
        except ValueError:
            deadline_missing = 1.0

    # Centered log scales; missing values impute to modest neutral priors.
    log_val = math.log10(max(float(data.estimated_value_usd), 1_000.0)) if data.estimated_value_usd else 5.0
    log_enr = math.log10(max(float(data.district_enrollment), 500.0)) if data.district_enrollment else 3.8

    return {
        "core_category_fit": 1.0 if has_core else 0.0,
        "adjacent_category_fit": 1.0 if has_adj else 0.0,
        "off_target_category": 1.0 if off_target else 0.0,
        "urgency_near_term": near_term,
        "urgency_mid_term": mid_term,
        "deadline_missing": deadline_missing,
        "log_estimated_value": round(log_val, 4),
        "log_enrollment": round(log_enr, 4),
        "in_crm": 1.0 if data.in_crm else 0.0,
        "has_funding_source": 1.0 if (data.funding_source and data.funding_source.strip()) else 0.0,
    }


def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting for small dense systems."""
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("Singular Hessian encountered during IRLS optimization")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        scale = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= scale
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                aug[row][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _compute_standardization(X: list[list[float]]) -> tuple[list[float], list[float]]:
    n = len(X)
    d = len(X[0])
    means = [sum(row[j] for row in X) / n for j in range(d)]
    stds = []
    for j in range(d):
        var = sum((row[j] - means[j]) ** 2 for row in X) / n
        std = math.sqrt(var)
        stds.append(std if std > 1e-8 else 1.0)
    return means, stds


def _standardize(X: list[list[float]], means: list[float], stds: list[float]) -> list[list[float]]:
    return [[(row[j] - means[j]) / stds[j] for j in range(len(means))] for row in X]


def fit_logistic_irls(
    X_std: list[list[float]],
    y: list[int],
    *,
    l2_lambda: float = 1.0,
    max_iter: int = 30,
    tol: float = 1e-8,
) -> tuple[list[float], float]:
    """Fit L2-regularized Logistic Regression (unpenalized intercept) via IRLS."""
    n = len(X_std)
    d = len(X_std[0])
    # Parameter vector theta = [intercept, w_0, ..., w_{d-1}]
    theta = [0.0] * (d + 1)

    for _ in range(max_iter):
        grad = [0.0] * (d + 1)
        hess = [[0.0] * (d + 1) for _ in range(d + 1)]

        for i in range(n):
            row = X_std[i]
            z = theta[0] + sum(theta[j + 1] * row[j] for j in range(d))
            p = _sigmoid(z)
            err = p - y[i]
            w = max(p * (1.0 - p), 1e-9)

            grad[0] += err
            hess[0][0] += w
            for j in range(d):
                xj = row[j]
                grad[j + 1] += err * xj
                hess[0][j + 1] += w * xj
                hess[j + 1][0] += w * xj
                for k in range(j, d):
                    val = w * xj * row[k]
                    hess[j + 1][k + 1] += val
                    if k != j:
                        hess[k + 1][j + 1] += val

        # Add L2 penalty on weights only (never intercept)
        for j in range(d):
            grad[j + 1] += l2_lambda * theta[j + 1]
            hess[j + 1][j + 1] += l2_lambda
        # Tiny ridge on intercept for numerical stability
        hess[0][0] += 1e-9

        step = _solve_linear_system(hess, grad)
        max_delta = max(abs(s) for s in step)
        theta = [theta[idx] - step[idx] for idx in range(d + 1)]
        if max_delta < tol:
            break

    return theta[1:], theta[0]


def predict_proba_batch(
    X: list[list[float]], means: list[float], stds: list[float], weights: list[float], intercept: float
) -> list[float]:
    X_std = _standardize(X, means, stds)
    return [_sigmoid(intercept + sum(w * x for w, x in zip(weights, row))) for row in X_std]


def roc_auc(y_true: list[int], y_prob: list[float]) -> float:
    """Exact ROC-AUC via rank sum (handles ties with average rank)."""
    n_pos = sum(y_true)
    n_neg = len(y_true) - n_pos
    if n_pos == 0 or n_neg == 0:
        return 0.5
    pairs = sorted(zip(y_prob, y_true), key=lambda t: t[0])
    rank_sum = 0.0
    i = 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            if pairs[k][1] == 1:
                rank_sum += avg_rank
        i = j + 1
    return (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def pr_auc(y_true: list[int], y_prob: list[float]) -> float:
    """Average precision (PR-AUC) computed over descending probability thresholds."""
    n_pos = sum(y_true)
    if n_pos == 0:
        return 0.0
    order = sorted(zip(y_prob, y_true), key=lambda t: t[0], reverse=True)
    tp = 0
    ap = 0.0
    for rank, (_, label) in enumerate(order, start=1):
        if label == 1:
            tp += 1
            ap += tp / rank
    return ap / n_pos


def log_loss(y_true: list[int], y_prob: list[float]) -> float:
    total = 0.0
    for yt, yp in zip(y_true, y_prob):
        p = min(max(yp, 1e-12), 1.0 - 1e-12)
        total += -(yt * math.log(p) + (1 - yt) * math.log(1.0 - p))
    return total / len(y_true)


def brier_score(y_true: list[int], y_prob: list[float]) -> float:
    return sum((yt - yp) ** 2 for yt, yp in zip(y_true, y_prob)) / len(y_true)


def calibration_summary(
    y_true: list[int], y_prob: list[float], *, n_bins: int = 5
) -> tuple[float, list[CalibrationBin]]:
    """Compute Expected Calibration Error (ECE) and reliability bins."""
    n = len(y_true)
    bins: list[CalibrationBin] = []
    ece = 0.0
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        idxs = [
            i for i, p in enumerate(y_prob)
            if (lo <= p < hi) or (b == n_bins - 1 and p == hi)
        ]
        if not idxs:
            continue
        mean_p = sum(y_prob[i] for i in idxs) / len(idxs)
        obs = sum(y_true[i] for i in idxs) / len(idxs)
        ece += (len(idxs) / n) * abs(mean_p - obs)
        bins.append(
            CalibrationBin(
                bin_low=round(lo, 2),
                bin_high=round(hi, 2),
                count=len(idxs),
                mean_predicted=round(mean_p, 4),
                observed_rate=round(obs, 4),
            )
        )
    return ece, bins


def evaluate_predictions(y_true: list[int], y_prob: list[float], *, threshold: float = 0.5) -> dict[str, Any]:
    tp = sum(1 for yt, yp in zip(y_true, y_prob) if yt == 1 and yp >= threshold)
    fp = sum(1 for yt, yp in zip(y_true, y_prob) if yt == 0 and yp >= threshold)
    fn = sum(1 for yt, yp in zip(y_true, y_prob) if yt == 1 and yp < threshold)
    tn = sum(1 for yt, yp in zip(y_true, y_prob) if yt == 0 and yp < threshold)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    ece, _ = calibration_summary(y_true, y_prob)
    return {
        "roc_auc": round(roc_auc(y_true, y_prob), 4),
        "pr_auc": round(pr_auc(y_true, y_prob), 4),
        "brier_score": round(brier_score(y_true, y_prob), 4),
        "log_loss": round(log_loss(y_true, y_prob), 4),
        "ece": round(ece, 4),
        "accuracy": round((tp + tn) / len(y_true), 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "threshold": threshold,
    }


def _stratified_split(y: list[int], *, test_ratio: float = 0.2, seed: int = 42) -> tuple[list[int], list[int]]:
    rng = random.Random(seed)
    pos = [i for i, v in enumerate(y) if v == 1]
    neg = [i for i, v in enumerate(y) if v == 0]
    rng.shuffle(pos)
    rng.shuffle(neg)
    pos_cut = max(1, int(len(pos) * test_ratio))
    neg_cut = max(1, int(len(neg) * test_ratio))
    test_idx = sorted(pos[:pos_cut] + neg[:neg_cut])
    train_idx = sorted(pos[pos_cut:] + neg[neg_cut:])
    return train_idx, test_idx


def _stratified_folds(y: list[int], *, k: int = 5, seed: int = 42) -> list[list[int]]:
    rng = random.Random(seed)
    pos = [i for i, v in enumerate(y) if v == 1]
    neg = [i for i, v in enumerate(y) if v == 0]
    rng.shuffle(pos)
    rng.shuffle(neg)
    folds: list[list[int]] = [[] for _ in range(k)]
    for idx, item in enumerate(pos):
        folds[idx % k].append(item)
    for idx, item in enumerate(neg):
        folds[idx % k].append(item)
    return [sorted(f) for f in folds]


def generate_synthetic_outcomes(n_samples: int = 1200, *, seed: int = 42) -> list[dict[str, Any]]:
    """Generate labeled synthetic K-12 signal -> qualified-pipeline outcome records."""
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    for idx in range(n_samples):
        roll = rng.random()
        if roll < 0.50:
            core, adj, off_target = 1.0, 0.0, 0.0
        elif roll < 0.72:
            core, adj, off_target = 0.0, 1.0, 0.0
        else:
            core, adj, off_target = 0.0, 0.0, 1.0

        d_roll = rng.random()
        if d_roll < 0.25:
            near, mid, missing = 1.0, 0.0, 0.0
        elif d_roll < 0.55:
            near, mid, missing = 0.0, 1.0, 0.0
        elif d_roll < 0.78:
            near, mid, missing = 0.0, 0.0, 0.0
        else:
            near, mid, missing = 0.0, 0.0, 1.0

        log_val = round(rng.uniform(4.4, 6.7), 4) if rng.random() < 0.80 else 5.0
        log_enr = round(rng.uniform(3.0, 4.9), 4) if rng.random() < 0.85 else 3.8
        in_crm = 1.0 if rng.random() < 0.45 else 0.0
        funded = 1.0 if rng.random() < 0.50 else 0.0

        feats = {
            "core_category_fit": core,
            "adjacent_category_fit": adj,
            "off_target_category": off_target,
            "urgency_near_term": near,
            "urgency_mid_term": mid,
            "deadline_missing": missing,
            "log_estimated_value": log_val,
            "log_enrollment": log_enr,
            "in_crm": in_crm,
            "has_funding_source": funded,
        }
        z = _SYNTHETIC_TRUE_INTERCEPT + sum(_SYNTHETIC_TRUE_WEIGHTS[k] * feats[k] for k in FEATURE_NAMES)
        # Small unobserved market noise (rep timing, incumbent lock-in)
        z += rng.gauss(0.0, 0.45)
        label = 1 if rng.random() < _sigmoid(z) else 0
        records.append({
            "outcome_id": f"SYN-OUT-{idx + 1:04d}",
            "data_provenance": "synthetic",
            "features": feats,
            "qualified_pipeline": label,
        })
    return records


def train_and_evaluate(
    records: list[dict[str, Any]], *, l2_lambda: float = 1.5, seed: int = 42
) -> ModelArtifact:
    """Train, cross-validate, and evaluate the signal conversion model."""
    X = [[float(r["features"][name]) for name in FEATURE_NAMES] for r in records]
    y = [int(r["qualified_pipeline"]) for r in records]

    # 5-fold stratified CV on full dataset
    folds = _stratified_folds(y, k=5, seed=seed)
    cv_aucs: list[float] = []
    cv_briers: list[float] = []
    cv_pr_aucs: list[float] = []
    for f_idx in range(len(folds)):
        val_set = set(folds[f_idx])
        tr_X = [X[i] for i in range(len(X)) if i not in val_set]
        tr_y = [y[i] for i in range(len(y)) if i not in val_set]
        va_X = [X[i] for i in range(len(X)) if i in val_set]
        va_y = [y[i] for i in range(len(y)) if i in val_set]
        m, s = _compute_standardization(tr_X)
        w, b = fit_logistic_irls(_standardize(tr_X, m, s), tr_y, l2_lambda=l2_lambda)
        vp = predict_proba_batch(va_X, m, s, w, b)
        cv_aucs.append(roc_auc(va_y, vp))
        cv_pr_aucs.append(pr_auc(va_y, vp))
        cv_briers.append(brier_score(va_y, vp))

    # Stratified 80/20 holdout evaluation
    train_idx, test_idx = _stratified_split(y, test_ratio=0.2, seed=seed)
    X_train = [X[i] for i in train_idx]
    y_train = [y[i] for i in train_idx]
    X_test = [X[i] for i in test_idx]
    y_test = [y[i] for i in test_idx]

    means, stds = _compute_standardization(X_train)
    weights, intercept = fit_logistic_irls(_standardize(X_train, means, stds), y_train, l2_lambda=l2_lambda)
    test_probs = predict_proba_batch(X_test, means, stds, weights, intercept)
    holdout_metrics = evaluate_predictions(y_test, test_probs)
    _, bins = calibration_summary(y_test, test_probs)

    train_prior = sum(y_train) / len(y_train)
    baseline_probs = [train_prior] * len(y_test)
    baseline_metrics = {
        "roc_auc": 0.5,
        "brier_score": round(brier_score(y_test, baseline_probs), 4),
        "log_loss": round(log_loss(y_test, baseline_probs), 4),
        "base_rate": round(train_prior, 4),
    }

    return ModelArtifact(
        model_version=MODEL_VERSION,
        algorithm="l2_logistic_regression_irls",
        data_provenance="synthetic",
        feature_names=list(FEATURE_NAMES),
        means=[round(m, 6) for m in means],
        stds=[round(s, 6) for s in stds],
        weights=[round(w, 6) for w in weights],
        intercept=round(intercept, 6),
        l2_lambda=l2_lambda,
        base_rate=round(train_prior, 6),
        train_size=len(train_idx),
        test_size=len(test_idx),
        holdout_metrics=holdout_metrics,
        cv_metrics={
            "folds": 5,
            "roc_auc_mean": round(sum(cv_aucs) / len(cv_aucs), 4),
            "pr_auc_mean": round(sum(cv_pr_aucs) / len(cv_pr_aucs), 4),
            "brier_score_mean": round(sum(cv_briers) / len(cv_briers), 4),
        },
        baseline_metrics=baseline_metrics,
        calibration_bins=bins,
        coefficients_by_feature={
            name: round(w, 4) for name, w in zip(FEATURE_NAMES, weights)
        },
    )


@lru_cache
def load_model_artifact(path: str | None = None) -> ModelArtifact:
    target = Path(path) if path else DEFAULT_MODEL_PATH
    return ModelArtifact.model_validate_json(target.read_text(encoding="utf-8"))


def _suggested_action_from_prediction(prob: float, features: dict[str, float]) -> str:
    if features["off_target_category"] >= 1.0:
        return "Deprioritize — signal falls outside our core K-12 offering (keep cold / no rep task)."
    if prob >= 0.70:
        return "Prioritize next-day AE outreach — stage HubSpot note and HIGH-priority task for approval."
    if prob >= 0.40:
        return "Queue warm follow-up — stage account context and verify buying committee before outreach."
    return "Monitor only — log context without creating an immediate sales task."


def explain_prediction(
    data: PredictionInput,
    *,
    today: date,
    artifact: ModelArtifact | None = None,
) -> SignalPrediction:
    """Predict qualification probability with exact additive feature attributions."""
    model = artifact or load_model_artifact()
    feats = extract_features(data, today=today)

    raw_contribs: list[tuple[str, float, float, float, float]] = []
    logit_val = model.intercept
    for name, mean, std, weight in zip(model.feature_names, model.means, model.stds, model.weights):
        raw_v = feats[name]
        std_v = (raw_v - mean) / std
        phi = weight * std_v
        logit_val += phi
        raw_contribs.append((name, raw_v, std_v, weight, phi))

    prob = _sigmoid(logit_val)
    # Allocate total percentage-point delta from the exact mean-feature baseline sigmoid(intercept)
    # proportionally to each feature's log-odds contribution so contributions sum exactly to
    # (probability - baseline_probability) * 100 (zero Jensen gap).
    base_prob = _sigmoid(model.intercept)
    total_logit_delta = logit_val - model.intercept
    total_pp_delta = (prob - base_prob) * 100.0
    scale = (total_pp_delta / total_logit_delta) if abs(total_logit_delta) > 1e-9 else 0.0

    contributions: list[FeatureContribution] = []
    for name, raw_v, std_v, weight, phi in raw_contribs:
        pp = phi * scale
        direction = "positive" if phi > 0.02 else "negative" if phi < -0.02 else "neutral"
        contributions.append(
            FeatureContribution(
                feature=name,
                label=FEATURE_LABELS[name],
                raw_value=round(raw_v, 4),
                standardized_value=round(std_v, 4),
                weight=round(weight, 4),
                log_odds_contribution=round(phi, 6),
                pp_impact=round(pp, 2),
                direction=direction,
            )
        )

    contributions.sort(key=lambda c: abs(c.pp_impact), reverse=True)
    top_pos = [
        f"{c.label} ({c.pp_impact:+.1f} pp)"
        for c in contributions
        if c.pp_impact > 0.5
    ][:3]
    top_neg = [
        f"{c.label} ({c.pp_impact:+.1f} pp)"
        for c in contributions
        if c.pp_impact < -0.5
    ][:3]

    dist_from_half = abs(prob - 0.5)
    confidence = "high" if dist_from_half >= 0.30 else "medium" if dist_from_half >= 0.15 else "low"
    action = _suggested_action_from_prediction(prob, feats)

    parts = [
        f"Predicted qualified-pipeline probability: {prob:.0%} (base rate {model.base_rate:.0%}, {confidence} confidence).",
        action,
    ]
    if top_pos:
        parts.append("Top drivers lifting score: " + "; ".join(top_pos) + ".")
    if top_neg:
        parts.append("Top headwinds lowering score: " + "; ".join(top_neg) + ".")

    return SignalPrediction(
        model_version=model.model_version,
        data_provenance=model.data_provenance,
        probability=round(prob, 4),
        base_rate=round(model.base_rate, 4),
        baseline_probability=round(base_prob, 4),
        logit=round(logit_val, 6),
        intercept=round(model.intercept, 6),
        predicted_label=1 if prob >= 0.5 else 0,
        confidence_band=confidence,
        suggested_action=action,
        seller_summary=" ".join(parts),
        contributions=contributions,
        top_positive_drivers=top_pos,
        top_negative_drivers=top_neg,
    )


def save_json(payload: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
