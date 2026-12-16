"""Experiments behind README section 8. Prints the numbers; it does not judge them.

    REDIS_URL=redis://localhost:6379/15 python experiments/run_experiments.py

E1  read-compare-write race vs the atomic Lua script
E2  window-edge burst for each algorithm
E3  latency of one check, against a bare PING (the cost of the hop)
E4  Redis memory per active key, for each algorithm
E6  how long a check takes when Redis is down (fail open)

E5 (server-side throughput) uses redis-benchmark; see experiments/throughput.sh.
"""

import os
import statistics
import sys
import threading
import time
from pathlib import Path

import redis

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from limiter import RateLimiter, connect  # noqa: E402

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/15")
r = redis.Redis.from_url(REDIS_URL)
rl = RateLimiter(r)


def redis_ms():
    sec, usec = r.time()
    return sec * 1000 + usec / 1000


def race(check, threads=20, calls=25):
    allowed, lock = 0, threading.Lock()

    def worker():
        nonlocal allowed
        n = sum(check() for _ in range(calls))
        with lock:
            allowed += n

    ts = [threading.Thread(target=worker) for _ in range(threads)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return allowed


def e1_race(trials=5):
    print("\n## E1: 20 threads x 25 calls, limit 100")

    def naive():
        # The bug from the lecture's "count++, then check": read, decide, write.
        c = int(r.get("naive") or 0)
        if c < 100:
            r.incr("naive")
            return True
        return False

    for name, reset, check in [
        ("naive GET-then-INCR", lambda: r.delete("naive"), naive),
        ("Lua fixed window", lambda: r.flushdb(), lambda: rl.fixed_window("hot", limit=100, window_ms=60_000).allowed),
        ("Lua token bucket", lambda: r.flushdb(), lambda: rl.token_bucket("hot", capacity=100, refill_per_sec=0.001).allowed),
    ]:
        results = []
        for _ in range(trials):
            reset()
            results.append(race(check))
        print(f"| {name} | {results} |")


def e2_edge_burst():
    print("\n## E2: limit 10 per 1 s; 1 request at t=0, 20 at t=0.90 s, 20 at t=1.05 s")
    checks = {
        "fixed window": lambda: rl.fixed_window("edge", limit=10, window_ms=1000).allowed,
        "token bucket (cap 10, 10/s)": lambda: rl.token_bucket("edge", capacity=10, refill_per_sec=10).allowed,
        "sliding log": lambda: rl.sliding_log("edge", limit=10, window_ms=1000).allowed,
        "sliding counter": lambda: rl.sliding_counter("edge", limit=10, window_ms=1000).allowed,
    }
    for name, check in checks.items():
        r.flushdb()
        while not 10 <= redis_ms() % 1000 < 30:       # align t=0 to the sliding counter's window
            time.sleep(0.001)
        t0 = time.perf_counter()
        check()
        time.sleep(max(0, t0 + 0.90 - time.perf_counter()))
        a = sum(check() for _ in range(20))
        time.sleep(max(0, t0 + 1.05 - time.perf_counter()))
        b = sum(check() for _ in range(20))
        print(f"| {name} | {a} | {b} | {a + b} |")


def e3_latency(n=5000):
    print(f"\n## E3: {n} sequential calls from the host, milliseconds")

    def measure(fn):
        samples = []
        for i in range(n):
            t = time.perf_counter()
            fn(i)
            samples.append((time.perf_counter() - t) * 1000)
        samples.sort()
        return samples[n // 2], samples[int(n * 0.99)]

    r.flushdb()
    rows = {
        "PING (the hop alone)": lambda i: r.ping(),
        "token bucket": lambda i: rl.token_bucket(f"k{i % 1000}", capacity=100, refill_per_sec=10),
        "fixed window": lambda i: rl.fixed_window(f"k{i % 1000}", limit=100, window_ms=60_000),
        "sliding counter": lambda i: rl.sliding_counter(f"k{i % 1000}", limit=100, window_ms=60_000),
        "sliding log": lambda i: rl.sliding_log(f"k{i % 1000}", limit=100, window_ms=60_000),
    }
    for name, fn in rows.items():
        p50, p99 = measure(fn)
        print(f"| {name} | {p50:.3f} | {p99:.3f} |")


def e4_memory(keys=100_000, log_keys=2_000, log_entries=100):
    print("\n## E4: Redis used_memory per active key, bytes (key names like rl:{key:0001234}:token_bucket)")

    def fill(script_call, count):
        pipe = r.pipeline(transaction=False)
        for i in range(count):
            script_call(pipe, i)
            if i % 1000 == 999:
                pipe.execute()
        pipe.execute()

    s = rl._scripts
    cases = {
        "fixed window": lambda p, i: s["fixed_window"](keys=[rl.key(f"key:{i:07d}", "fixed_window")], args=[100, 600_000, 1], client=p),
        "token bucket": lambda p, i: s["token_bucket"](keys=[rl.key(f"key:{i:07d}", "token_bucket")], args=[100, 0.01, 1], client=p),
        "sliding counter": lambda p, i: s["sliding_window_counter"](keys=[rl.key(f"key:{i:07d}", "sliding_window_counter")], args=[100, 600_000, 1], client=p),
    }
    for name, call in cases.items():
        r.flushdb()
        time.sleep(0.2)
        before = r.info("memory")["used_memory"]
        fill(call, keys)
        after = r.info("memory")["used_memory"]
        print(f"| {name} | {(after - before) / keys:.0f} |")

    r.flushdb()
    time.sleep(0.2)
    before = r.info("memory")["used_memory"]
    for i in range(log_keys):
        pipe = r.pipeline(transaction=False)
        for _ in range(log_entries):
            s["sliding_window_log"](keys=[rl.key(f"key:{i:07d}", "sliding_window_log")], args=[log_entries, 600_000, os.urandom(16).hex()], client=pipe)
        pipe.execute()
    after = r.info("memory")["used_memory"]
    print(f"| sliding log ({log_entries} entries) | {(after - before) / log_keys:.0f} |")


def e6_fail_open(n=20):
    print("\n## E6: checks with Redis unreachable (10.255.255.1, a black hole), milliseconds")
    print("| client | first check | median of next checks | allowed |")
    url = "redis://10.255.255.1:6379/0"
    setups = {
        # Before the fix: 50 ms socket timeouts, but the retry policy redis.Redis(host=...)
        # gives its connections (redis-py 8.2: 10 retries, backoff capped at 1 s).
        # Redis.from_url(...) happens to give 0 retries, so the constructor decides.
        "redis-py defaults + 50 ms timeouts, no breaker": lambda: RateLimiter(
            redis.Redis(host="10.255.255.1", socket_timeout=0.05, socket_connect_timeout=0.05), breaker_cooldown_s=0),
        "connect() (no retries), no breaker": lambda: RateLimiter(connect(url, timeout_ms=50), breaker_cooldown_s=0),
        "connect() + 1 s breaker": lambda: RateLimiter(connect(url, timeout_ms=50), breaker_cooldown_s=1),
    }
    for name, make in setups.items():
        dead = make()
        times, allowed = [], 0
        for _ in range(n if "defaults" not in name else 3):    # the slow case takes seconds per call
            t = time.perf_counter()
            d = dead.token_bucket("u", capacity=10, refill_per_sec=1)
            times.append((time.perf_counter() - t) * 1000)
            allowed += d.allowed and d.degraded
        print(f"| {name} | {times[0]:.1f} | {statistics.median(times[1:]):.2f} | {allowed}/{len(times)} |")


if __name__ == "__main__":
    import logging
    logging.disable(logging.WARNING)
    info = r.info("server")
    print(f"Redis {info['redis_version']} at {REDIS_URL}")
    e1_race()
    e2_edge_burst()
    e3_latency()
    e4_memory()
    e6_fail_open()
    r.flushdb()
