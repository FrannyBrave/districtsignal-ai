"""SQLite storage (stdlib sqlite3, no ORM).

One connection per request (sqlite3 connections should not cross threads).
`init_db` is idempotent and runs at startup.
"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS districts (
    id                   TEXT PRIMARY KEY,          -- stable district_id (e.g. NCES LEA ID; SYN-* for synthetic)
    name                 TEXT NOT NULL,
    normalized_name      TEXT NOT NULL,
    domain               TEXT,
    city                 TEXT,
    state                TEXT NOT NULL,             -- 2-letter code
    enrollment           INTEGER,
    schools              INTEGER,
    data_provenance      TEXT NOT NULL CHECK (data_provenance IN ('synthetic', 'verified_public')),
    hubspot_company_id   TEXT,
    hubspot_match_method TEXT,
    hubspot_owner_id     TEXT,
    updated_at           TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_districts_domain ON districts(domain) WHERE domain IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_districts_name_state ON districts(normalized_name, state);

CREATE TABLE IF NOT EXISTS documents (
    id              TEXT PRIMARY KEY,               -- doc_id from the source
    content_hash    TEXT NOT NULL,                  -- sha256 of normalized text: exact-duplicate guard
    doc_type        TEXT NOT NULL,
    title           TEXT NOT NULL,
    source_url      TEXT,
    published_date  TEXT,
    data_provenance TEXT NOT NULL,
    status          TEXT NOT NULL,                  -- processed | duplicate_content | failed
    duplicate_of    TEXT,
    model           TEXT,                           -- extraction metrics (NULL when no API call was made)
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    cost_usd        REAL,
    latency_ms      INTEGER,
    processed_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_documents_hash ON documents(content_hash);

CREATE TABLE IF NOT EXISTS signals (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint          TEXT NOT NULL,
    document_id          TEXT NOT NULL REFERENCES documents(id),
    district_id          TEXT REFERENCES districts(id),
    district_match_method TEXT,
    signal_type          TEXT NOT NULL,
    summary              TEXT NOT NULL,
    reference_id         TEXT,
    product_categories   TEXT NOT NULL,             -- JSON array
    estimated_value_usd  INTEGER,
    deadline             TEXT,
    funding_source       TEXT,
    evidence             TEXT NOT NULL,
    extracted_json       TEXT NOT NULL,             -- raw structured output from Claude
    is_duplicate         INTEGER NOT NULL DEFAULT 0,
    duplicate_of         INTEGER REFERENCES signals(id),
    created_at           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_signals_fingerprint ON signals(fingerprint);
CREATE INDEX IF NOT EXISTS ix_signals_district ON signals(district_id);

CREATE TABLE IF NOT EXISTS signal_scores (
    signal_id      INTEGER PRIMARY KEY REFERENCES signals(id),
    relevance      INTEGER NOT NULL,
    urgency        INTEGER NOT NULL,
    opportunity_fit INTEGER NOT NULL,
    total          INTEGER NOT NULL,
    tier           TEXT NOT NULL,
    explanation    TEXT NOT NULL,                   -- JSON array of strings
    scored_at      TEXT NOT NULL
);

-- Stage 3: proposed CRM writes. Nothing reaches HubSpot unless a human approves the row first.
CREATE TABLE IF NOT EXISTS crm_actions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key         TEXT NOT NULL UNIQUE,          -- one action per intent, so re-planning never duplicates
    action_type        TEXT NOT NULL CHECK (action_type IN ('create_company','update_company','create_note','create_task')),
    district_id        TEXT NOT NULL REFERENCES districts(id),
    signal_id          INTEGER REFERENCES signals(id),
    hubspot_company_id TEXT,                          -- NULL until a create_company dependency has run
    depends_on         INTEGER REFERENCES crm_actions(id),
    payload            TEXT NOT NULL,                 -- JSON: exactly what will be sent, frozen for review
    route              TEXT NOT NULL,
    routing_reason     TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('pending_approval','approved','rejected','succeeded','failed',
                                                        'needs_reconciliation')),
    attempts           INTEGER NOT NULL DEFAULT 0,
    last_error         TEXT,
    hubspot_object_id  TEXT,
    reviewed_by        TEXT,
    reviewed_at        TEXT,
    review_note        TEXT,
    created_at         TEXT NOT NULL,
    executed_at        TEXT
);
CREATE INDEX IF NOT EXISTS ix_crm_actions_status ON crm_actions(status);

CREATE TABLE IF NOT EXISTS webhook_events (
    event_id    TEXT PRIMARY KEY,                     -- sender's ID: replays return the original result
    source      TEXT NOT NULL,
    received_at TEXT NOT NULL,
    result      TEXT NOT NULL                         -- JSON
);

-- Stage 4: one row per outbound HubSpot HTTP attempt (shape only: never headers, bodies or tokens).
CREATE TABLE IF NOT EXISTS api_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service     TEXT NOT NULL,                       -- hubspot
    method      TEXT NOT NULL,
    path        TEXT NOT NULL,                       -- record IDs replaced by {id}
    status_code INTEGER,                             -- NULL when no response arrived (timeout / network)
    latency_ms  INTEGER,
    attempt     INTEGER NOT NULL,
    error       TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_api_calls_created ON api_calls(created_at);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_type    TEXT NOT NULL,                      -- ingest_districts | match_hubspot | process_signals
    status      TEXT NOT NULL,                      -- running | succeeded | failed
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    stats       TEXT,                               -- JSON
    error       TEXT
);
"""


def connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # Per-request connection, used by one thread at a time; FastAPI may hand it between pool threads.
    conn = sqlite3.connect(path, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


# Columns added after a table was first created: (table, column, type). Applied in place, idempotently.
MIGRATIONS = [("districts", "hubspot_owner_id", "TEXT")]


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    for table, column, col_type in MIGRATIONS:
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
    conn.commit()


def connection_scope(path: str) -> Iterator[sqlite3.Connection]:
    conn = connect(path)
    try:
        yield conn
    finally:
        conn.close()


def load_snapshot(sql_path: str, db_path: str) -> None:
    """(Re)build a database from a SQL dump: used by demo mode, so each start serves the recorded state."""
    target = Path(db_path)
    target.unlink(missing_ok=True)
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")  # a dump lists tables alphabetically, not by dependency
        conn.executescript(Path(sql_path).read_text(encoding="utf-8"))
        conn.execute("PRAGMA foreign_keys = ON")
        init_db(conn)
    finally:
        conn.close()
