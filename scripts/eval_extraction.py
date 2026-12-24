"""Offline evaluation for recorded Claude extractions against ground truth and source quotes.

Verifies two properties without making any network calls:
1. Structured-field accuracy against evals/ground_truth.json (signal type, district, state,
   reference ID, product categories, dollar value, deadline, funding source, and duplicate flag).
2. Verbatim quote grounding: every extracted `evidence` quote must appear verbatim inside the
   corresponding source document text in data/synthetic/documents.json.

Run:
    python scripts/eval_extraction.py --check-gates
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.normalization import normalize_state  # noqa: E402


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def load_recorded_signals(snapshot_path: Path) -> list[dict[str, Any]]:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(snapshot_path.read_text(encoding="utf-8"))
    rows = conn.execute(
        """
        SELECT s.id, s.document_id, s.signal_type, s.reference_id, s.product_categories,
               s.estimated_value_usd, s.deadline, s.funding_source, s.evidence,
               s.extracted_json, s.is_duplicate
        FROM signals s
        JOIN documents d ON d.id = s.document_id
        WHERE d.model IS NOT NULL
        ORDER BY s.id
        """
    ).fetchall()
    conn.close()
    results: list[dict[str, Any]] = []
    for r in rows:
        extracted = json.loads(r["extracted_json"])
        results.append(
            {
                "id": r["id"],
                "document_id": r["document_id"],
                "signal_type": r["signal_type"],
                "district_name": extracted.get("district_name"),
                "district_state": normalize_state(extracted.get("district_state")),
                "reference_id": r["reference_id"],
                "product_categories": json.loads(r["product_categories"]),
                "estimated_value_usd": r["estimated_value_usd"],
                "deadline": r["deadline"],
                "funding_source": r["funding_source"],
                "evidence": r["evidence"],
                "is_duplicate": bool(r["is_duplicate"]),
            }
        )
    return results


def evaluate_extraction(
    *,
    ground_truth_path: Path = ROOT / "evals/ground_truth.json",
    documents_path: Path = ROOT / "data/synthetic/documents.json",
    snapshot_path: Path = ROOT / "data/demo/demo_snapshot.sql",
) -> dict[str, Any]:
    gt = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    docs = {
        d["doc_id"]: d["text"]
        for d in json.loads(documents_path.read_text(encoding="utf-8"))["documents"]
    }
    actuals = load_recorded_signals(snapshot_path)

    expected_list = gt["expected_signals"]
    actual_by_key = {(a["document_id"], a["signal_type"]): a for a in actuals}

    fields_checked = 0
    fields_passed = 0
    quotes_checked = 0
    quotes_grounded = 0
    failures: list[str] = []

    for exp in expected_list:
        key = (exp["document_id"], exp["signal_type"])
        act = actual_by_key.get(key)
        if act is None:
            failures.append(f"Missing expected signal for {key}")
            fields_checked += 9
            quotes_checked += 1
            continue

        checks: list[tuple[str, bool]] = [
            ("signal_type", act["signal_type"] == exp["signal_type"]),
            ("district_name", act["district_name"] == exp["district_name"]),
            ("district_state", act["district_state"] == exp["district_state"]),
            (
                "reference_id",
                (act["reference_id"] is None)
                if exp["reference_id_contains"] is None
                else (act["reference_id"] is not None and exp["reference_id_contains"] in act["reference_id"]),
            ),
            ("product_categories", set(act["product_categories"]) == set(exp["product_categories"])),
            ("estimated_value_usd", act["estimated_value_usd"] == exp["estimated_value_usd"]),
            ("deadline", act["deadline"] == exp["deadline"]),
            ("funding_source", act["funding_source"] == exp["funding_source"]),
            ("is_duplicate", act["is_duplicate"] == exp["expect_duplicate"]),
        ]
        for field_name, ok in checks:
            fields_checked += 1
            if ok:
                fields_passed += 1
            else:
                failures.append(f"{key}.{field_name} mismatch: expected={exp!r} actual={act.get(field_name)!r}")

        # Verbatim evidence-quote containment check against source document text
        quotes_checked += 1
        source_text = docs.get(exp["document_id"], "")
        quote = (act["evidence"] or "").strip()
        if quote and _normalize_whitespace(quote) in _normalize_whitespace(source_text):
            quotes_grounded += 1
        else:
            failures.append(f"{key}.evidence not found verbatim in {exp['document_id']}: {quote!r}")

    return {
        "signals_expected": len(expected_list),
        "signals_recorded": len(actuals),
        "fields_passed": fields_passed,
        "fields_checked": fields_checked,
        "quotes_grounded": quotes_grounded,
        "quotes_checked": quotes_checked,
        "passed": len(failures) == 0 and len(actuals) == len(expected_list),
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify recorded Claude extraction accuracy and quote grounding.")
    parser.add_argument("--check-gates", action="store_true", help="Exit non-zero if any accuracy or quote check fails.")
    args = parser.parse_args()

    report = evaluate_extraction()
    print(json.dumps(report, indent=2))
    if args.check_gates and not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
