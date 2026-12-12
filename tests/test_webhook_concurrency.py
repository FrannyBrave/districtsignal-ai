"""Concurrency, idempotency, WAL, and load-gate regression tests for POST /webhooks/signals."""

from __future__ import annotations

import asyncio

from scripts.load_test_webhooks import check_load_gates, run_load_test


def test_concurrent_duplicate_webhook_burst_is_atomic_and_zero_5xx() -> None:
    """Simultaneous duplicate event_ids must produce 1 stored signal/event and 0 server errors."""
    report = asyncio.run(
        run_load_test(
            total_requests=60,
            concurrency=20,
            duplicate_ratio=0.50,
            invalid_sig_ratio=0.10,
            in_process=True,
        )
    )
    failures = check_load_gates(report, max_p95_ms=500.0)
    assert failures == [], f"Concurrency gate failures: {failures}"
    assert report["results"]["server_5xx_errors"] == 0
    assert report["results"]["duplicate_replayed_responses"] > 0
    assert report["db_integrity"]["idempotency_exact_match"] is True


def test_webhook_load_benchmark_meets_throughput_and_auth_gates() -> None:
    """Standard 120-request concurrent burst meets latency, auth rejection, and DB integrity gates."""
    report = asyncio.run(
        run_load_test(
            total_requests=120,
            concurrency=25,
            duplicate_ratio=0.25,
            invalid_sig_ratio=0.10,
            in_process=True,
        )
    )
    failures = check_load_gates(report, max_p95_ms=500.0)
    assert failures == [], f"Load benchmark failures: {failures}"
    assert report["results"]["status_counts"].get("401") == 12
    assert report["results"]["throughput_rps"] > 10.0
