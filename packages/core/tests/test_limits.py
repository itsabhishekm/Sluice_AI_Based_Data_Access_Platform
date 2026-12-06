from sluice_core.limits import MemoryLimiter, RedisLimiter


class FakeRedis:
    def __init__(self):
        self.d, self.ttl = {}, {}

    def get(self, k):
        return self.d.get(k)

    def incr(self, k):
        self.d[k] = int(self.d.get(k, 0)) + 1
        return self.d[k]

    def expire(self, k, t):
        self.ttl[k] = t


def test_memory_counts_and_expires():
    now = [0.0]
    m = MemoryLimiter(clock=lambda: now[0])
    assert m.get("a") == 0 and m.incr("a", 10) == 1 and m.incr("a", 10) == 2 and m.get("a") == 2
    now[0] = 9
    m.incr("a", 10)
    assert m.get("a") == 3                      # later hits do not push the expiry back
    now[0] = 10.5
    assert m.get("a") == 0 and m.incr("a", 10) == 1


def test_redis_sets_the_expiry_once_and_namespaces_keys():
    r = FakeRedis()
    lim = RedisLimiter(r)
    assert lim.get("v") == 0 and lim.incr("v", 60) == 1 and lim.incr("v", 60) == 2 and lim.get("v") == 2
    assert list(r.d) == ["sluice:limit:v"] and r.ttl == {"sluice:limit:v": 60}
