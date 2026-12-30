"""SQL for each table. Services call these; routes never touch SQL."""

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ---------- districts ----------


def upsert_district(conn: sqlite3.Connection, d: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO districts (id, name, normalized_name, domain, city, state, enrollment, schools,
                               data_provenance, updated_at)
        VALUES (:id, :name, :normalized_name, :domain, :city, :state, :enrollment, :schools,
                :data_provenance, :updated_at)
        ON CONFLICT(id) DO UPDATE SET
            name = excluded.name, normalized_name = excluded.normalized_name,
            domain = COALESCE(excluded.domain, districts.domain),
            city = COALESCE(excluded.city, districts.city), state = excluded.state,
            enrollment = COALESCE(excluded.enrollment, districts.enrollment),
            schools = COALESCE(excluded.schools, districts.schools),
            data_provenance = excluded.data_provenance, updated_at = excluded.updated_at
        """,
        {**d, "updated_at": utcnow()},
    )


def list_districts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM districts ORDER BY name").fetchall()


def get_district(conn: sqlite3.Connection, district_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM districts WHERE id = ?", (district_id,)).fetchone()


def set_hubspot_match(
    conn: sqlite3.Connection, district_id: str, company_id: str | None, method: str | None
) -> None:
    conn.execute(
        "UPDATE districts SET hubspot_company_id = ?, hubspot_match_method = ?, updated_at = ? WHERE id = ?",
        (company_id, method, utcnow(), district_id),
    )


def set_hubspot_owner(conn: sqlite3.Connection, district_id: str, owner_id: str | None) -> None:
    conn.execute("UPDATE districts SET hubspot_owner_id = ? WHERE id = ?", (owner_id, district_id))


# ---------- documents ----------


def get_document_by_hash(conn: sqlite3.Connection, content_hash: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM documents WHERE content_hash = ? AND status = 'processed' LIMIT 1", (content_hash,)).fetchone()


def get_document(conn: sqlite3.Connection, doc_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()


def insert_document(conn: sqlite3.Connection, doc: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO documents (id, content_hash, doc_type, title, source_url, published_date,
                               data_provenance, status, duplicate_of, model, input_tokens, output_tokens,
                               cost_usd, latency_ms, processed_at)
        VALUES (:id, :content_hash, :doc_type, :title, :source_url, :published_date,
                :data_provenance, :status, :duplicate_of, :model, :input_tokens, :output_tokens,
                :cost_usd, :latency_ms, :processed_at)
        """,
        {"duplicate_of": None, "model": None, "input_tokens": None, "output_tokens": None,
         "cost_usd": None, "latency_ms": None, **doc, "processed_at": utcnow()},
    )


# ---------- signals and scores ----------


def find_signal_by_fingerprint(conn: sqlite3.Connection, fingerprint: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM signals WHERE fingerprint = ? AND is_duplicate = 0 ORDER BY id LIMIT 1",
        (fingerprint,),
    ).fetchone()


def insert_signal(conn: sqlite3.Connection, s: dict[str, Any]) -> int:
    cur = conn.execute(
        """
        INSERT INTO signals (fingerprint, document_id, district_id, district_match_method, signal_type,
                             summary, reference_id, product_categories, estimated_value_usd, deadline,
                             funding_source, evidence, extracted_json, is_duplicate, duplicate_of, created_at)
        VALUES (:fingerprint, :document_id, :district_id, :district_match_method, :signal_type,
                :summary, :reference_id, :product_categories, :estimated_value_usd, :deadline,
                :funding_source, :evidence, :extracted_json, :is_duplicate, :duplicate_of, :created_at)
        """,
        {**s, "created_at": utcnow()},
    )
    return int(cur.lastrowid)


def insert_score(conn: sqlite3.Connection, signal_id: int, score: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO signal_scores
            (signal_id, relevance, urgency, opportunity_fit, total, tier, explanation, scored_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            signal_id, score["relevance"], score["urgency"], score["opportunity_fit"],
            score["total"], score["tier"], json.dumps(score["explanation"]), utcnow(),
        ),
    )


_TIER_ORDER = "CASE sc.tier WHEN 'hot' THEN 0 WHEN 'warm' THEN 1 WHEN 'cold' THEN 2 ELSE 3 END"

_SIGNAL_SELECT = """
    SELECT s.*, d.name AS district_name, d.enrollment AS district_enrollment,
           d.hubspot_company_id AS district_hubspot_company_id,
           sc.relevance, sc.urgency, sc.opportunity_fit,
           sc.total, sc.tier, sc.explanation, doc.data_provenance
    FROM signals s
    JOIN documents doc ON doc.id = s.document_id
    LEFT JOIN districts d ON d.id = s.district_id
    LEFT JOIN signal_scores sc ON sc.signal_id = s.id
"""


def list_signals(
    conn: sqlite3.Connection,
    *,
    district_id: str | None = None,
    min_score: int | None = None,
    include_duplicates: bool = False,
) -> list[sqlite3.Row]:
    clauses, params = [], []
    if district_id:
        clauses.append("s.district_id = ?")
        params.append(district_id)
    if min_score is not None:
        clauses.append("sc.total >= ?")
        params.append(min_score)
    if not include_duplicates:
        clauses.append("s.is_duplicate = 0")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(f"{_SIGNAL_SELECT} {where} ORDER BY {_TIER_ORDER}, sc.total DESC, s.id", params).fetchall()


def get_signal(conn: sqlite3.Connection, signal_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SIGNAL_SELECT} WHERE s.id = ?", (signal_id,)).fetchone()


def list_scorable_signals(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT s.id, s.product_categories, s.deadline, s.estimated_value_usd,
               d.enrollment, d.hubspot_company_id
        FROM signals s LEFT JOIN districts d ON d.id = s.district_id
        WHERE s.is_duplicate = 0
        """
    ).fetchall()


# ---------- CRM actions ----------


def insert_crm_action(conn: sqlite3.Connection, a: dict[str, Any]) -> int | None:
    """Returns the new id, or None if an action with the same dedupe_key already exists."""
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO crm_actions (dedupe_key, action_type, district_id, signal_id, hubspot_company_id,
                                           depends_on, payload, route, routing_reason, status, created_at)
        VALUES (:dedupe_key, :action_type, :district_id, :signal_id, :hubspot_company_id,
                :depends_on, :payload, :route, :routing_reason, 'pending_approval', :created_at)
        """,
        {"signal_id": None, "hubspot_company_id": None, "depends_on": None, **a, "created_at": utcnow()},
    )
    return int(cur.lastrowid) if cur.rowcount else None


def get_crm_action_by_key(conn: sqlite3.Connection, dedupe_key: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM crm_actions WHERE dedupe_key = ?", (dedupe_key,)).fetchone()


def get_crm_action(conn: sqlite3.Connection, action_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM crm_actions WHERE id = ?", (action_id,)).fetchone()


def list_crm_actions(conn: sqlite3.Connection, status: str | None = None) -> list[sqlite3.Row]:
    if status:
        return conn.execute("SELECT * FROM crm_actions WHERE status = ? ORDER BY id", (status,)).fetchall()
    return conn.execute("SELECT * FROM crm_actions ORDER BY id").fetchall()


def review_crm_action(conn: sqlite3.Connection, action_id: int, *, status: str, by: str, note: str | None) -> bool:
    cur = conn.execute(
        """UPDATE crm_actions SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ?
           WHERE id = ? AND status = 'pending_approval'""",
        (status, by, utcnow(), note, action_id),
    )
    return cur.rowcount == 1


def record_crm_attempt(
    conn: sqlite3.Connection, action_id: int, *, status: str, error: str | None = None,
    object_id: str | None = None, company_id: str | None = None,
) -> None:
    conn.execute(
        """UPDATE crm_actions SET status = ?, attempts = attempts + 1, last_error = ?,
               hubspot_object_id = COALESCE(?, hubspot_object_id),
               hubspot_company_id = COALESCE(?, hubspot_company_id), executed_at = ?
           WHERE id = ?""",
        (status, error, object_id, company_id, utcnow(), action_id),
    )


# ---------- webhook events ----------


def get_webhook_event(conn: sqlite3.Connection, event_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM webhook_events WHERE event_id = ?", (event_id,)).fetchone()


def insert_webhook_event(conn: sqlite3.Connection, event_id: str, source: str, result: dict) -> None:
    conn.execute(
        "INSERT INTO webhook_events (event_id, source, received_at, result) VALUES (?, ?, ?, ?)",
        (event_id, source, utcnow(), json.dumps(result)),
    )


# ---------- runs (execution history) ----------


def start_run(conn: sqlite3.Connection, run_type: str) -> int:
    cur = conn.execute(
        "INSERT INTO runs (run_type, status, started_at) VALUES (?, 'running', ?)", (run_type, utcnow())
    )
    conn.commit()
    return int(cur.lastrowid)


def finish_run(
    conn: sqlite3.Connection, run_id: int, *, status: str, stats: dict | None = None, error: str | None = None
) -> None:
    conn.execute(
        "UPDATE runs SET status = ?, finished_at = ?, stats = ?, error = ? WHERE id = ?",
        (status, utcnow(), json.dumps(stats) if stats is not None else None, error, run_id),
    )
    conn.commit()


def list_runs(conn: sqlite3.Connection, limit: int = 50) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


# ---------- api calls (monitoring) ----------


def insert_api_call(conn: sqlite3.Connection, call: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO api_calls (service, method, path, status_code, latency_ms, attempt, error, created_at) "
        "VALUES (:service, :method, :path, :status_code, :latency_ms, :attempt, :error, :created_at)",
        {**call, "created_at": call.get("created_at") or utcnow()},
    )
    conn.commit()
