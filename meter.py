"""What the running service measures about itself, for the live charts: answer times, lines and
denials per second, memory and CPU. Kept in memory for a few minutes; never written anywhere.
It holds addresses and numbers only, no claim content."""
from __future__ import annotations

import math
import threading
import time
from collections import deque

WINDOW = 300          # seconds kept
KEEP = 5000           # latest answer times kept per endpoint


def percentile(values, share: float) -> float | None:
    """Nearest rank, in milliseconds: a value that was really measured."""
    ordered = sorted(values)
    return round(ordered[math.ceil(share * len(ordered)) - 1] * 1000, 1) if ordered else None


class Meter:
    def __init__(self, clock=time.time):
        self._clock, self._lock = clock, threading.Lock()
        self._seconds: dict[int, dict] = {}
        self._endpoints: dict[tuple[str, str], dict] = {}
        self._started = clock()

    def _second(self) -> dict:
        now = int(self._clock())
        if now not in self._seconds:
            for old in [t for t in self._seconds if t <= now - WINDOW]:
                del self._seconds[old]
            self._seconds[now] = {"times": [], "errors": 0, "lines": 0, "denied": 0, "memory_mb": None, "cpu": None}
        return self._seconds[now]

    def record(self, method: str, route: str, status: int, seconds: float) -> None:
        with self._lock:
            second = self._second()
            second["times"].append(seconds)
            second["errors"] += status >= 500
            e = self._endpoints.setdefault((method, route), {"times": deque(maxlen=KEEP), "count": 0, "errors": 0, "refused": 0})
            e["times"].append(seconds)
            e["count"] += 1
            e["errors"] += status >= 500
            e["refused"] += 400 <= status < 500

    def lines(self, count: int, denied: int) -> None:
        with self._lock:
            second = self._second()
            second["lines"] += count
            second["denied"] += denied

    def sample(self, memory_mb: float, cpu: float) -> None:
        with self._lock:
            self._second().update(memory_mb=round(memory_mb, 1), cpu=round(cpu, 1))

    def report(self, window: int = WINDOW) -> dict:
        with self._lock:
            now = int(self._clock())
            seconds = [(t, {**s, "times": list(s["times"])}) for t, s in sorted(self._seconds.items()) if t > now - window]
            endpoints = [(key, {**e, "times": list(e["times"])}) for key, e in self._endpoints.items()]
        every = [x for _, s in seconds for x in s["times"]]
        return {
            "now": now, "window_s": window, "running_s": round(self._clock() - self._started),
            "totals": {"requests": len(every), "errors": sum(s["errors"] for _, s in seconds), "lines": sum(s["lines"] for _, s in seconds),
                       "denied": sum(s["denied"] for _, s in seconds), "p50_ms": percentile(every, .5), "p95_ms": percentile(every, .95)},
            "seconds": [{"t": t, "requests": len(s["times"]), "errors": s["errors"], "p50_ms": percentile(s["times"], .5), "p95_ms": percentile(s["times"], .95),
                         "lines": s["lines"], "denied": s["denied"], "memory_mb": s["memory_mb"], "cpu": s["cpu"]} for t, s in seconds],
            "endpoints": sorted(({"method": m, "route": r, "count": e["count"], "errors": e["errors"], "refused": e["refused"],
                                  **{f"p{p}_ms": percentile(e["times"], p / 100) for p in (50, 95, 99)}} for (m, r), e in endpoints),
                                key=lambda e: (-e["count"], e["route"]))}
