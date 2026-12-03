import logging

from app import db
from app.jobs.ingest import ingest_ids
from app.services.alphaxiv_mcp import AlphaXivClient
from app.services.arxiv_client import ArxivClient

log = logging.getLogger("trending")

ENGAGEMENT_SQL = """
WITH s AS (
    SELECT paper_id,
           SUM(
               CASE kind
                   WHEN 'open_abs' THEN 3.0
                   WHEN 'open_pdf' THEN 4.0
                   WHEN 'like'     THEN 3.0
                   WHEN 'save'     THEN 4.0
                   WHEN 'dwell'    THEN LEAST(COALESCE(dwell_ms, 0), 30000) / 10000.0
                   ELSE 0
               END * exp(-extract(epoch FROM now() - created_at) / 86400.0)
           ) AS score
    FROM events
    WHERE created_at > now() - interval '3 days'
    GROUP BY paper_id
)
UPDATE papers p
SET engagement_score = COALESCE(s.score, 0)
FROM papers p2 LEFT JOIN s ON s.paper_id = p2.id
WHERE p.id = p2.id AND p.engagement_score IS DISTINCT FROM COALESCE(s.score, 0)
"""

COMBINE_SQL = """
UPDATE papers
SET trending_score = $1 * alphaxiv_hot_score
                   + $2 * CASE WHEN m.mx > 0 THEN engagement_score / m.mx ELSE 0 END
FROM (SELECT max(engagement_score) AS mx FROM papers) m
"""


async def refresh_alphaxiv_hot(arxiv: ArxivClient) -> int:
    async with AlphaXivClient() as ax:
        hot = await ax.hot_arxiv_ids(limit=200)
    if not hot:
        return 0
    async with db.pool().acquire() as conn:
        known = {r["arxiv_id"] for r in await conn.fetch("SELECT arxiv_id FROM papers WHERE arxiv_id = ANY($1::text[])", hot)}
    added = await ingest_ids(arxiv, [h for h in hot if h not in known][:100])
    scores = [1.0 - i / len(hot) for i in range(len(hot))]
    async with db.pool().acquire() as conn, conn.transaction():
        await conn.execute("UPDATE papers SET alphaxiv_hot_score = 0 WHERE alphaxiv_hot_score <> 0")
        await conn.execute(
            "UPDATE papers p SET alphaxiv_hot_score = h.score "
            "FROM unnest($1::text[], $2::real[]) AS h(arxiv_id, score) WHERE p.arxiv_id = h.arxiv_id",
            hot, scores,
        )
    log.info("alphaXiv hot feed: %d ids, %d newly ingested", len(hot), added)
    return len(hot)


async def refresh(arxiv: ArxivClient) -> None:
    use_alphaxiv = AlphaXivClient.enabled()
    if use_alphaxiv:
        try:
            await refresh_alphaxiv_hot(arxiv)
        except Exception as exc:
            log.warning("alphaXiv hot feed refresh failed: %s", exc)
            use_alphaxiv = False
    async with db.pool().acquire() as conn:
        await conn.execute(ENGAGEMENT_SQL)
        await conn.execute(COMBINE_SQL, 0.6 if use_alphaxiv else 0.0, 0.4 if use_alphaxiv else 1.0)
    log.info("trending scores refreshed (alphaXiv=%s)", use_alphaxiv)
