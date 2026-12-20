"""Poll the events table and forward due webhooks with bounded retries.

The events table is the queue, so pending delivery attempts survive restarts.
Delivery is at-least-once because a crash before recording an HTTP result can resend the event.
"""

import asyncio
import logging
import os
import random
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import httpx

import store

DEFAULT_TARGET_URL = "https://httpbin.org/status/200,500,503"
MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 60.0
POLL_INTERVAL_SECONDS = 0.5
BATCH_SIZE = 20
REQUEST_TIMEOUT_SECONDS = 10.0

logger = logging.getLogger(__name__)


def backoff_delay(attempt: int, rng: Callable[[], float] = random.random) -> float:
    """Return the retry delay in seconds for a failed attempt.

    Args:
        attempt: One-based number of the failed attempt.
        rng: Callable returning a value between zero and one.
    """
    ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
    # The fixed half keeps delays growing while the random half spreads retries.
    return ceiling / 2 + rng() * ceiling / 2


async def deliver(client: httpx.AsyncClient, event: dict[str, Any], url: str) -> str | None:
    """POST the event fields to the target.

    Args:
        client: Shared HTTP client.
        event: Event containing the ID, type, and payload to send.
        url: Target URL for event delivery.

    Returns:
        None for a 2xx response, or a description of the HTTP or network failure.
    """
    body = {"id": event["id"], "type": event["type"], "payload": event["payload"]}
    try:
        response = await client.post(url, json=body)
    except httpx.HTTPError as exc:
        return f"{type(exc).__name__}: {exc}"
    return None if response.is_success else f"HTTP {response.status_code}"


async def process_due(
    db_path: str, client: httpx.AsyncClient, url: str, now: float | None = None
) -> int:
    """Deliver one batch concurrently and persist the outcome of each attempt.

    Args:
        db_path: Path to the SQLite database.
        client: Shared HTTP client.
        url: Target URL for event delivery.
        now: Unix time used for due checks and retry scheduling. Defaults to the current time.

    Returns:
        Number of events processed.
    """
    now = time.time() if now is None else now
    # SQLite can block for the 5 s busy timeout on the event loop shared with the HTTP server.
    events = await asyncio.to_thread(store.due_events, db_path, now, BATCH_SIZE)
    started = time.monotonic()
    results = await asyncio.gather(
        *(deliver(client, event, url) for event in events), return_exceptions=True
    )
    elapsed = time.monotonic() - started

    for event, error in zip(events, results, strict=True):
        event_id = event["id"]
        attempts = event["attempts"] + 1
        if isinstance(error, BaseException):
            # gather(return_exceptions=True) also captures CancelledError and other
            # BaseExceptions. Let them propagate so shutdown can proceed.
            if not isinstance(error, Exception):
                raise error
            # Keep a delivery error from discarding the results of the other events.
            error = f"{type(error).__name__}: {error}"

        if error is None:
            await asyncio.to_thread(store.mark_delivered, db_path, event_id, attempts)
            logger.info("%s delivered on attempt %d", event_id, attempts)
        elif attempts >= MAX_ATTEMPTS:
            await asyncio.to_thread(store.mark_failed, db_path, event_id, attempts, error)
            logger.info("%s failed permanently after %d attempts: %s", event_id, attempts, error)
        else:
            delay = backoff_delay(attempts)
            # A receiver that hangs for the 10 s timeout would otherwise eat the whole backoff.
            await asyncio.to_thread(
                store.mark_retry, db_path, event_id, attempts, error, now + elapsed + delay
            )
            logger.info(
                "%s attempt %d/%d failed: %s; retrying in %.1fs",
                event_id,
                attempts,
                MAX_ATTEMPTS,
                error,
                delay,
            )

    return len(events)


async def run_worker(db_path: str, stop: asyncio.Event) -> None:
    """Poll for due events until stopped, reusing one HTTP client.

    Args:
        db_path: Path to the SQLite database.
        stop: Signal to stop polling and wake immediately if idle.
    """
    url = os.getenv("WEBHOOK_TARGET_URL", DEFAULT_TARGET_URL)
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
        while not stop.is_set():
            try:
                processed = await process_due(db_path, client, url)
            except Exception:
                # At the top of this long-lived task, an uncaught error such as a corrupt
                # payload raising ValueError would silently stop all deliveries until restart.
                # CancelledError inherits BaseException, so shutdown can still proceed.
                logger.exception("Could not process due events")
                processed = 0
            if processed == 0:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL_SECONDS)
