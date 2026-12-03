from fastapi import APIRouter, Query

from app import db
from app.schemas import PaperCard
from app.serializers import load_cards
from app.services.embeddings import embed_query

router = APIRouter(tags=["search"])

HYBRID_SQL = """
WITH q AS (SELECT websearch_to_tsquery('english', $1) AS tsq),
fts AS (
    SELECT p.id, row_number() OVER (ORDER BY ts_rank_cd(p.search_tsv, q.tsq) DESC) AS r
    FROM papers p, q
    WHERE p.ready AND p.search_tsv @@ q.tsq AND ($3::text IS NULL OR $3 = ANY(p.categories))
    ORDER BY r LIMIT 50
),
vec AS (
    SELECT id, row_number() OVER (ORDER BY embedding <=> $2) AS r
    FROM papers
    WHERE ready AND ($3::text IS NULL OR $3 = ANY(categories))
    ORDER BY embedding <=> $2 LIMIT 50
)
SELECT id, SUM(1.0 / (60 + r)) AS score
FROM (SELECT * FROM fts UNION ALL SELECT * FROM vec) s
GROUP BY id ORDER BY score DESC LIMIT $4
"""


@router.get("/search", response_model=list[PaperCard])
async def search(
    q: str = Query(min_length=2, max_length=200),
    category: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=30, ge=1, le=50),
) -> list[PaperCard]:
    """Hybrid keyword + semantic search, fused with reciprocal-rank fusion."""
    qvec = await embed_query(q)
    async with db.pool().acquire() as conn:
        rows = await conn.fetch(HYBRID_SQL, q, qvec, category, limit)
        return await load_cards(conn, [r["id"] for r in rows])
