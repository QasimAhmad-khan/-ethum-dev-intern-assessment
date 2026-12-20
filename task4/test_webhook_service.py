"""Acceptance tests for Task 4 (Webhook Ingestion Service).

Written before the implementation; see task4/AGENTS.md for the spec they encode.
The HTTP target is always mocked: no test touches the network.
"""

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

import main
import store
import worker
from main import create_app

TARGET = "https://target.test/hook"
EVENT = {"id": "evt_123", "type": "lead.created", "payload": {"email": "a@b.co", "score": 7}}


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "events.db")


@pytest.fixture
def client(db_path):
    # No `with` block: the lifespan (and so the background worker) does not start.
    return TestClient(create_app(db_path))


def mock_client(*status_codes):
    """AsyncClient whose responses follow `status_codes` (last one repeats); records calls."""
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(status_codes[min(len(calls), len(status_codes)) - 1])

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), calls


def process(db_path, http_client, now):
    return asyncio.run(worker.process_due(db_path, http_client, TARGET, now=now))


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


# --- POST /events, GET /events/{id}, GET /stats --------------------------------------


def test_post_new_event_is_accepted_as_pending(client):
    response = client.post("/events", json=EVENT)
    assert response.status_code == 202
    assert response.json() == {"id": "evt_123", "status": "pending", "duplicate": False}


def test_get_event_returns_status_attempts_and_payload(client):
    client.post("/events", json=EVENT)
    body = client.get("/events/evt_123").json()
    assert body["id"] == "evt_123"
    assert body["type"] == "lead.created"
    assert body["payload"] == EVENT["payload"]
    assert body["status"] == "pending"
    assert body["attempts"] == 0
    assert body["last_error"] is None
    assert body["created_at"] and body["updated_at"]


def test_get_unknown_event_is_404(client):
    response = client.get("/events/evt_missing")
    assert response.status_code == 404
    assert response.json() == {"detail": "Event not found"}


def test_stats_has_all_statuses_even_when_empty(client):
    assert client.get("/stats").json() == {"pending": 0, "delivered": 0, "failed": 0}


def test_stats_counts_by_status(client, db_path):
    for event_id in ("evt_a", "evt_b", "evt_c"):
        client.post("/events", json={**EVENT, "id": event_id})
    store.mark_delivered(db_path, "evt_a", attempts=1)
    store.mark_failed(db_path, "evt_b", attempts=5, error="HTTP 500")
    assert client.get("/stats").json() == {"pending": 1, "delivered": 1, "failed": 1}


# --- Validation -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"type": "lead.created", "payload": {}},
        {"id": "evt_1", "payload": {}},
        {"id": "evt_1", "type": "lead.created"},
        {"id": "", "type": "lead.created", "payload": {}},
        {"id": "   ", "type": "lead.created", "payload": {}},
        {"id": "evt_1", "type": "", "payload": {}},
        {"id": 123, "type": "lead.created", "payload": {}},
        {"id": "evt_1", "type": "lead.created", "payload": [1, 2]},
        {"id": "evt_1", "type": "lead.created", "payload": "text"},
        {"id": "evt_1", "type": "lead.created", "payload": {}, "unexpected": True},
        {"id": "x" * 256, "type": "lead.created", "payload": {}},
        [],
    ],
    ids=[
        "missing-id",
        "missing-type",
        "missing-payload",
        "empty-id",
        "blank-id",
        "empty-type",
        "numeric-id",
        "list-payload",
        "string-payload",
        "extra-field",
        "id-too-long",
        "not-an-object",
    ],
)
def test_bad_body_is_422_with_details(client, body):
    response = client.post("/events", json=body)
    assert response.status_code == 422
    assert response.json()["detail"]


def test_invalid_json_is_422(client):
    response = client.post(
        "/events", content="{not json", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422


def test_rejected_body_stores_nothing(client):
    client.post("/events", json={"id": "evt_1", "type": "lead.created", "payload": "text"})
    assert client.get("/stats").json() == {"pending": 0, "delivered": 0, "failed": 0}


def test_whitespace_around_id_is_stripped(client):
    client.post("/events", json={**EVENT, "id": "  evt_123  "})
    assert client.get("/events/evt_123").status_code == 200


# --- Idempotency ------------------------------------------------------------------------


def test_duplicate_id_is_stored_once_and_reported(client):
    assert client.post("/events", json=EVENT).status_code == 202
    second = client.post("/events", json={**EVENT, "payload": {"changed": True}})
    assert second.status_code == 200
    assert second.json() == {"id": "evt_123", "status": "pending", "duplicate": True}
    assert client.get("/stats").json()["pending"] == 1
    # The original payload is kept; a duplicate never overwrites.
    assert client.get("/events/evt_123").json()["payload"] == EVENT["payload"]


def test_duplicate_reports_current_status(client, db_path):
    client.post("/events", json=EVENT)
    store.mark_delivered(db_path, "evt_123", attempts=1)
    assert client.post("/events", json=EVENT).json()["status"] == "delivered"


def test_concurrent_identical_requests_store_once(db_path):
    app = create_app(db_path)

    async def fire(count):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            return await asyncio.gather(*(http.post("/events", json=EVENT) for _ in range(count)))

    responses = asyncio.run(fire(25))
    codes = sorted(response.status_code for response in responses)
    assert codes == [200] * 24 + [202]
    assert sum(response.json()["duplicate"] for response in responses) == 24
    assert store.count_by_status(db_path)["pending"] == 1


def test_store_insert_is_atomic_across_threads(db_path):
    store.init_db(db_path)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(
            pool.map(
                lambda _: store.insert_event(db_path, "evt_race", "lead.created", {"n": 1}),
                range(32),
            )
        )
    assert results.count(True) == 1
    assert results.count(False) == 31


# --- Forwarding and retries (HTTP mocked) -----------------------------------------------


def test_successful_delivery_on_first_attempt(client, db_path):
    client.post("/events", json=EVENT)
    http, calls = mock_client(200)
    assert process(db_path, http, now=time.time()) == 1
    event = store.get_event(db_path, "evt_123")
    assert (event["status"], event["attempts"], event["last_error"]) == ("delivered", 1, None)
    assert calls == [EVENT]  # forwards id, type and payload


def test_failure_then_success_retries_after_backoff(client, db_path):
    client.post("/events", json=EVENT)
    http, calls = mock_client(503, 200)
    now = time.time()

    assert process(db_path, http, now=now) == 1
    event = store.get_event(db_path, "evt_123")
    assert (event["status"], event["attempts"], event["last_error"]) == ("pending", 1, "HTTP 503")
    assert event["next_attempt_at"] > now

    assert process(db_path, http, now=now) == 0  # not due yet: backoff is respected
    assert process(db_path, http, now=now + 1_000) == 1
    event = store.get_event(db_path, "evt_123")
    assert (event["status"], event["attempts"]) == ("delivered", 2)
    assert len(calls) == 2


def test_gives_up_after_five_attempts(client, db_path):
    client.post("/events", json=EVENT)
    http, calls = mock_client(500)
    now = time.time()
    for attempt in range(1, 6):
        now += 1_000
        assert process(db_path, http, now=now) == 1
        assert store.get_event(db_path, "evt_123")["attempts"] == attempt

    event = store.get_event(db_path, "evt_123")
    assert (event["status"], event["attempts"], event["last_error"]) == ("failed", 5, "HTTP 500")
    assert process(db_path, http, now=now + 10_000) == 0  # failed events are never retried
    assert len(calls) == 5
    assert client.get("/stats").json() == {"pending": 0, "delivered": 0, "failed": 1}


def test_network_error_counts_as_failed_attempt(client, db_path):
    client.post("/events", json=EVENT)

    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    process(db_path, http, now=time.time())
    event = store.get_event(db_path, "evt_123")
    assert (event["status"], event["attempts"]) == ("pending", 1)
    assert event["last_error"].startswith("ConnectError")


def test_batch_of_events_processed_independently(client, db_path):
    for event_id in ("evt_ok", "evt_bad"):
        client.post("/events", json={**EVENT, "id": event_id})

    def handler(request):
        return httpx.Response(200 if json.loads(request.content)["id"] == "evt_ok" else 500)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert process(db_path, http, now=time.time()) == 2
    assert store.get_event(db_path, "evt_ok")["status"] == "delivered"
    assert store.get_event(db_path, "evt_bad")["status"] == "pending"


@pytest.mark.parametrize(
    ("attempt", "low", "high"),
    [(1, 0.5, 1.0), (2, 1.0, 2.0), (3, 2.0, 4.0), (4, 4.0, 8.0), (30, 30.0, 60.0)],
)
def test_backoff_is_exponential_with_equal_jitter_and_capped(attempt, low, high):
    assert worker.backoff_delay(attempt, rng=lambda: 0.0) == pytest.approx(low)
    assert worker.backoff_delay(attempt, rng=lambda: 1.0) == pytest.approx(high)
    assert low <= worker.backoff_delay(attempt) <= high


# --- Background worker, fast POST, restart ------------------------------------------------


def test_backoff_counts_from_the_end_of_a_slow_delivery(client, db_path):
    # A receiver that hangs must not eat the backoff: the retry is scheduled from when
    # the failed attempt finished, not from when the batch started.
    client.post("/events", json=EVENT)
    hang_seconds = 1.0

    async def slow_503(request):
        await asyncio.sleep(hang_seconds)
        return httpx.Response(503)

    now = time.time()
    process(db_path, httpx.AsyncClient(transport=httpx.MockTransport(slow_503)), now=now)
    earliest_retry = now + hang_seconds + worker.backoff_delay(1, rng=lambda: 0.0)
    assert store.get_event(db_path, "evt_123")["next_attempt_at"] >= earliest_retry


def test_worker_runs_sqlite_off_the_event_loop(client, db_path, monkeypatch):
    # Blocking sqlite3 calls on the event loop would stall every request the server handles.
    client.post("/events", json=EVENT)
    on_loop_thread = []

    def spy_on(original):
        def spy(*args, **kwargs):
            on_loop_thread.append(threading.current_thread() is threading.main_thread())
            return original(*args, **kwargs)

        return spy

    for name in ("due_events", "mark_delivered"):
        monkeypatch.setattr(store, name, spy_on(getattr(store, name)))
    http, _ = mock_client(200)
    assert process(db_path, http, now=time.time()) == 1
    assert on_loop_thread == [False, False]


def test_post_returns_before_forwarding_and_worker_delivers(db_path, monkeypatch):
    async def slow_deliver(client, event, url):
        await asyncio.sleep(1.0)
        return None

    monkeypatch.setattr(worker, "deliver", slow_deliver)
    with TestClient(create_app(db_path)) as live:  # `with` runs the lifespan -> worker starts
        start = time.perf_counter()
        response = live.post("/events", json=EVENT)
        assert time.perf_counter() - start < 0.5
        assert response.json()["status"] == "pending"
        assert wait_for(lambda: live.get("/events/evt_123").json()["status"] == "delivered")


def test_pending_events_survive_a_restart(db_path, monkeypatch):
    # An earlier process accepted the event and died before delivering it.
    store.init_db(db_path)
    store.insert_event(db_path, "evt_orphan", "lead.created", {"n": 1})

    async def ok_deliver(client, event, url):
        return None

    monkeypatch.setattr(worker, "deliver", ok_deliver)
    with TestClient(create_app(db_path)) as live:
        assert wait_for(lambda: live.get("/events/evt_orphan").json()["status"] == "delivered")


# --- Bonus: failure summary -----------------------------------------------------------


def test_summary_with_no_failures_skips_the_llm(client, monkeypatch):
    def must_not_call(failures):
        raise AssertionError("LLM must not be called when there are no failures")

    monkeypatch.setattr(main, "summarize_failures", must_not_call)
    response = client.get("/events/failed/summary")
    assert response.status_code == 200
    assert response.json() == {"count": 0, "summary": "No failed events."}


def test_summary_sends_at_most_twenty_failures(client, db_path, monkeypatch):
    for i in range(25):
        client.post("/events", json={**EVENT, "id": f"evt_{i}"})
        store.mark_failed(db_path, f"evt_{i}", attempts=5, error="HTTP 503")
    seen = []

    def fake_summary(failures):
        seen.extend(failures)
        return "Most deliveries fail with HTTP 503."

    monkeypatch.setattr(main, "summarize_failures", fake_summary)
    response = client.get("/events/failed/summary")
    assert response.status_code == 200
    assert response.json() == {"count": 20, "summary": "Most deliveries fail with HTTP 503."}
    assert len(seen) == 20


def test_summary_without_api_key_is_503(client, db_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    client.post("/events", json=EVENT)
    store.mark_failed(db_path, "evt_123", attempts=5, error="HTTP 500")
    response = client.get("/events/failed/summary")
    assert response.status_code == 503
    assert "GROQ_API_KEY" in response.json()["detail"]


def test_summary_route_does_not_shadow_event_lookup(client):
    client.post("/events", json={**EVENT, "id": "failed"})
    assert client.get("/events/failed").json()["id"] == "failed"
