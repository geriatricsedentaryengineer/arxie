import asyncio
import logging

import httpx

from app import cache, db
from app.config import settings
from app.jobs import enrich, ingest, trending
from app.migrate import run_migrations
from app.services.arxiv_client import ArxivClient

log = logging.getLogger("worker")


async def periodic(name: str, interval_s: float, fn, initial_delay_s: float = 0) -> None:
    await asyncio.sleep(initial_delay_s)
    while True:
        try:
            await fn()
        except Exception:
            log.exception("%s failed", name)
        await asyncio.sleep(interval_s)


async def guarded(name: str, coro) -> None:
    try:
        await coro
    except Exception:
        log.exception("%s failed; other jobs keep running and the next incremental run fills the gap", name)


async def backfill_watch(arxiv: ArxivClient) -> None:
    while True:
        flag = await cache.redis().getdel(cache.BACKFILL_FLAG)
        if flag:
            log.info("backfill requested for %s", flag)
            try:
                await ingest.backfill(arxiv, None if flag == "*" else flag)
            except Exception:
                log.exception("backfill failed")
        await asyncio.sleep(60)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await db.init_pool()
    await cache.init_redis()
    await run_migrations()
    async with httpx.AsyncClient(headers={"User-Agent": settings.user_agent}, follow_redirects=True) as http:
        arxiv = ArxivClient(http)
        await asyncio.gather(
            guarded("bootstrap", ingest.bootstrap(arxiv)),
            enrich.run_forever(http),
            periodic("incremental-ingest", 6 * 3600, lambda: ingest.incremental(arxiv), initial_delay_s=6 * 3600),
            periodic("trending", 3600, lambda: trending.refresh(arxiv), initial_delay_s=60),
            backfill_watch(arxiv),
        )


if __name__ == "__main__":
    asyncio.run(main())
