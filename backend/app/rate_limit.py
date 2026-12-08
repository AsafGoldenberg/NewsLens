import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


class RateLimiter:
    """A small in-memory sliding-window limit per client IP, used as a FastAPI dependency.

    It lives in one process: with several workers or servers, or behind a proxy
    that hides the client IP, use a shared store (e.g. Redis) instead.
    """

    def __init__(self, max_requests: int, window_seconds: float, clock=time.monotonic):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def __call__(self, request: Request) -> None:
        if self.max_requests <= 0:
            return  # limit disabled

        key = request.client.host if request.client else "unknown"
        now = self._clock()
        hits = self._hits[key]

        while hits and now - hits[0] >= self.window_seconds:
            hits.popleft()

        if len(hits) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - hits[0])) + 1)
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please wait a moment and try again.",
                headers={"Retry-After": str(retry_after)},
            )

        hits.append(now)

        if len(self._hits) > 10_000:
            self._forget_idle_clients(now)

    def _forget_idle_clients(self, now: float) -> None:
        """Drop clients with no recent requests, so memory can't grow without bound."""
        idle = [
            key
            for key, hits in self._hits.items()
            if not hits or now - hits[-1] >= self.window_seconds
        ]
        for key in idle:
            del self._hits[key]

    def reset(self) -> None:
        self._hits.clear()
