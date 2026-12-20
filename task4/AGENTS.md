# Task 4 - Webhook Ingestion Service

Read the root `AGENTS.md` first. Acceptance tests: `task4/test_webhook_service.py`.

## Problem

FastAPI + SQLite service:

- `POST /events` body `{"id": "evt_123", "type": "lead.created", "payload": {...}}`
- `GET /events/{id}` returns the event with status and attempt count
- `GET /stats` returns counts by status: `pending`, `delivered`, `failed`
- Bonus: `GET /events/failed/summary` - LLM summary of the last 20 failures

Requirements: clear 4xx on a bad body; idempotent on `id` (stored once, caller told it
was a duplicate, also under concurrent identical requests); a background worker forwards
accepted events to `https://httpbin.org/status/200,500,503`; on failure retry with
exponential backoff + jitter, max 5 attempts, then `failed`, storing attempt count and
last error; `POST` returns immediately without waiting for forwarding; pending events
survive a restart.

## Deliverables (only these files)

| File | Responsibility |
|---|---|
| `task4/store.py` | All SQLite access. No FastAPI imports. |
| `task4/worker.py` | Delivery, backoff, the polling loop. No FastAPI imports. |
| `task4/main.py` | `create_app()`, Pydantic models, routes, lifespan that runs the worker. |
| `task4/summary.py` | Bonus: Groq call that summarises failures. |
| `task4/.env.example` | `GROQ_API_KEY=` and `GROQ_MODEL=` placeholders only. |

Run command (must work from inside `task4/`):
`uvicorn main:create_app --factory --reload`. There is **no module-level `app`**, so
importing `main` has no side effects (no DB file created at import time).

## Design decisions (already made - implement them)

- **Durable queue = the events table.** No in-memory queue. The worker polls for due rows,
  so a restart loses nothing: whatever is `pending` is picked up again.
- **Idempotency in the database, not in Python:** `id` is the PRIMARY KEY and the insert is
  `INSERT ... ON CONFLICT(id) DO NOTHING`; `cursor.rowcount == 1` means created, `0` means
  duplicate. SQLite serialises writers, so two simultaneous identical POSTs cannot both
  insert. No locks, no check-then-insert.
- **Delivery is at-least-once.** If the process dies after the HTTP call but before the
  status update, the event is sent again on restart. Documented, not "fixed".
- **Routes are plain `def`** (not `async def`) because `sqlite3` is blocking; FastAPI runs
  them in its threadpool. One short-lived connection per store call (thread-safe, simple).
- **Attempts count every delivery attempt including the first.** After a failed attempt
  `k`: if `k >= MAX_ATTEMPTS` (5) -> `failed`; else stay `pending` with
  `next_attempt_at = now + backoff_delay(k)`.

## store.py - exact API

```python
STATUSES = ("pending", "delivered", "failed")

def init_db(db_path: str) -> None
def insert_event(db_path: str, event_id: str, event_type: str, payload: dict[str, Any]) -> bool
def get_event(db_path: str, event_id: str) -> dict[str, Any] | None
def count_by_status(db_path: str) -> dict[str, int]          # always all three keys
def due_events(db_path: str, now: float, limit: int) -> list[dict[str, Any]]
def mark_delivered(db_path: str, event_id: str, attempts: int) -> None
def mark_retry(db_path: str, event_id: str, attempts: int, error: str,
               next_attempt_at: float) -> None
def mark_failed(db_path: str, event_id: str, attempts: int, error: str) -> None
def recent_failures(db_path: str, limit: int = 20) -> list[dict[str, Any]]  # newest first
```

Schema (create in `init_db` with `IF NOT EXISTS`; also `PRAGMA journal_mode=WAL`):

```sql
CREATE TABLE IF NOT EXISTS events (
    id              TEXT PRIMARY KEY,
    type            TEXT NOT NULL,
    payload         TEXT NOT NULL,              -- JSON
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'delivered', 'failed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    next_attempt_at REAL NOT NULL,              -- unix seconds; new events = time.time()
    created_at      TEXT NOT NULL,              -- ISO-8601 UTC
    updated_at      TEXT NOT NULL               -- ISO-8601 UTC
);
CREATE INDEX IF NOT EXISTS idx_events_due ON events (status, next_attempt_at);
```

- Event dicts returned by `get_event` / `due_events` / `recent_failures` have every column
  above as a key, with `payload` decoded back to a `dict`.
- `due_events`: `status = 'pending' AND next_attempt_at <= now`, ordered by
  `next_attempt_at`, `LIMIT limit`.
- Connections: one private helper, a `@contextmanager` that opens
  `sqlite3.connect(db_path, timeout=5)` with `row_factory = sqlite3.Row`, commits on success
  and **always closes**. (`with sqlite3.connect(...) as conn:` commits but does *not*
  close - do not rely on it.) Every `mark_*` also sets `updated_at`.

## worker.py - exact API

```python
DEFAULT_TARGET_URL = "https://httpbin.org/status/200,500,503"
MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 60.0
POLL_INTERVAL_SECONDS = 0.5
BATCH_SIZE = 20
REQUEST_TIMEOUT_SECONDS = 10.0

def backoff_delay(attempt: int, rng: Callable[[], float] = random.random) -> float
async def deliver(client: httpx.AsyncClient, event: dict[str, Any], url: str) -> str | None
async def process_due(db_path: str, client: httpx.AsyncClient, url: str,
                      now: float | None = None) -> int
async def run_worker(db_path: str, stop: asyncio.Event) -> None
```

- `backoff_delay` - exponential backoff with **equal jitter**:
  `ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))`,
  return `ceiling / 2 + rng() * ceiling / 2`. So attempt 1 waits 0.5-1 s, attempt 2 1-2 s,
  attempt 3 2-4 s, attempt 4 4-8 s; never more than the cap. Jitter spreads retries so a
  recovering endpoint is not hit by every event at once; the fixed half keeps growth
  visible.
- `deliver` - `POST url` with JSON `{"id", "type", "payload"}`. Return `None` on any 2xx,
  `f"HTTP {status_code}"` otherwise. Catch `httpx.HTTPError` only and return
  `f"{type(exc).__name__}: {exc}"`. Never raises for network problems.
- `process_due` - `now` defaults to `time.time()`. Load up to `BATCH_SIZE` due events,
  deliver them concurrently with `asyncio.gather`, then record each result with the
  `store.mark_*` functions (rules in "Design decisions"). Log one INFO line per attempt,
  e.g. `evt_1 attempt 2/5 failed: HTTP 503; retrying in 1.4s`, `evt_1 delivered on
  attempt 3`, `evt_1 failed permanently after 5 attempts: HTTP 500` - these lines are what
  the demo recording shows. Return the number of events processed.
  It must call `deliver` as a module-level name (tests monkeypatch `worker.deliver`).
  Every `store.*` call runs via `await asyncio.to_thread(...)`: sqlite3 blocks (up to the
  5 s busy timeout), and the worker shares the event loop with the HTTP server.
  Schedule retries from when the attempt *finished*: `now + elapsed + backoff_delay(k)`,
  where `elapsed` is measured with `time.monotonic()` around the `gather`. Otherwise a
  receiver that hangs for the 10 s timeout eats the whole backoff and retries fire back to
  back.
- `run_worker` - one `httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)` for the whole
  loop; URL from env `WEBHOOK_TARGET_URL` (default `DEFAULT_TARGET_URL`). Loop until
  `stop` is set: `process_due`; when it processed nothing, wait `POLL_INTERVAL_SECONDS`
  using `asyncio.wait_for(stop.wait(), timeout)` so shutdown is immediate. A
  `sqlite3.Error` is logged with `logger.exception` and the loop continues - one bad
  iteration must not kill the worker.

## main.py - exact API

```python
def create_app(db_path: str | None = None) -> FastAPI
```

- `db_path` defaults to env `WEBHOOK_DB_PATH`, else `"events.db"`. `create_app` calls
  `store.init_db` **synchronously** (so the app works even when lifespan does not run, as in
  tests) and configures `logging.basicConfig(level=logging.INFO, format=...)`.
- Lifespan (`@asynccontextmanager`): create `asyncio.Event`, start
  `asyncio.create_task(run_worker(db_path, stop))`, `yield`, then `stop.set()` and
  `await` the task.
- Request model `EventIn`: `model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)`;
  `id: str` and `type: str` with `min_length=1, max_length=255`; `payload: dict[str, Any]`.
  FastAPI's automatic **422** with field-level details is the "clear 4xx" (wrong types,
  missing fields, extra fields, blank strings, non-object payload, invalid JSON).
- Response models for docs: `EventReceipt` (`id`, `status`, `duplicate`), `EventOut`
  (`id`, `type`, `payload`, `status`, `attempts`, `last_error`, `created_at`, `updated_at`),
  `Stats` (`pending`, `delivered`, `failed`).

| Route | Behaviour |
|---|---|
| `POST /events` | New -> **202** `{"id", "status": "pending", "duplicate": false}`. Duplicate -> **200** `{"id", "status": <current status>, "duplicate": true}`; nothing is overwritten. |
| `GET /events/{event_id}` | **200** `EventOut`, or **404** `{"detail": "Event not found"}`. |
| `GET /stats` | **200** `{"pending": n, "delivered": n, "failed": n}`, zeros included. |
| `GET /events/failed/summary` | Bonus, see below. Register it **before** `/events/{event_id}`. |

## summary.py - bonus

```python
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-20b"            # override with env GROQ_MODEL

class SummaryUnavailable(RuntimeError): ...
def summarize_failures(failures: list[dict[str, Any]]) -> str
```

- API key from env `GROQ_API_KEY` at call time; missing -> raise
  `SummaryUnavailable("GROQ_API_KEY is not set")`.
  The key never appears in code, logs or the repo (`.env` is git-ignored).
- Send only `id`, `type`, `attempts`, `last_error`, `updated_at` per failure - **never the
  payload** (it can hold customer PII). Ask for a short plain-English summary: what is
  failing, the likely cause, what to check. Use `httpx.post(..., timeout=20)`,
  `raise_for_status()`, return the message content stripped.
- In `main.py` import it as `from summary import SummaryUnavailable, summarize_failures`
  (tests monkeypatch `main.summarize_failures`). Route behaviour:
  no failures -> 200 `{"count": 0, "summary": "No failed events."}` without calling the
  LLM; otherwise call with `store.recent_failures(db_path, 20)` -> 200
  `{"count": n, "summary": text}`; `SummaryUnavailable` -> **503** with its message;
  `httpx.HTTPError` -> **502** `"LLM request failed"`.

## Done when

`pytest task4` is green, ruff is clean, and a manual run shows (1) 202 then 200-duplicate
for the same id, (2) INFO log lines with retries and backoff, (3) `/stats` moving from
pending to delivered/failed, (4) killing and restarting the server still finishes pending
events.
