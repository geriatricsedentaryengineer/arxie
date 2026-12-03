import argparse
import asyncio
import logging

import asyncpg
import httpx

from app import cache, db
from app.config import settings
from app.migrate import run_migrations
from app.serializers import invalidate_cards
from app.services.arxiv_client import ArxivClient, ArxivPaper

log = logging.getLogger("ingest")

UPSERT = """
INSERT INTO papers (arxiv_id, version, title, abstract, authors, primary_category, categories,
                    comment, published_at, updated_at)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
ON CONFLICT (arxiv_id) DO UPDATE SET
    version            = EXCLUDED.version,
    title              = EXCLUDED.title,
    abstract           = EXCLUDED.abstract,
    authors            = EXCLUDED.authors,
    primary_category   = EXCLUDED.primary_category,
    categories         = EXCLUDED.categories,
    comment            = EXCLUDED.comment,
    updated_at         = EXCLUDED.updated_at,
    embedding          = CASE WHEN papers.title <> EXCLUDED.title OR papers.abstract <> EXCLUDED.abstract
                              THEN NULL ELSE papers.embedding END,
    summary_checked_at = CASE WHEN papers.abstract <> EXCLUDED.abstract THEN NULL ELSE papers.summary_checked_at END,
    figure_checked_at  = CASE WHEN papers.version <> EXCLUDED.version THEN NULL ELSE papers.figure_checked_at END,
    enrich_attempts    = 0
WHERE papers.version <> EXCLUDED.version OR papers.updated_at <> EXCLUDED.updated_at
RETURNING id, (xmax = 0) AS inserted
"""


async def upsert_papers(conn: asyncpg.Connection, papers: list[ArxivPaper]) -> tuple[int, int]:
    inserted, changed = 0, []
    async with conn.transaction():
        for p in papers:
            row = await conn.fetchrow(
                UPSERT, p.arxiv_id, p.version, p.title, p.abstract, p.authors, p.primary_category,
                p.categories, p.comment, p.published_at, p.updated_at,
            )
            if row is None:
                continue
            if row["inserted"]:
                inserted += 1
            else:
                changed.append(row["id"])
    await invalidate_cards(changed)
    return inserted, len(changed)


async def _category_count(category: str) -> int:
    async with db.pool().acquire() as conn:
        return await conn.fetchval("SELECT count(*) FROM papers WHERE $1 = ANY(categories)", category)


async def _target(category: str) -> int:
    async with db.pool().acquire() as conn:
        return await conn.fetchval(
            "INSERT INTO ingest_state (category, target_count) VALUES ($1, $2) "
            "ON CONFLICT (category) DO UPDATE SET target_count = GREATEST(ingest_state.target_count, EXCLUDED.target_count) "
            "RETURNING target_count",
            category, settings.papers_per_category,
        )


async def fill_categories(arxiv: ArxivClient, categories: list[str], max_pages: int = 50) -> None:
    """Round-robin one page per category so every tab gets papers early; one failing category never blocks the rest."""
    size = settings.arxiv_page_size
    pending: dict[str, list[int]] = {}
    for c in categories:
        target, have = await _target(c), await _category_count(c)
        if have < target:
            pending[c] = [max(0, have - size), 0]
        else:
            log.info("%s already has %d/%d papers", c, have, target)

    while pending:
        for c in list(pending):
            start, pages = pending[c]
            try:
                page = await arxiv.list_category(c, start, size)
            except Exception as exc:
                log.warning("%s page at start=%d failed: %s", c, start, exc)
                pending[c][1] += 1
                if pending[c][1] >= max_pages:
                    del pending[c]
                continue
            async with db.pool().acquire() as conn:
                inserted, updated = await upsert_papers(conn, page.papers)
            have, target = await _category_count(c), await _target(c)
            log.info("%s start=%d +%d new, %d updated, have %d/%d", c, start, inserted, updated, have, target)
            finished = have >= target or not page.papers or start + size >= page.total_results or pages + 1 >= max_pages
            if finished:
                async with db.pool().acquire() as conn:
                    await conn.execute("UPDATE ingest_state SET last_bootstrap_at = now() WHERE category = $1", c)
                del pending[c]
            else:
                pending[c] = [start + size, pages + 1]


async def fill_category(arxiv: ArxivClient, category: str) -> None:
    await fill_categories(arxiv, [category])


async def bootstrap(arxiv: ArxivClient) -> None:
    await fill_categories(arxiv, settings.category_list)


async def incremental(arxiv: ArxivClient, max_pages: int = 5) -> None:
    for category in settings.category_list:
        for page_no in range(max_pages):
            try:
                page = await arxiv.list_category(category, page_no * settings.arxiv_page_size, settings.arxiv_page_size)
            except Exception as exc:
                log.warning("incremental %s page %d failed: %s", category, page_no, exc)
                break
            async with db.pool().acquire() as conn:
                inserted, updated = await upsert_papers(conn, page.papers)
            log.info("incremental %s page %d: +%d new, %d updated", category, page_no, inserted, updated)
            if inserted + updated == 0:
                break
        async with db.pool().acquire() as conn:
            await conn.execute(
                "UPDATE ingest_state SET last_incremental_at = now() WHERE category = $1", category
            )


async def backfill(arxiv: ArxivClient, category: str | None) -> None:
    cats = [category] if category in settings.category_list else settings.category_list
    async with db.pool().acquire() as conn:
        await conn.execute(
            "UPDATE ingest_state SET target_count = target_count + $2 WHERE category = ANY($1::text[])",
            cats, settings.backfill_step,
        )
    await fill_categories(arxiv, cats)


async def ingest_ids(arxiv: ArxivClient, arxiv_ids: list[str]) -> int:
    if not arxiv_ids:
        return 0
    wanted = set(settings.category_list)
    papers = [p for p in await arxiv.fetch_by_ids(arxiv_ids) if wanted.intersection(p.categories)]
    async with db.pool().acquire() as conn:
        inserted, _ = await upsert_papers(conn, papers)
    return inserted


async def _cli() -> None:
    parser = argparse.ArgumentParser(description="Fetch papers from the arXiv API into Postgres")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--bootstrap", action="store_true")
    group.add_argument("--incremental", action="store_true")
    group.add_argument("--backfill", metavar="CATEGORY", nargs="?", const="*")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await db.init_pool()
    await cache.init_redis()
    await run_migrations()
    try:
        async with httpx.AsyncClient(headers={"User-Agent": settings.user_agent}, follow_redirects=True) as http:
            arxiv = ArxivClient(http)
            if args.bootstrap:
                await bootstrap(arxiv)
            elif args.incremental:
                await incremental(arxiv)
            else:
                await backfill(arxiv, None if args.backfill == "*" else args.backfill)
    finally:
        await cache.close_redis()
        await db.close_pool()


if __name__ == "__main__":
    asyncio.run(_cli())
