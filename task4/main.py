"""Serve webhook ingestion, event lookup, delivery stats, and failure summary routes.

The SQLite events table is the delivery queue. From task4/, run
`uvicorn main:create_app --factory`.
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

import store
from summary import MAX_FAILURES, SummaryUnavailable, summarize_failures
from worker import run_worker

DEFAULT_DB_PATH = "events.db"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MAX_EVENT_FIELD_LENGTH = 255


class EventIn(BaseModel):
    """Validate an incoming webhook event."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=MAX_EVENT_FIELD_LENGTH)
    type: str = Field(min_length=1, max_length=MAX_EVENT_FIELD_LENGTH)
    payload: dict[str, Any]


class EventReceipt(BaseModel):
    """Confirm acceptance or report the current status of a duplicate."""

    id: str
    status: str
    duplicate: bool


class EventOut(BaseModel):
    """Return the stored event and its delivery state."""

    id: str
    type: str
    payload: dict[str, Any]
    status: str
    attempts: int
    last_error: str | None
    created_at: str
    updated_at: str


class Stats(BaseModel):
    """Count events in each delivery state."""

    pending: int
    delivered: int
    failed: int


class FailureSummary(BaseModel):
    """Summarize the recent failures included in the count."""

    count: int
    summary: str


def create_app(db_path: str | None = None) -> FastAPI:
    """Create a webhook service backed by an initialized database.

    Args:
        db_path: SQLite path. Defaults to WEBHOOK_DB_PATH or events.db.

    Returns:
        The FastAPI app with webhook routes and a background delivery worker.
    """
    if db_path is None:
        db_path = os.getenv("WEBHOOK_DB_PATH", DEFAULT_DB_PATH)
    # Routes need the schema even when the ASGI client skips lifespan.
    store.init_db(db_path)
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Run the worker until shutdown and let any in-flight batch finish."""
        stop = asyncio.Event()
        task = asyncio.create_task(run_worker(db_path, stop))
        try:
            yield
        finally:
            stop.set()
            await task

    app = FastAPI(lifespan=lifespan)

    # Sync routes let FastAPI move blocking SQLite calls off the event loop.
    @app.post(
        "/events",
        status_code=status.HTTP_202_ACCEPTED,
        responses={status.HTTP_200_OK: {"model": EventReceipt}},
    )
    def post_event(event: EventIn, response: Response) -> EventReceipt:
        """Queue a new event or report the current status of an existing ID."""
        if store.insert_event(db_path, event.id, event.type, event.payload):
            return EventReceipt(id=event.id, status="pending", duplicate=False)

        existing = store.get_event(db_path, event.id)
        # The primary key conflict proves the row exists, and the service never deletes rows.
        if existing is None:
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Event vanished during lookup"
            )
        response.status_code = status.HTTP_200_OK
        return EventReceipt(id=event.id, status=existing["status"], duplicate=True)

    # Give the fixed summary URL priority over the parameterized event lookup.
    @app.get("/events/failed/summary")
    def failed_summary() -> FailureSummary:
        """Summarize the most recent permanent delivery failures."""
        failures = store.recent_failures(db_path, MAX_FAILURES)
        if not failures:
            return FailureSummary(count=0, summary="No failed events.")

        try:
            summary = summarize_failures(failures)
        except SummaryUnavailable as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
        except httpx.HTTPError:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="LLM request failed") from None
        return FailureSummary(count=len(failures), summary=summary)

    @app.get("/events/{event_id}")
    def get_event(event_id: str) -> EventOut:
        """Look up a stored event and its delivery state."""
        event = store.get_event(db_path, event_id)
        if event is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Event not found")
        return EventOut.model_validate(event)

    @app.get("/stats")
    def get_stats() -> Stats:
        """Return event counts for pending, delivered, and failed deliveries."""
        return Stats(**store.count_by_status(db_path))

    return app
