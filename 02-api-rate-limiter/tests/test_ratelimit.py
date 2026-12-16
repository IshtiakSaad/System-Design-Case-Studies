"""Correctness tests against a real Redis (>= 5).

    docker run -d --rm -p 6379:6379 redis:7-alpine
    pytest            # or REDIS_URL=redis://host:port/db pytest

Uses database 15 by default and flushes it before each test.
"""

import os
import threading
import time

import pytest
import redis

from limiter import RateLimiter, connect

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/15")


@pytest.fixture
def r():
    client = redis.Redis.from_url(REDIS_URL)
    try:
        client.ping()
    except redis.ConnectionError:
        pytest.skip(f"no Redis at {REDIS_URL}")
    client.flushdb()
    yield client
    client.flushdb()


@pytest.fixture
def rl(r):
    return RateLimiter(r)


def burst(fn, n):
    return [fn() for _ in range(n)]


def redis_ms(r):
    sec, usec = r.time()
    return sec * 1000 + usec // 1000


# --- token bucket -----------------------------------------------------------

def test_token_bucket_allows_burst_up_to_capacity_then_rejects(rl):
    ds = burst(lambda: rl.token_bucket("u1", capacity=5, refill_per_sec=1), 7)
    assert [d.allowed for d in ds] == [True] * 5 + [False] * 2
    assert [d.remaining for d in ds[:5]] == [4, 3, 2, 1, 0]
    # Empty bucket at 1 token/s: the next token is about 1 s away.
    assert 900 <= ds[-1].retry_after_ms <= 1000
    assert ds[-1].headers()["Retry-After"] == "1"


def test_token_bucket_refills_lazily(rl):
    burst(lambda: rl.token_bucket("u1", capacity=10, refill_per_sec=20), 10)
    assert not rl.token_bucket("u1", capacity=10, refill_per_sec=20).allowed
    time.sleep(0.25)                                   # 20/s * 0.25 s = 5 tokens
    allowed = sum(rl.token_bucket("u1", capacity=10, refill_per_sec=20).allowed for _ in range(10))
    assert allowed in (5, 6)                           # 6 if a little extra time passed


def test_token_bucket_never_exceeds_capacity_after_idle(rl):
    rl.token_bucket("u1", capacity=3, refill_per_sec=100)
    time.sleep(0.2)                                    # would be 20 tokens without the cap
    allowed = sum(rl.token_bucket("u1", capacity=3, refill_per_sec=100).allowed for _ in range(10))
    assert allowed <= 4                                # 3, plus maybe one refilled during the loop


def test_token_bucket_cost(rl):
    assert rl.token_bucket("u1", capacity=10, refill_per_sec=0.01, cost=7).allowed
    d = rl.token_bucket("u1", capacity=10, refill_per_sec=0.01, cost=7)
    assert not d.allowed and d.remaining == 3


def test_token_bucket_key_expires_once_full(rl, r):
    rl.token_bucket("u1", capacity=10, refill_per_sec=10)
    ttl = r.pttl(rl.key("u1", "token_bucket"))
    # 1 token short of full at 10 tokens/s = 100 ms, plus a 1000 ms margin.
    assert 1000 < ttl <= 1100


# --- fixed window ------------------------------------------------------------

def test_fixed_window_limits_and_ignores_rejected_requests(rl, r):
    ds = burst(lambda: rl.fixed_window("u1", limit=3, window_ms=60_000), 6)
    assert [d.allowed for d in ds] == [True, True, True, False, False, False]
    assert int(r.get(rl.key("u1", "fixed_window"))) == 3   # rejections did not count


def test_fixed_window_resets_after_window(rl):
    burst(lambda: rl.fixed_window("u1", limit=2, window_ms=200), 2)
    assert not rl.fixed_window("u1", limit=2, window_ms=200).allowed
    time.sleep(0.25)
    assert rl.fixed_window("u1", limit=2, window_ms=200).allowed


def test_fixed_window_repairs_counter_without_expiry(rl, r):
    r.set(rl.key("u1", "fixed_window"), 5)             # e.g. written by buggy older code
    d = rl.fixed_window("u1", limit=5, window_ms=1000)
    assert not d.allowed
    assert 0 < r.pttl(rl.key("u1", "fixed_window")) <= 1000


# --- sliding window log ------------------------------------------------------

def test_sliding_log_is_exact_and_frees_slot_when_oldest_leaves(rl):
    first = rl.sliding_log("u1", limit=3, window_ms=400)
    time.sleep(0.2)
    burst(lambda: rl.sliding_log("u1", limit=3, window_ms=400), 2)
    d = rl.sliding_log("u1", limit=3, window_ms=400)
    assert first.allowed and not d.allowed
    assert 0 < d.retry_after_ms <= 200                 # the first entry leaves ~400 ms after it arrived
    time.sleep(d.retry_after_ms / 1000 + 0.02)
    assert rl.sliding_log("u1", limit=3, window_ms=400).allowed    # exactly one slot freed
    assert not rl.sliding_log("u1", limit=3, window_ms=400).allowed


# --- sliding window counter --------------------------------------------------

def test_sliding_counter_limits_within_one_window(rl):
    ds = burst(lambda: rl.sliding_counter("u1", limit=5, window_ms=60_000), 7)
    assert sum(d.allowed for d in ds) == 5


def test_sliding_counter_weights_previous_window(rl, r):
    # Pretend the previous window had 80 requests, then see how many more fit.
    window = 60_000
    now = redis_ms(r)
    win = now // window
    r.hset(rl.key("u1", "sliding_window_counter"), mapping={"win": win - 1, "curr": 80, "prev": 0})
    into = now - win * window
    expected = int(100 - 80 * (window - into) / window)    # floor of the room left
    allowed = sum(rl.sliding_counter("u1", limit=100, window_ms=window).allowed for _ in range(120))
    assert abs(allowed - expected) <= 1


# --- atomicity under concurrency ---------------------------------------------

@pytest.mark.parametrize("algorithm", ["token_bucket", "fixed_window", "sliding_log", "sliding_counter"])
def test_no_overshoot_under_concurrency(r, algorithm):
    """20 threads x 25 calls race for 100 slots: exactly 100 must win."""
    calls = {
        "token_bucket": lambda rl: rl.token_bucket("hot", capacity=100, refill_per_sec=0.001),
        "fixed_window": lambda rl: rl.fixed_window("hot", limit=100, window_ms=60_000),
        "sliding_log": lambda rl: rl.sliding_log("hot", limit=100, window_ms=60_000),
        "sliding_counter": lambda rl: rl.sliding_counter("hot", limit=100, window_ms=60_000),
    }
    allowed = 0
    lock = threading.Lock()

    def worker():
        nonlocal allowed
        rl = RateLimiter(redis.Redis.from_url(REDIS_URL))   # one client per thread, like separate servers
        n = sum(calls[algorithm](rl).allowed for _ in range(25))
        with lock:
            allowed += n

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert allowed == 100


# --- failure policy ----------------------------------------------------------

DEAD = "redis://10.255.255.1:6379/0"     # non-routable: connections hang until the timeout


def timed(fn):
    t = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - t


def test_fails_open_quickly_when_redis_unreachable():
    # Regression (README section 10): redis-py's default retries made this take ~4.7 s.
    rl = RateLimiter(connect(DEAD, timeout_ms=50))
    d, took = timed(lambda: rl.token_bucket("u1", capacity=5, refill_per_sec=1))
    assert d.allowed and d.degraded
    assert took < 0.5


def test_breaker_skips_redis_during_cooldown():
    rl = RateLimiter(connect(DEAD, timeout_ms=50), breaker_cooldown_s=5)
    rl.token_bucket("u1", capacity=5, refill_per_sec=1)                    # pays the timeout once
    d, took = timed(lambda: rl.token_bucket("u1", capacity=5, refill_per_sec=1))
    assert d.allowed and d.degraded
    assert took < 0.005                                                     # no network call at all


def test_breaker_retries_redis_after_cooldown(r):
    rl = RateLimiter(r, breaker_cooldown_s=0.1)
    rl._skip_until = time.monotonic() + 0.1                                 # as if Redis had just failed
    assert rl.token_bucket("u1", capacity=5, refill_per_sec=1).degraded
    time.sleep(0.15)
    d = rl.token_bucket("u1", capacity=5, refill_per_sec=1)
    assert d.allowed and not d.degraded and d.remaining == 4


def test_fails_closed_when_configured():
    rl = RateLimiter(connect(DEAD, timeout_ms=50), fail_open=False)
    d = rl.token_bucket("u1", capacity=5, refill_per_sec=1)
    assert not d.allowed and d.degraded
    assert d.headers()["Retry-After"] == "1"


def test_survives_script_cache_flush(rl, r):
    # After a Redis restart or failover the server has no cached scripts:
    # EVALSHA returns NOSCRIPT, and the client must reload and carry on.
    assert rl.token_bucket("u1", capacity=5, refill_per_sec=1).allowed
    r.script_flush()
    d = rl.token_bucket("u1", capacity=5, refill_per_sec=1)
    assert d.allowed and not d.degraded and d.remaining == 3


def test_rejects_invalid_arguments(rl):
    with pytest.raises(ValueError):
        rl.token_bucket("u1", capacity=5, refill_per_sec=0)
    with pytest.raises(ValueError):
        rl.fixed_window("u1", limit=5, window_ms=1000, cost=6)
