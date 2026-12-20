"""Keep webhook events and delivery state in SQLite.

The events table is the queue, so pending events survive restarts. Delivery is
at-least-once because a crash before recording an HTTP result leaves the event pending.
Each call opens its own short-lived connection because FastAPI runs sync routes in a
threadpool and SQLite connections must stay on the thread that opened them.
"""

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

STATUSES = ("pending", "delivered", "failed")
CONNECTION_TIMEOUT_SECONDS = 5


@contextmanager
def _connection(db_path: str) -> Iterator[sqlite3.Connection]:
    """Commit on success, roll back on error, and always close the connection."""
    # The busy timeout lets concurrent writers wait briefly for SQLite's write lock.
    conn = sqlite3.connect(db_path, timeout=CONNECTION_TIMEOUT_SECONDS)
    try:
        conn.row_factory = sqlite3.Row
        with conn:
            yield conn
    finally:
        # The transaction context commits or rolls back but leaves the connection open.
        conn.close()


def _utc_now() -> str:
    """Return the current UTC time in ISO 8601 format."""
    return datetime.now(UTC).isoformat()


def _decode_event(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a stored row to an event dict with a decoded JSON payload."""
    event = dict(row)
    event["payload"] = json.loads(event["payload"])
    return event


def init_db(db_path: str) -> None:
    """Create the events table and due-event index if needed.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        None.
    """
    with _connection(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id              TEXT PRIMARY KEY,
                type            TEXT NOT NULL,
                payload         TEXT NOT NULL,
                status          TEXT NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending', 'delivered', 'failed')),
                attempts        INTEGER NOT NULL DEFAULT 0,
                last_error      TEXT,
                next_attempt_at REAL NOT NULL,
                created_at      TEXT NOT NULL,
                updated_at      TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_due ON events (status, next_attempt_at);
            """
        )


def insert_event(db_path: str, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
    """Store a new pending event, due immediately.

    Args:
        db_path: Path to the SQLite database.
        event_id: Unique event ID.
        event_type: Type of webhook event.
        payload: Event data to store as JSON.

    Returns:
        True if the event was inserted, or False if its ID already exists.
    """
    timestamp = _utc_now()
    with _connection(db_path) as conn:
        # Resolving conflicts in the insert makes simultaneous submissions atomic.
        cursor = conn.execute(
            """
            INSERT INTO events (id, type, payload, next_attempt_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (event_id, event_type, json.dumps(payload), time.time(), timestamp, timestamp),
        )
        return cursor.rowcount == 1


def get_event(db_path: str, event_id: str) -> dict[str, Any] | None:
    """Look up an event by ID.

    Args:
        db_path: Path to the SQLite database.
        event_id: ID of the event to look up.

    Returns:
        The event with its decoded payload, or None if the ID is absent.
    """
    with _connection(db_path) as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    return _decode_event(row) if row is not None else None


def count_by_status(db_path: str) -> dict[str, int]:
    """Count events by delivery status.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        Counts for pending, delivered, and failed events, including zeros.
    """
    counts = dict.fromkeys(STATUSES, 0)
    with _connection(db_path) as conn:
        for row in conn.execute("SELECT status, COUNT(*) AS total FROM events GROUP BY status"):
            counts[row["status"]] = row["total"]
    return counts


def due_events(db_path: str, now: float, limit: int) -> list[dict[str, Any]]:
    """Return up to limit pending events in order of their next attempt time.

    Args:
        db_path: Path to the SQLite database.
        now: Inclusive cutoff in Unix seconds.
        limit: Maximum number of events to return.

    Returns:
        Due events with decoded payloads, earliest next attempt first.
    """
    with _connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM events
            WHERE status = 'pending' AND next_attempt_at <= ?
            ORDER BY next_attempt_at
            LIMIT ?
            """,
            (now, limit),
        ).fetchall()
    return [_decode_event(row) for row in rows]


def mark_delivered(db_path: str, event_id: str, attempts: int) -> None:
    """Record a successful delivery and clear any previous error.

    Args:
        db_path: Path to the SQLite database.
        event_id: ID of the delivered event.
        attempts: Total attempts, including the successful one.

    Returns:
        None.
    """
    with _connection(db_path) as conn:
        conn.execute(
            """
            UPDATE events
            SET status = 'delivered', attempts = ?, last_error = NULL, updated_at = ?
            WHERE id = ?
            """,
            (attempts, _utc_now(), event_id),
        )


def mark_retry(
    db_path: str, event_id: str, attempts: int, error: str, next_attempt_at: float
) -> None:
    """Record a failed attempt and schedule a retry.

    Args:
        db_path: Path to the SQLite database.
        event_id: ID of the event to retry.
        attempts: Total attempts so far.
        error: Description of the last failure.
        next_attempt_at: Retry time in Unix seconds.

    Returns:
        None.
    """
    with _connection(db_path) as conn:
        conn.execute(
            """
            UPDATE events
            SET status = 'pending', attempts = ?, last_error = ?,
                next_attempt_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (attempts, error, next_attempt_at, _utc_now(), event_id),
        )


def mark_failed(db_path: str, event_id: str, attempts: int, error: str) -> None:
    """Record a terminal delivery failure.

    Args:
        db_path: Path to the SQLite database.
        event_id: ID of the failed event.
        attempts: Final attempt count.
        error: Description of the last failure.

    Returns:
        None.
    """
    with _connection(db_path) as conn:
        conn.execute(
            """
            UPDATE events
            SET status = 'failed', attempts = ?, last_error = ?, updated_at = ?
            WHERE id = ?
            """,
            (attempts, error, _utc_now(), event_id),
        )


def recent_failures(db_path: str, limit: int = 20) -> list[dict[str, Any]]:
    """Fetch recent permanent failures.

    Args:
        db_path: Path to the SQLite database.
        limit: Maximum number of events to return.

    Returns:
        Failed events with decoded payloads, newest failures first.
    """
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE status = 'failed' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_decode_event(row) for row in rows]
