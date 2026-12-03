import argparse
import asyncio
import logging

import httpx

from app import cache, db
from app.config import settings
from app.serializers import invalidate_cards
from app.services.alphaxiv_mcp import AlphaXivClient
from app.services.embeddings import embed_documents, paper_text
from app.services.figures import extract_architecture_figure
from app.services.summarizer import needs_summary, summarize

log = logging.getLogger("enrich")

MAX_ATTEMPTS = 3
ALPHAXIV_TIMEOUT_S = 45
IDLE_SLEEP_S = 30


async def embed_pending(batch: int = 64) -> int:
    async with db.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, title, abstract FROM papers WHERE embedding IS NULL ORDER BY published_at DESC LIMIT $1", batch
        )
        if not rows:
            return 0
        vecs = await embed_documents([paper_text(r["title"], r["abstract"]) for r in rows])
        await conn.executemany(
            "UPDATE papers SET embedding = $2 WHERE id = $1", [(r["id"], v) for r, v in zip(rows, vecs)]
        )
    await invalidate_cards([r["id"] for r in rows])
    log.info("embedded %d papers", len(rows))
    return len(rows)


async def summaries_pending(batch: int = 10) -> int:
    async with db.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, arxiv_id, title, abstract FROM papers WHERE summary_checked_at IS NULL "
            "ORDER BY published_at DESC LIMIT $1",
            batch,
        )
    if not rows:
        return 0

    long_rows = [r for r in rows if needs_summary(r["abstract"])]
    reports: dict[int, str] = {}
    if long_rows and AlphaXivClient.enabled():
        try:
            async with asyncio.timeout(ALPHAXIV_TIMEOUT_S * len(long_rows) + 30), AlphaXivClient() as ax:
                for r in long_rows:
                    try:
                        reports[r["id"]] = await asyncio.wait_for(
                            ax.paper_report(r["arxiv_id"]), timeout=ALPHAXIV_TIMEOUT_S
                        )
                    except Exception as exc:
                        log.info("alphaXiv report unavailable for %s: %r", r["arxiv_id"], exc)
        except Exception as exc:
            log.warning("alphaXiv MCP session failed: %s", exc)

    async with db.pool().acquire() as conn:
        for r in rows:
            if needs_summary(r["abstract"]):
                text, source = await summarize(r["title"], r["abstract"], reports.get(r["id"]))
            else:
                text, source = None, "abstract"
            await conn.execute(
                "UPDATE papers SET summary = $2, summary_source = $3, summary_checked_at = now() WHERE id = $1",
                r["id"], text, source,
            )
    await invalidate_cards([r["id"] for r in rows])
    log.info("summarised %d papers (%d long, %d with alphaXiv context)", len(rows), len(long_rows), len(reports))
    return len(rows)


async def figures_pending(http: httpx.AsyncClient, batch: int = 20) -> int:
    async with db.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, arxiv_id, version, enrich_attempts FROM papers WHERE figure_checked_at IS NULL "
            "ORDER BY (figure_path IS NOT NULL), trending_score DESC, published_at DESC LIMIT $1",
            batch,
        )
    for r in rows:
        try:
            fig = await extract_architecture_figure(http, r["arxiv_id"], r["version"])
            async with db.pool().acquire() as conn:
                await conn.execute(
                    "UPDATE papers SET figure_path = $2, figure_caption = $3, figure_score = $4, "
                    "figure_checked_at = now(), last_error = NULL WHERE id = $1",
                    r["id"],
                    fig.path if fig else None,
                    fig.caption if fig else None,
                    fig.score if fig else None,
                )
        except Exception as exc:
            attempts = r["enrich_attempts"] + 1
            log.warning("figure extraction failed for %s (attempt %d): %s", r["arxiv_id"], attempts, exc)
            async with db.pool().acquire() as conn:
                await conn.execute(
                    "UPDATE papers SET enrich_attempts = $2::int, last_error = $3::text, "
                    "figure_checked_at = CASE WHEN $4::bool THEN now() ELSE NULL END WHERE id = $1",
                    r["id"], attempts, str(exc)[:500], attempts >= MAX_ATTEMPTS,
                )
    await invalidate_cards([r["id"] for r in rows])
    if rows:
        log.info("figure pass over %d papers", len(rows))
    return len(rows)


async def _loop(name: str, step) -> None:
    while True:
        try:
            n = await step()
        except Exception:
            log.exception("%s step crashed", name)
            n = 0
        if n == 0:
            await asyncio.sleep(IDLE_SLEEP_S)


async def run_forever(http: httpx.AsyncClient) -> None:
    await asyncio.gather(
        _loop("embed", embed_pending),
        _loop("summary", summaries_pending),
        _loop("figure", lambda: figures_pending(http)),
    )


async def run_until_done(http: httpx.AsyncClient) -> None:
    while await embed_pending():
        pass
    while await summaries_pending():
        pass
    while await figures_pending(http):
        pass


async def _cli() -> None:
    parser = argparse.ArgumentParser(description="Enrich stored papers: embeddings, summaries, figures")
    parser.add_argument("--forever", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await db.init_pool()
    await cache.init_redis()
    try:
        async with httpx.AsyncClient(headers={"User-Agent": settings.user_agent}, follow_redirects=True) as http:
            await (run_forever(http) if args.forever else run_until_done(http))
    finally:
        await cache.close_redis()
        await db.close_pool()


if __name__ == "__main__":
    asyncio.run(_cli())
