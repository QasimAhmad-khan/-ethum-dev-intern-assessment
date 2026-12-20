"""Acceptance tests for Task 2 (API Rate Limiter).

Written before the implementation; see task2/AGENTS.md for the spec they encode.
"""

import random
import time

import pytest

from rate_limiter import rejected, rejected_per_client


def brute_force(timestamps, N, W):
    """Reference: rescan every accepted request for each new one. O(n^2), obviously correct."""
    accepted, result = [], []
    for i, t in enumerate(timestamps):
        if sum(1 for a in accepted if t - W < a <= t) < N:
            accepted.append(t)
        else:
            result.append(i)
    return result


def brute_force_per_client(requests, N, W):
    by_client = {}
    for i, (client, t) in enumerate(requests):
        by_client.setdefault(client, []).append((i, t))
    result = []
    for items in by_client.values():
        rejected_local = brute_force([t for _, t in items], N, W)
        result += [items[j][0] for j in rejected_local]
    return sorted(result)


# --- Part A: examples from the brief -----------------------------------------------


def test_brief_example_one():
    assert rejected([1, 1, 1, 2, 3, 4, 5, 6], N=3, W=3) == [3, 4]


def test_brief_example_two():
    assert rejected([10, 11, 12, 13, 14, 20], N=2, W=5) == [2, 3, 4]


# --- Part A: edge cases ---------------------------------------------------------------


def test_empty_input():
    assert rejected([], N=3, W=3) == []


def test_positional_arguments_work_too():
    assert rejected([1, 1], 1, 10) == [1]


def test_zero_limit_rejects_everything():
    assert rejected([1, 2, 3], N=0, W=5) == [0, 1, 2]


def test_zero_window_accepts_everything():
    assert rejected([1, 1, 1, 1], N=1, W=0) == []


def test_burst_at_the_same_timestamp():
    assert rejected([5, 5, 5, 5], N=2, W=10) == [2, 3]


def test_window_is_open_on_the_left():
    # (3 - 3, 3] = (0, 3] excludes the request at t=0.
    assert rejected([0, 3], N=1, W=3) == []
    assert rejected([0, 2.999], N=1, W=3) == [1]


def test_rejected_requests_do_not_count_toward_the_limit():
    # If rejected requests counted, index 2 would also be rejected.
    assert rejected([0, 1, 2, 3, 4], N=1, W=2) == [1, 3]


def test_float_timestamps():
    assert rejected([0.5, 1.0, 1.4, 1.6], N=2, W=1) == [2]


def test_accepts_a_tuple_and_does_not_mutate_input():
    timestamps = [1, 1, 1, 2]
    assert rejected(tuple(timestamps), N=2, W=5) == [2, 3]
    assert rejected(timestamps, N=2, W=5) == [2, 3]
    assert timestamps == [1, 1, 1, 2]


@pytest.mark.parametrize(("n", "w"), [(-1, 3), (3, -1)])
def test_negative_limit_or_window_is_rejected(n, w):
    with pytest.raises(ValueError):
        rejected([1, 2], N=n, W=w)


def test_decreasing_timestamps_are_rejected():
    with pytest.raises(ValueError):
        rejected([1, 3, 2], N=5, W=5)


def test_matches_brute_force_on_random_inputs():
    rng = random.Random(7)
    for _ in range(1500):
        timestamps = sorted(rng.randint(0, 30) for _ in range(rng.randint(0, 40)))
        n, w = rng.randint(0, 5), rng.randint(0, 8)
        assert rejected(timestamps, N=n, W=w) == brute_force(timestamps, n, w)


# --- Part A: complexity ------------------------------------------------------------


def test_large_burst_is_linear():
    # A per-request rescan of the accepted window would be ~5 * 10^9 steps here.
    timestamps = [0] * 100_000
    start = time.perf_counter()
    result = rejected(timestamps, N=50_000, W=10)
    assert time.perf_counter() - start < 1.0
    assert result == list(range(50_000, 100_000))


def test_long_sliding_stream_is_linear():
    timestamps = list(range(100_000))
    start = time.perf_counter()
    result = rejected(timestamps, N=1_000, W=10_000)
    assert time.perf_counter() - start < 1.0
    assert len(result) == 100_000 - 10 * 1_000


# --- Part B ------------------------------------------------------------------------


def test_brief_example_per_client():
    requests = [("a", 1), ("b", 1), ("a", 2), ("a", 3), ("b", 3), ("a", 7)]
    assert rejected_per_client(requests, N=2, W=5) == [3]


def test_per_client_empty_input():
    assert rejected_per_client([], N=2, W=5) == []


def test_clients_have_independent_limits():
    requests = [("a", 1), ("a", 1), ("b", 1), ("b", 1), ("c", 1)]
    assert rejected_per_client(requests, N=1, W=10) == [1, 3]


def test_per_client_windows_expire_independently():
    requests = [("a", 0), ("b", 0), ("a", 5), ("b", 4)]
    assert rejected_per_client(requests, N=1, W=5) == [3]


def test_client_ids_can_be_any_hashable():
    requests = [(1, 0), ((2, "x"), 0), (1, 0), ((2, "x"), 0)]
    assert rejected_per_client(requests, N=1, W=1) == [2, 3]


def test_interleaved_clients_need_only_per_client_order():
    # Globally unsorted, but each client's own timestamps are non-decreasing.
    requests = [("a", 5), ("b", 1), ("a", 6), ("b", 2)]
    assert rejected_per_client(requests, N=1, W=3) == [2, 3]


def test_per_client_decreasing_timestamps_are_rejected():
    with pytest.raises(ValueError):
        rejected_per_client([("a", 5), ("b", 1), ("a", 4)], N=5, W=5)


@pytest.mark.parametrize(("n", "w"), [(-1, 3), (3, -1)])
def test_per_client_negative_limit_or_window_is_rejected(n, w):
    with pytest.raises(ValueError):
        rejected_per_client([("a", 1)], N=n, W=w)


def test_single_client_matches_part_a():
    rng = random.Random(11)
    timestamps = sorted(rng.randint(0, 100) for _ in range(300))
    requests = [("only", t) for t in timestamps]
    assert rejected_per_client(requests, N=4, W=6) == rejected(timestamps, N=4, W=6)


def test_per_client_matches_brute_force_on_random_inputs():
    rng = random.Random(13)
    for _ in range(800):
        timestamps = sorted(rng.randint(0, 30) for _ in range(rng.randint(0, 40)))
        requests = [(rng.choice("abcd"), t) for t in timestamps]
        n, w = rng.randint(0, 4), rng.randint(0, 8)
        assert rejected_per_client(requests, N=n, W=w) == brute_force_per_client(requests, n, w)


def test_per_client_scale_is_linear():
    rng = random.Random(17)
    requests = [(f"client-{rng.randrange(10_000)}", t // 10) for t in range(100_000)]
    start = time.perf_counter()
    rejected_per_client(requests, N=3, W=60)
    assert time.perf_counter() - start < 1.0
