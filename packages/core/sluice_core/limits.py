"""Counters with an expiry. Memory for one process (tests, local runs); Redis when the API runs as several processes."""
import time
from typing import Any, Protocol


class Limiter(Protocol):
    def get(self, key: str) -> int: ...
    def incr(self, key: str, ttl: int) -> int: ...


class MemoryLimiter:
    def __init__(self, clock=time.monotonic):
        self._clock, self._d = clock, {}

    def get(self, key: str) -> int:
        v = self._d.get(key)
        if v is None or v[1] <= self._clock():
            self._d.pop(key, None)
            return 0
        return v[0]

    def incr(self, key: str, ttl: int) -> int:
        n = self.get(key)
        # the expiry is set by the first hit and not pushed back by later ones
        self._d[key] = (n + 1, self._d[key][1] if n else self._clock() + ttl)
        return n + 1


class RedisLimiter:
    """Takes any client with get/incr/expire (redis.Redis, or a fake in tests). Keys are namespaced so they cannot clash."""

    def __init__(self, client: Any, prefix: str = "sluice:limit:"):
        self.r, self.prefix = client, prefix

    def get(self, key: str) -> int:
        return int(self.r.get(self.prefix + key) or 0)

    def incr(self, key: str, ttl: int) -> int:
        n = int(self.r.incr(self.prefix + key))
        if n == 1:
            self.r.expire(self.prefix + key, ttl)
        return n


def limiter_from_url(url: str | None) -> Limiter:
    """No URL means memory. A URL that cannot be reached fails at start-up, not on the first visitor."""
    if not url:
        return MemoryLimiter()
    import redis  # noqa: PLC0415 - only when Redis is configured
    client = redis.Redis.from_url(url, socket_timeout=2)
    client.ping()
    return RedisLimiter(client)
