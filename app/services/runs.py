"""Execution history: every processing job is recorded in the `runs` table."""

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from app.storage import repository as repo

logger = logging.getLogger(__name__)


@contextmanager
def tracked_run(conn: sqlite3.Connection, run_type: str) -> Iterator[dict]:
    """Yields a stats dict to fill in. Commits on success; rolls back and records the error on failure."""
    run_id = repo.start_run(conn, run_type)
    stats: dict = {"run_id": run_id}
    try:
        yield stats
        conn.commit()
        repo.finish_run(conn, run_id, status="succeeded", stats=stats)
        logger.info("run %s %s succeeded: %s", run_id, run_type, stats)
    except Exception as exc:
        conn.rollback()
        repo.finish_run(conn, run_id, status="failed", stats=stats, error=f"{type(exc).__name__}: {exc}")
        logger.warning("run %s %s failed: %s", run_id, run_type, type(exc).__name__)
        raise
