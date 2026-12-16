"""A rate limiter shipped as a library, not a service (ADR 0001).

Each caller (the gateway, or a service's middleware) imports this module and
talks to Redis directly: one network hop per check. All read-decide-write logic
runs inside Redis as a Lua script, so concurrent callers cannot race
(see README section 10).

Usage::

    from limiter import RateLimiter, connect

    limiter = RateLimiter(connect("redis://localhost:6379/0", timeout_ms=50))

    d = limiter.token_bucket("key:abc123:GET /search", capacity=20, refill_per_sec=100 / 60)
    if not d.allowed:
        return 429, d.headers()
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

log = logging.getLogger(__name__)

_LUA_DIR = Path(__file__).parent / "lua"
_SCRIPTS = ("token_bucket", "fixed_window", "sliding_window_log", "sliding_window_counter")


def connect(url: str, *, timeout_ms: int = 50) -> redis.Redis:
    """A Redis client fit for the hot path: one attempt, short timeouts, no retries.

    redis-py's defaults retry a failed command 10 times with backoff, which
    turned a 50 ms fail-open into a stall of about 5 s per request (README section 10).
    """
    t = timeout_ms / 1000
    return redis.Redis.from_url(
        url, socket_timeout=t, socket_connect_timeout=t, retry=Retry(NoBackoff(), 0)
    )


@dataclass(frozen=True)
class Decision:
    """The outcome of one check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_ms: int
    reset_ms: int
    degraded: bool = False
    """True when Redis could not be reached and the fail-open/closed policy decided."""

    def headers(self) -> dict[str, str]:
        """Response headers. Reset and Retry-After are in seconds from now."""
        h = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(math.ceil(self.reset_ms / 1000)),
        }
        if not self.allowed:
            h["Retry-After"] = str(max(1, math.ceil(self.retry_after_ms / 1000)))
        return h


class RateLimiter:
    """Runs the limiter scripts on one Redis (or a Redis Cluster client).

    ``fail_open=True`` (the default, ADR 0004) allows requests when Redis is
    unreachable: an outage of the limiter must not become an outage of the API.
    Build the client with :func:`connect`, because every request waits for it.

    After a Redis error the limiter stops calling Redis for ``breaker_cooldown_s``
    and answers from the failure policy at once (a circuit breaker), so during an
    outage requests do not each wait for a timeout. The first call after the
    cooldown tries Redis again.
    """

    def __init__(
        self,
        client: redis.Redis,
        *,
        prefix: str = "rl",
        fail_open: bool = True,
        breaker_cooldown_s: float = 1.0,
    ) -> None:
        self._prefix = prefix
        self._fail_open = fail_open
        self._cooldown = breaker_cooldown_s
        self._skip_until = 0.0     # monotonic time; a float write is atomic enough for a hint
        # register_script sends EVALSHA and reloads the script on NOSCRIPT
        # (after a Redis restart or failover), so the body is not resent each call.
        self._scripts = {
            name: client.register_script((_LUA_DIR / f"{name}.lua").read_text(encoding="utf-8"))
            for name in _SCRIPTS
        }

    def key(self, identity: str, algorithm: str) -> str:
        """``rl:{identity}:algorithm``. The braces are a Cluster hash tag: every
        key of one identity lands in the same slot."""
        return f"{self._prefix}:{{{identity}}}:{algorithm}"

    def token_bucket(self, identity: str, *, capacity: int, refill_per_sec: float, cost: int = 1) -> Decision:
        """Default algorithm: bursts up to ``capacity``, sustained ``refill_per_sec``."""
        _check(capacity > 0 and refill_per_sec > 0, "capacity and refill_per_sec must be positive")
        _check(1 <= cost <= capacity, "cost must be between 1 and capacity")
        return self._run("token_bucket", identity, capacity, [capacity, refill_per_sec, cost])

    def fixed_window(self, identity: str, *, limit: int, window_ms: int, cost: int = 1) -> Decision:
        """For quotas whose window is the business rule (a daily quota)."""
        _check(limit > 0 and window_ms > 0, "limit and window_ms must be positive")
        _check(1 <= cost <= limit, "cost must be between 1 and limit")
        return self._run("fixed_window", identity, limit, [limit, window_ms, cost])

    def sliding_log(self, identity: str, *, limit: int, window_ms: int) -> Decision:
        """Exact; memory grows with ``limit``. For small limits such as logins."""
        _check(limit > 0 and window_ms > 0, "limit and window_ms must be positive")
        return self._run("sliding_window_log", identity, limit, [limit, window_ms, uuid.uuid4().hex])

    def sliding_counter(self, identity: str, *, limit: int, window_ms: int, cost: int = 1) -> Decision:
        """Close to exact per-window limits in three small fields."""
        _check(limit > 0 and window_ms > 0, "limit and window_ms must be positive")
        _check(1 <= cost <= limit, "cost must be between 1 and limit")
        return self._run("sliding_window_counter", identity, limit, [limit, window_ms, cost])

    def _run(self, script: str, identity: str, limit: int, args: list) -> Decision:
        if time.monotonic() < self._skip_until:
            return self._degraded(limit)
        try:
            allowed, remaining, retry_after, reset = self._scripts[script](
                keys=[self.key(identity, script)], args=args
            )
        except redis.RedisError as exc:
            self._skip_until = time.monotonic() + self._cooldown
            log.warning("rate limiter degraded (%s); failing %s for %.1fs",
                        exc, "open" if self._fail_open else "closed", self._cooldown)
            return self._degraded(limit)
        return Decision(bool(allowed), limit, int(remaining), int(retry_after), int(reset))

    def _degraded(self, limit: int) -> Decision:
        if self._fail_open:
            return Decision(True, limit, limit, 0, 0, degraded=True)
        return Decision(False, limit, 0, 1000, 1000, degraded=True)


def _check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)
