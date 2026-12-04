"""Operational view over what the system already records: runs, HubSpot API calls, Claude usage,
webhook deliveries and CRM action outcomes. Read-only."""

import json
import sqlite3
import threading
from collections import deque
from typing import Any

from app.storage import repository as repo


class ApiCallRecorder:
    """Callback for HubSpotClient(on_call=...). Never blocks a CRM call: records are queued and written when
    the database is free (a request may hold a write transaction while it talks to HubSpot). Anything still
    queued is flushed after each request (middleware) and at shutdown."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._queue: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()

    def __call__(self, call: dict[str, Any]) -> None:
        self._queue.append({**call, "created_at": call.get("created_at") or repo.utcnow()})
        self.flush()

    def flush(self) -> None:
        if not self._queue or not self._lock.acquire(blocking=False):
            return
        try:
            conn = sqlite3.connect(self._db_path, timeout=0.05)
            try:
                while self._queue:
                    repo.insert_api_call(conn, self._queue[0])  # commits per row
                    self._queue.popleft()
            except sqlite3.OperationalError:
                pass  # database busy: keep the rest queued for the next flush
            finally:
                conn.close()
        finally:
            self._lock.release()


def api_call_recorder(db_path: str) -> ApiCallRecorder:
    return ApiCallRecorder(db_path)


def _p95(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


def summary(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = lambda sql, *a: [dict(r) for r in conn.execute(sql, a).fetchall()]  # noqa: E731

    calls = rows("SELECT * FROM api_calls ORDER BY id")
    endpoints: dict[tuple[str, str], list[dict]] = {}
    for c in calls:
        endpoints.setdefault((c["method"], c["path"]), []).append(c)
    api = [{
        "method": m, "path": p, "calls": len(cs),
        "errors": sum(1 for c in cs if c["status_code"] is None or c["status_code"] >= 400),
        "retries": sum(1 for c in cs if c["attempt"] > 1),
        "avg_ms": round(sum(c["latency_ms"] or 0 for c in cs) / len(cs)),
        "p95_ms": _p95([c["latency_ms"] for c in cs if c["latency_ms"] is not None]),
    } for (m, p), cs in sorted(endpoints.items(), key=lambda kv: -len(kv[1]))]

    ai_by_model = rows(
        "SELECT model, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
        "ROUND(SUM(cost_usd), 4) AS cost_usd, ROUND(AVG(latency_ms)) AS avg_latency_ms "
        "FROM documents WHERE model IS NOT NULL GROUP BY model")

    webhooks = [{**w, "result": json.loads(w["result"])}
                for w in rows("SELECT * FROM webhook_events ORDER BY received_at DESC LIMIT 50")]
    runs = [{**r, "stats": json.loads(r["stats"]) if r["stats"] else None}
            for r in rows("SELECT * FROM runs ORDER BY id DESC LIMIT 50")]

    failures = (
        [{"kind": "run", "when": r["started_at"], "what": r["run_type"], "detail": r["error"]}
         for r in runs if r["status"] == "failed"]
        + [{"kind": "crm_action", "when": a["executed_at"], "what": f"#{a['id']} {a['action_type']}",
            "detail": a["last_error"]}
           for a in rows("SELECT * FROM crm_actions WHERE last_error IS NOT NULL ORDER BY id DESC")]
        + [{"kind": "api_call", "when": c["created_at"], "what": f"{c['method']} {c['path']}",
            "detail": c["error"] or f"HTTP {c['status_code']}"}
           for c in reversed(calls) if c["status_code"] is None or c["status_code"] >= 400]
    )

    return {
        "crm_actions_by_status": {r["status"]: r["n"] for r in rows(
            "SELECT status, COUNT(*) AS n FROM crm_actions GROUP BY status")},
        "api": {"total_calls": len(calls), "endpoints": api, "recent": list(reversed(calls[-50:]))},
        "ai": {"by_model": ai_by_model,
               "total_cost_usd": round(sum(m["cost_usd"] or 0 for m in ai_by_model), 4),
               "documents_skipped_as_duplicates": conn.execute(
                   "SELECT COUNT(*) FROM documents WHERE status = 'duplicate_content'").fetchone()[0]},
        "webhooks": webhooks,
        "runs": runs,
        "failures": failures,
    }
