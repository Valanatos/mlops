"""Local budgets for a single gateway. Each admission is atomic across user and tenant."""
import asyncio
import math
import threading
from collections import Counter, OrderedDict, deque
from contextlib import asynccontextmanager
from time import monotonic
from fastapi import HTTPException


class Budget:
    # (per minute, burst). Authentication and chat ownership precede charging.
    rules = {
        "message": ((20, 5), (80, 20)),
        "tokens": ((40000, 40000), (160000, 160000)),
        "utility": ((60, 30), (240, 120)),
        "rebuild": ((2, 1), (6, 3)),
        "confirm": ((12, 4), (48, 16)),
    }

    def __init__(self, clock=monotonic):
        self.clock = clock
        self.buckets = {}
        self.lock = threading.Lock()
        self.counters = Counter()
        self.sweep = clock()

    def charge(self, u, kind, amount=1):
        keys = (u.owner, f"{u.space}:{u.tenant_id}")
        with self.lock:
            now = self.clock()
            if now - self.sweep > 120:
                self.buckets = {k:v for k,v in self.buckets.items() if now - v[0] < 180}
                self.sweep = now
            updates = {}
            retry = 0
            limit = ""
            for i, (key, (rpm, burst)) in enumerate(zip(keys, self.rules[kind])):
                k = kind, key
                last, remaining = self.buckets.get(k, (now, burst))
                remaining = min(burst, remaining + (now-last)*rpm/60)
                after = remaining - amount
                if after < 0 and -after*60/rpm > retry:
                    retry = -after*60/rpm
                    limit = "tenant" if i else "user"
                updates[k] = (now, min(burst, after))
            if retry:
                self.counters["rate_limit_hits"] += 1
                self.counters[kind + "_" + limit] += 1
                raise HTTPException(429, f"limit_{kind}_{limit}", headers={"Retry-After": str(math.ceil(retry))})
            self.buckets.update(updates)

    def note(self, key, amount=1):
        with self.lock:
            self.counters[key] += amount

    def snapshot(self):
        with self.lock:
            c = dict(self.counters)
            n = c.get("classified", 0)
            return {**c, "offtopic_rate": c.get("off_topic", 0)/n if n else 0,
                    "rate_limit_hits": c.get("rate_limit_hits", 0)}


budget = Budget()


class FairPool:
    """FIFO per principal, prefer the least occupied, rotate ties. One event loop."""
    def __init__(self, size):
        self.size = size
        self.used = Counter()
        self.waiting = OrderedDict()

    def dispatch(self):
        while self.waiting and sum(self.used.values()) < self.size:
            owner = min(self.waiting, key=lambda k:self.used[k])
            queue = self.waiting.pop(owner)
            future = queue.popleft()
            if queue:
                self.waiting[owner] = queue
            if not future.cancelled():
                self.used[owner] += 1
                future.set_result(True)

    @asynccontextmanager
    async def slot(self, owner):
        future = asyncio.get_running_loop().create_future()
        self.waiting.setdefault(owner, deque()).append(future)
        self.dispatch()
        try:
            await future
            yield
        finally:
            # Cancellation may arrive between grant and resumption.
            if future.done() and not future.cancelled():
                self.used[owner] -= 1
                if not self.used[owner]:
                    del self.used[owner]
            elif owner in self.waiting:
                queue = self.waiting[owner]
                if future in queue:
                    queue.remove(future)
                if not queue:
                    del self.waiting[owner]
            self.dispatch()
