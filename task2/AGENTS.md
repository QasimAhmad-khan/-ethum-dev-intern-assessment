# Task 2 - API Rate Limiter

Read the root `AGENTS.md` first. Acceptance tests: `task2/test_rate_limiter.py`.

## Problem

**Part A.** Given request timestamps in seconds (sorted, non-decreasing), a limit `N` and a
window `W`: a request at time `t` is **accepted** if fewer than `N` requests were
*accepted* in the window `(t - W, t]` (left-open, right-closed). Otherwise it is
**rejected**, and rejected requests do **not** count toward the limit.
Return the indices of the rejected requests.

**Part B.** Each request is `(client_id, timestamp)`; the limit applies per client.
Return the (global) indices of the rejected requests.

Up to 10^5 requests and 10^4 clients. Must be O(n) overall.

## Deliverable

`task2/rate_limiter.py` (the only file you create):

```python
from collections.abc import Hashable, Sequence


def rejected(timestamps: Sequence[float], N: int, W: float) -> list[int]: ...


def rejected_per_client(
    requests: Sequence[tuple[Hashable, float]], N: int, W: float
) -> list[int]: ...
```

**Keep the parameter names `N` and `W` uppercase**: the brief and the hidden tests call
`rejected(ts, N=3, W=3)` with keywords. Ruff's default rules do not flag this.

## Exact behaviour

- Empty input -> `[]`.
- `N == 0` -> every request is rejected. `W == 0` -> the window `(t, t]` is empty, so every
  request is accepted when `N >= 1`. Both fall out of the algorithm; no special cases.
- `N < 0` or `W < 0` -> `ValueError`.
- Timestamps may be ints or floats.
- A timestamp lower than the previous one -> `ValueError` (Part A: across the whole list;
  Part B: per client only, because different clients may interleave in any order).
- Indices are positions in the input sequence, returned in increasing order.
- Do not mutate the input.

## Algorithm (implement exactly this)

Shared helper, used by both parts (no duplicated logic):

```python
def _admit(accepted: deque[float], t: float, N: int, W: float) -> bool:
    """Evict accepted times that fell out of (t - W, t]; accept t if room remains."""
```

- `accepted` holds the timestamps of accepted requests still inside the window, oldest
  first. Pop from the left while `accepted[0] <= t - W` (that boundary is excluded from
  the window). If `len(accepted) < N`, append `t` and return `True`, else `False`.
- Each accepted timestamp is appended once and popped at most once -> amortised O(1) per
  request, O(n) total. The deque never holds more than `N` items.
- Part A: one deque. Part B: `dict[client_id, deque]` (create lazily) plus a
  `dict[client_id, last_timestamp]` for the per-client ordering check. Note the ordering
  check must use the last *seen* timestamp, not the deque, because rejected requests are
  not stored in the deque.
- Validate `N` and `W` once in a tiny helper shared by both functions.

Complexity: O(n) time; O(N) space for Part A, O(min(n, clients x N)) for Part B.

## Done when

`pytest task2` is green, ruff is clean, and the module docstring states the approach and
complexity in 2-4 lines.
