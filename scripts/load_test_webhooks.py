"""Concurrent HMAC-SHA256 webhook load, throughput, latency, and idempotency benchmark.

Exercises POST /webhooks/signals under concurrent bursts containing:
- Unique signed webhook events (new districts/signals)
- Deliberate concurrent duplicate event_id bursts (to prove atomic idempotency under race conditions)
- Invalid HMAC signature probes (to prove auth rejection holds under concurrent load)

Supports both:
- `--in-process`: runs against an isolated temporary SQLite DB via FastAPI ASGI transport (ideal for CI).
- `--base-url http://127.0.0.1:8010`: runs against a live Uvicorn / Docker server over HTTP.

Usage:
    python scripts/load_test_webhooks.py --in-process --total-requests 200 --concurrency 25 --write-report --check-gates
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api.security import sign  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.district_service import DistrictService  # noqa: E402
from app.storage.db import connect, init_db  # noqa: E402

DEFAULT_REPORT_PATH = ROOT / "docs" / "benchmarks" / "webhook_load_test.json"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def _build_webhook_payload(event_idx: int, event_id: str) -> bytes:
    payload = {
        "event_id": event_id,
        "source": "load-test-n8n",
        "data_provenance": "synthetic",
        "document": {
            "doc_id": f"LOAD-DOC-{event_idx:04d}",
            "doc_type": "rfp",
            "title": f"Synthetic K-12 Instructional Platform RFP #{event_idx}",
            "source_url": f"https://example.edu/rfp/{event_idx}",
            "published_date": "2026-12-01",
        },
        "signals": [
            {
                "signal_type": "rfp",
                "district_name": "Cedar Falls School District",
                "district_state": "Oregon",
                "summary": f"District issued RFP #{event_idx} for K-8 math intervention and assessment platform.",
                "reference_id": f"RFP-2026-{event_idx:04d}",
                "product_categories": ["math_curriculum", "intervention", "assessment"],
                "estimated_value_usd": 125000 + (event_idx % 5) * 10000,
                "deadline": "2027-02-15",
                "funding_source": "Title I",
                "evidence": f"Cedar Falls School District invites proposals under RFP-2026-{event_idx:04d} for K-8 math intervention.",
            }
        ],
    }
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def build_request_plan(
    *,
    total_requests: int,
    duplicate_ratio: float,
    invalid_sig_ratio: float,
) -> list[dict[str, Any]]:
    """Build a deterministic mix of unique, concurrent-duplicate, and invalid-signature requests."""
    num_invalid = int(round(total_requests * invalid_sig_ratio))
    num_dups = int(round(total_requests * duplicate_ratio))
    num_unique = max(1, total_requests - num_invalid - num_dups)

    plan: list[dict[str, Any]] = []
    # Interleave unique events and their immediate concurrent duplicates to maximize race pressure
    dup_budget = num_dups
    for i in range(num_unique):
        eid = f"evt-load-unique-{i:04d}"
        plan.append({"kind": "unique", "idx": i, "event_id": eid, "valid_sig": True})
        if dup_budget > 0:
            # Attach 1-2 concurrent duplicates right next to the original event
            copies = min(dup_budget, 2 if (i % 3 == 0) else 1)
            for _ in range(copies):
                plan.append({"kind": "duplicate", "idx": i, "event_id": eid, "valid_sig": True})
            dup_budget -= copies

    while dup_budget > 0:
        plan.append({"kind": "duplicate", "idx": 0, "event_id": "evt-load-unique-0000", "valid_sig": True})
        dup_budget -= 1

    for j in range(num_invalid):
        plan.append(
            {
                "kind": "invalid_sig",
                "idx": num_unique + j,
                "event_id": f"evt-load-bad-{j:04d}",
                "valid_sig": False,
            }
        )

    return plan[:total_requests]


async def run_load_test(
    *,
    total_requests: int = 200,
    concurrency: int = 25,
    duplicate_ratio: float = 0.25,
    invalid_sig_ratio: float = 0.10,
    in_process: bool = True,
    base_url: str = "http://127.0.0.1:8010",
    webhook_secret: str = "load-test-hmac-secret-32chars-ok",
) -> dict[str, Any]:
    """Execute the concurrent webhook load test and verify DB idempotency integrity."""
    plan = build_request_plan(
        total_requests=total_requests,
        duplicate_ratio=duplicate_ratio,
        invalid_sig_ratio=invalid_sig_ratio,
    )
    expected_unique_events = len({item["event_id"] for item in plan if item["valid_sig"]})
    expected_invalid = sum(1 for item in plan if not item["valid_sig"])

    sem = asyncio.Semaphore(concurrency)
    latencies_ms: list[float] = []
    status_counts: Counter[int] = Counter()
    duplicate_flags = 0
    created_flags = 0
    errors: list[str] = []

    async def _send_one(client: httpx.AsyncClient, item: dict[str, Any]) -> None:
        nonlocal duplicate_flags, created_flags
        body = _build_webhook_payload(item["idx"], item["event_id"])
        ts = str(int(time.time()))
        sig = sign(webhook_secret if item["valid_sig"] else "wrong-secret", ts, body)
        headers = {
            "Content-Type": "application/json",
            "X-DistrictSignal-Timestamp": ts,
            "X-DistrictSignal-Signature": sig,
        }
        async with sem:
            t0 = time.perf_counter()
            try:
                resp = await client.post("/webhooks/signals", content=body, headers=headers)
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
                return
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(elapsed_ms)
            status_counts[resp.status_code] += 1
            if resp.status_code == 200:
                data = resp.json()
                if data.get("duplicate_event") is True:
                    duplicate_flags += 1
                else:
                    created_flags += 1

    db_verified: dict[str, Any] | None = None

    if in_process:
        with tempfile.TemporaryDirectory() as td:
            db_path = str(Path(td) / "load_test.db")
            prev_env = {k: os.environ.get(k) for k in ("DATABASE_PATH", "WEBHOOK_SECRET", "DEMO_MODE")}
            try:
                os.environ["DATABASE_PATH"] = db_path
                os.environ["WEBHOOK_SECRET"] = webhook_secret
                os.environ["DEMO_MODE"] = "false"
                get_settings.cache_clear()

                conn = connect(db_path)
                init_db(conn)
                DistrictService(conn).ingest_file(str(ROOT / "data" / "synthetic" / "districts.json"))
                conn.close()

                app = create_app()
                transport = httpx.ASGITransport(app=app)
                t_start = time.perf_counter()
                async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                    await asyncio.gather(*(_send_one(client, item) for item in plan))
                total_seconds = time.perf_counter() - t_start

                verify_conn = connect(db_path)
                stored_events = verify_conn.execute("SELECT COUNT(*) FROM webhook_events").fetchone()[0]
                stored_docs = verify_conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                stored_signals = verify_conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
                verify_conn.close()
                db_verified = {
                    "expected_unique_events": expected_unique_events,
                    "stored_webhook_events": stored_events,
                    "stored_documents": stored_docs,
                    "stored_signals": stored_signals,
                    "idempotency_exact_match": (
                        stored_events == expected_unique_events
                        and stored_docs == expected_unique_events
                        and stored_signals == expected_unique_events
                        and created_flags == expected_unique_events
                    ),
                }
            finally:
                for k, v in prev_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                get_settings.cache_clear()
    else:
        t_start = time.perf_counter()
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
            await asyncio.gather(*(_send_one(client, item) for item in plan))
        total_seconds = time.perf_counter() - t_start

    completed = sum(status_counts.values())
    server_errors = sum(count for code, count in status_counts.items() if code >= 500)
    throughput_rps = round(completed / total_seconds, 2) if total_seconds > 0 else 0.0

    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "target": "in-process ASGI (FastAPI + SQLite WAL)" if in_process else base_url,
        "config": {
            "total_requests": len(plan),
            "concurrency": concurrency,
            "duplicate_ratio": duplicate_ratio,
            "invalid_sig_ratio": invalid_sig_ratio,
            "expected_unique_events": expected_unique_events,
            "expected_invalid_signatures": expected_invalid,
        },
        "results": {
            "completed_requests": completed,
            "transport_errors": len(errors),
            "server_5xx_errors": server_errors,
            "status_counts": {str(k): v for k, v in sorted(status_counts.items())},
            "unique_created_responses": created_flags,
            "duplicate_replayed_responses": duplicate_flags,
            "elapsed_seconds": round(total_seconds, 3),
            "throughput_rps": throughput_rps,
            "latency_ms": {
                "avg": round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0,
                "p50": round(_percentile(latencies_ms, 50.0), 2),
                "p95": round(_percentile(latencies_ms, 95.0), 2),
                "p99": round(_percentile(latencies_ms, 99.0), 2),
                "max": round(max(latencies_ms), 2) if latencies_ms else 0.0,
            },
        },
        "db_integrity": db_verified,
    }


def check_load_gates(report: dict[str, Any], *, max_p95_ms: float = 250.0) -> list[str]:
    """Enforce CI load, latency, auth, and race-condition idempotency gates."""
    failures: list[str] = []
    res = report["results"]
    cfg = report["config"]

    if res["transport_errors"] != 0:
        failures.append(f"Transport errors: {res['transport_errors']} != 0")
    if res["server_5xx_errors"] != 0:
        failures.append(f"Server 5xx errors: {res['server_5xx_errors']} != 0")
    if res["completed_requests"] != cfg["total_requests"]:
        failures.append(f"Completed {res['completed_requests']} != planned {cfg['total_requests']}")
    if res["status_counts"].get("401", 0) != cfg["expected_invalid_signatures"]:
        failures.append(
            f"Expected {cfg['expected_invalid_signatures']} HTTP 401 rejections, got {res['status_counts'].get('401', 0)}"
        )
    if res["latency_ms"]["p95"] > max_p95_ms:
        failures.append(f"p95 latency {res['latency_ms']['p95']}ms > {max_p95_ms}ms gate")

    db = report.get("db_integrity")
    if db is not None and not db["idempotency_exact_match"]:
        failures.append(f"DB idempotency mismatch under concurrent bursts: {db}")

    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DistrictSignal concurrent HMAC webhook load test.")
    parser.add_argument("--total-requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=25)
    parser.add_argument("--duplicate-ratio", type=float, default=0.25)
    parser.add_argument("--invalid-sig-ratio", type=float, default=0.10)
    parser.add_argument("--in-process", action="store_true", help="Run against isolated in-process FastAPI ASGI app")
    parser.add_argument("--base-url", default="http://127.0.0.1:8010")
    parser.add_argument("--webhook-secret", default="load-test-hmac-secret-32chars-ok")
    parser.add_argument("--max-p95-ms", type=float, default=250.0)
    parser.add_argument("--write-report", action="store_true")
    parser.add_argument("--check-gates", action="store_true")
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT_PATH)
    args = parser.parse_args()

    report = asyncio.run(
        run_load_test(
            total_requests=args.total_requests,
            concurrency=args.concurrency,
            duplicate_ratio=args.duplicate_ratio,
            invalid_sig_ratio=args.invalid_sig_ratio,
            in_process=args.in_process,
            base_url=args.base_url,
            webhook_secret=args.webhook_secret,
        )
    )

    res = report["results"]
    lat = res["latency_ms"]
    print(
        f"DistrictSignal Webhook Load Test | target={report['target']} | "
        f"n={res['completed_requests']} | concurrency={args.concurrency}"
    )
    print(
        f"  Throughput: {res['throughput_rps']} req/s ({res['elapsed_seconds']}s) | "
        f"Statuses: {res['status_counts']}"
    )
    print(
        f"  Latency (ms): avg={lat['avg']} | p50={lat['p50']} | p95={lat['p95']} | p99={lat['p99']} | max={lat['max']}"
    )
    print(
        f"  Idempotency: created={res['unique_created_responses']}, "
        f"replayed={res['duplicate_replayed_responses']}, db={report['db_integrity']}"
    )

    if args.write_report:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote load test report to {args.output}")

    if args.check_gates:
        failures = check_load_gates(report, max_p95_ms=args.max_p95_ms)
        if failures:
            print("WEBHOOK LOAD GATES FAILED:", file=sys.stderr)
            for msg in failures:
                print(f"  - {msg}", file=sys.stderr)
            return 1
        print("All webhook load & concurrency gates PASSED.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
