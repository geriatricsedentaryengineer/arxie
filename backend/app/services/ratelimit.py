import asyncio
import time
from contextlib import asynccontextmanager

from app.config import settings


class SerialRateLimiter:
    """One request at a time, with a minimum gap between the end of one and the start of the next."""

    def __init__(self, min_interval_s: float):
        self.min_interval_s = min_interval_s
        self._lock = asyncio.Lock()
        self._last_end = 0.0

    @asynccontextmanager
    async def slot(self):
        async with self._lock:
            delay = self._last_end + self.min_interval_s - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                yield
            finally:
                self._last_end = time.monotonic()


ARXIV_LIMITER = SerialRateLimiter(settings.arxiv_min_interval_s)
