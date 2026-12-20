# ETHUM Dev Intern Technical Assessment

Four tasks, one folder each, all in Python 3.11+.

| Folder | Task | Entry point |
|---|---|---|
| [`task1/`](task1) | Rebuild the word from successor rules | `solution.solution(rules)` |
| [`task2/`](task2) | Sliding-window rate limiter (global + per client) | `rate_limiter.rejected`, `rate_limiter.rejected_per_client` |
| [`task3/`](task3) | Messy contact CSV pipeline | `python pipeline.py contacts.csv` |
| [`task4/`](task4) | Webhook ingestion service (FastAPI + SQLite) | `uvicorn main:create_app --factory` |

Every folder has an `AGENTS.md` (the spec, written before any code) and a `test_*.py` file
(the acceptance tests, also written first). CI runs lint, format check and the full test
suite on Python 3.11 and 3.13 for every push.

## Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Run every test from the repo root:

```bash
pytest            # all four tasks
pytest task2 -v   # one task
ruff check . && ruff format --check .
```

---

## Task 1 - Rebuild the Word

```python
from solution import solution  # run from task1/, or use pytest from the root

solution(["I>N", "A>I", "P>A", "S>P"])  # "SPAIN"
```

**Approach.** One pass over the rules builds `successor` and `predecessor` maps. A rule
that gives a letter a second, different successor or predecessor (or a self-loop, or a
malformed rule) is a contradiction, so the answer is `IMPOSSIBLE` straight away. A valid
word has exactly one letter with no predecessor; I walk from it along `successor`, and the
walk must visit every letter. Otherwise the rules describe a cycle or several separate words.

**Complexity.** O(n) time for n rules: one pass, and the walk is at most 26 steps.
O(1) extra space, because there are at most 26 letters.

## Task 2 - API Rate Limiter

```python
from rate_limiter import rejected, rejected_per_client

rejected([1, 1, 1, 2, 3, 4, 5, 6], N=3, W=3)  # [3, 4]
rejected_per_client([("a", 1), ("b", 1), ("a", 2), ("a", 3), ("b", 3), ("a", 7)], N=2, W=5)  # [3]
```

**Approach.** A deque holds the timestamps of *accepted* requests still inside the window
`(t - W, t]`. For each request, pop from the left everything `<= t - W`, then accept if
fewer than `N` remain. Rejected requests are never added, so they never count. Part B
keeps one deque per client in a dict and reuses the same helper.

**Complexity.** Every accepted timestamp is pushed once and popped at most once, so it is
O(n) overall with O(1) amortised work per request. Space is O(N) for Part A, and for
Part B it is O(N) per active client.

**Across multiple servers.** Move the per-client window into a shared store. In Redis,
keep a sorted set per client (`ZREMRANGEBYSCORE` to evict, `ZCARD` to count, `ZADD` to
accept) and run it as one Lua script, so the check-and-add is atomic across servers.
At very high volume, use consistent hashing on `client_id` to send each client to one
limiter node, or switch to a token bucket if approximate limits are acceptable.

## Task 3 - Messy Contact Data Pipeline

```bash
cd task3
python pipeline.py contacts.csv              # writes clean.csv and rejected.csv here
python pipeline.py contacts.csv --out-dir out
```

**Rules applied.** Trim everything, lowercase emails, put names in Title Case (each word
and each hyphenated part). Reject in this order: `missing_email`, `invalid_email`,
`invalid_date` (a date must be `YYYY-MM-DD` and a real calendar date). Duplicates are
merged by email. Within a group, rows are sorted by `updated_at` and folded oldest to
newest, so each field keeps its newest non-empty value. Sorting first matters when
duplicates are out of date order in the file, and the tests cover that case. Malformed
rows (too few or too many fields, bad bytes, blank lines) are rejected or normalised and
never stop the run.

**For a 5 GB file.** Reading is already streamed row by row. The dedupe map is what grows
with the input, so I would:
1. Stream the file once, write rejects straight to `rejected.csv`, and hash-partition
   valid rows by email into N temporary files (for example 256), so each email lands in
   exactly one partition.
2. Dedupe each partition in memory on its own (each one is about 20 MB), and append the
   results to `clean.csv`. Partitions can be processed in parallel across cores.
3. Alternatively, load the rows into SQLite or DuckDB and do the merge with one
   `GROUP BY email` query. That trades some speed for much less custom code.
First-seen output order would then need an extra row-number column, if it still matters.

## Task 4 - Webhook Ingestion Service

```bash
cd task4
uvicorn main:create_app --factory --reload        # http://127.0.0.1:8000/docs
```

```bash
curl -X POST localhost:8000/events -H "Content-Type: application/json" \
     -d '{"id": "evt_123", "type": "lead.created", "payload": {"email": "a@b.co"}}'   # 202
curl -X POST localhost:8000/events -H "Content-Type: application/json" \
     -d '{"id": "evt_123", "type": "lead.created", "payload": {"email": "a@b.co"}}'   # 200, duplicate: true
curl localhost:8000/events/evt_123
curl localhost:8000/stats
```

| Env var | Default | Purpose |
|---|---|---|
| `WEBHOOK_DB_PATH` | `events.db` | SQLite file |
| `WEBHOOK_TARGET_URL` | `https://httpbin.org/status/200,500,503` | Where events are forwarded |
| `GROQ_API_KEY` | none | Bonus summary endpoint (free key at console.groq.com) |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Model for the summary |

**Design.**
- **The events table is the queue.** `POST` inserts a row and returns 202 at once. A
  background asyncio task polls for due `pending` rows and forwards them. Nothing lives
  only in memory, so a restart simply carries on with whatever is still pending.
- **Idempotency is enforced by the database.** `id` is the primary key and the insert is
  `INSERT ... ON CONFLICT(id) DO NOTHING`. SQLite serialises writers, so even simultaneous
  identical requests produce exactly one row. The second caller gets `200` with
  `"duplicate": true`, and the original payload is never overwritten.
- **Retries.** Exponential backoff with equal jitter: about 0.5-1 s, 1-2 s, 2-4 s, then
  4-8 s, capped at 60 s. After 5 attempts in total the event is marked `failed`. The
  attempt count and last error are stored on the row.
- **Delivery is at-least-once.** A crash between the HTTP call and the status update means
  the event is sent again after a restart, so receivers should dedupe on the event `id`.

**Bonus.** `GET /events/failed/summary` sends the last 20 failures (id, type, attempts and
last error, but never the payload, which may hold customer data) to Groq and returns a
plain-English summary. With no failures it answers without calling the LLM. A missing key
gives `503`, and any LLM or network error gives `502`. Put the key in your shell
environment (`.env` is git-ignored; see `.env.example`):

```bash
export GROQ_API_KEY=...            # PowerShell: $env:GROQ_API_KEY = "..."
curl localhost:8000/events/failed/summary
```

**Before production I would change:**
1. **Postgres and a proper claim step.** With several workers, rows need to be claimed
   atomically (`SELECT ... FOR UPDATE SKIP LOCKED`, or a lease column) so that two
   workers never send the same event at once. SQLite with a single worker cannot scale out.
2. **Security on both ends.** Verify an HMAC signature on incoming webhooks, sign outgoing
   deliveries with an `Idempotency-Key` header, require auth on the read endpoints, and
   cap the request body size.
3. **Operability.** Structured logs and metrics (queue depth, delivery latency, failure
   rate) with alerts, a dead-letter view with a manual "retry failed" endpoint, and
   per-destination rate limits or circuit breakers so one bad receiver cannot back up the queue.

---

## How this repo was built

I used AI tools for this assessment, as the brief allows, and split the work into roles:

- **Claude Code** acted as tech lead and reviewer. It wrote each task's spec
  (`taskN/AGENTS.md`), the acceptance tests, CI and lint config, and it reviewed every
  change.
- **ChatGPT (Codex)** implemented each task against those specs and tests. Its changes
  were reviewed, and sent back with corrections until the tests passed and the code met
  the quality bar in the root [`AGENTS.md`](AGENTS.md).

The commit history shows this order: specs and tests come first, then implementation and fixes.

**Where the AI was corrected.** Codex passed the tests on its first try for every task.
Each task still went back for at least one review round, because passing tests is not the
same as code a reviewer can trust:

| Task | What review caught |
|---|---|
| 1 | No reasoning behind the `dict.get(k, v) != v` conflict check, and no proof that the walk cannot loop forever. |
| 2 | A misleading `Raises: TypeError`, and a confusing comment about why rejected requests do not use up the limit (the brief's own example depends on this). |
| 3 | Undocumented `csv.DictReader` quirks (`None` for short rows, a list under the `None` key for extra fields), and no reasoning for why sorting ISO date strings is enough. |
| 4 | **The worker loop only caught `sqlite3.Error`.** Any other error would silently stop all deliveries until a restart. |
| 4 | **The default LLM model had been retired** by Groq (Aug 2026). Switched to `openai/gpt-oss-20b`. |
| 4 | A malformed LLM response surfaced as a `500` instead of a `502`, and an `assert` guarded a case that cannot happen (removed). |
| 4 | A live run against Groq returned a long Markdown essay inside a JSON field. Changed the prompt to ask for 3-5 plain sentences. |
| 3 | *Exhaustive review:* one unterminated `"` made csv swallow every later row, so valid contacts silently vanished; and a field over 128 KB crashed the CLI with a traceback. Each line is now parsed on its own. |
| 4 | *Exhaustive review:* retries were scheduled from before the HTTP call, so a receiver that hung for the timeout ate the whole backoff. Worker SQLite calls also blocked the server's event loop. |
