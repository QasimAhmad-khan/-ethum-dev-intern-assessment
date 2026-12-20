"""Find rejected API request indices with deque-based sliding windows.

At time t, only accepted requests in the left-open window (t - W, t] count.
Each timestamp is appended and popped at most once, so time is O(n).
Space is O(N) per window, plus O(clients) for Part B.
"""

from collections import deque
from collections.abc import Hashable, Sequence


def _validate(N: int, W: float) -> None:
    """Raise ValueError unless N and W are both nonnegative."""
    if N < 0 or W < 0:
        raise ValueError("N and W must be nonnegative")


def _admit(accepted: deque[float], t: float, N: int, W: float) -> bool:
    """Expire old timestamps and admit a request if the window has room.

    Args:
        accepted: Timestamps of prior admissions, oldest first. Updated in place.
        t: The incoming request timestamp.
        N: The maximum number of admissions within the window.
        W: The window duration in seconds.

    Returns:
        True if the request was admitted, otherwise False.
    """
    cutoff = t - W
    # The left edge is excluded, so timestamps exactly at the cutoff also expire.
    while accepted and accepted[0] <= cutoff:
        accepted.popleft()
    # Rejected requests are never stored, so retries cannot extend a client's lockout.
    if len(accepted) >= N:
        return False
    accepted.append(t)
    return True


def rejected(timestamps: Sequence[float], N: int, W: float) -> list[int]:
    """Find requests rejected by a single rate limit.

    Args:
        timestamps: Request timestamps in nondecreasing order, in seconds.
        N: The maximum number of admissions within the window.
        W: The window duration in seconds.

    Returns:
        The rejected request indices in input order.

    Raises:
        ValueError: If N or W is negative or the timestamps decrease.
    """
    _validate(N, W)
    accepted: deque[float] = deque()
    result: list[int] = []
    previous: float | None = None
    for i, t in enumerate(timestamps):
        if previous is not None and t < previous:
            raise ValueError("timestamps must be nondecreasing")
        previous = t
        if not _admit(accepted, t, N, W):
            result.append(i)
    return result


def rejected_per_client(requests: Sequence[tuple[Hashable, float]], N: int, W: float) -> list[int]:
    """Find requests rejected by independent per-client rate limits.

    Args:
        requests: Client ID and timestamp pairs in nondecreasing order per client.
        N: The maximum number of admissions within each client's window.
        W: The window duration in seconds.

    Returns:
        The rejected request indices in input order.

    Raises:
        ValueError: If N or W is negative or any client's timestamps decrease.
    """
    _validate(N, W)
    windows: dict[Hashable, deque[float]] = {}
    last_seen: dict[Hashable, float] = {}
    result: list[int] = []
    for i, (client, t) in enumerate(requests):
        previous = last_seen.get(client)
        if previous is None:
            windows[client] = deque()
        elif t < previous:
            raise ValueError("timestamps must be nondecreasing per client")
        # last_seen records every request, accepted or not, so per-client ordering
        # checks catch out-of-order timestamps even after a rejection.
        last_seen[client] = t
        if not _admit(windows[client], t, N, W):
            result.append(i)
    return result
