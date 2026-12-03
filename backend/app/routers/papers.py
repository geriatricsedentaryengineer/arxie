from fastapi import APIRouter, HTTPException, Query

from app import db
from app.categories import label
from app.config import settings
from app.schemas import CategoryOut, PaperCard
from app.serializers import load_cards

router = APIRouter(tags=["papers"])


@router.get("/categories", response_model=list[CategoryOut])
async def categories() -> list[CategoryOut]:
    async with db.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT c AS code, count(*) AS n FROM papers, unnest(categories) AS c "
            "WHERE ready AND c = ANY($1::text[]) GROUP BY c",
            settings.category_list,
        )
    counts = {r["code"]: r["n"] for r in rows}
    return [CategoryOut(code=c, label=label(c), count=counts.get(c, 0)) for c in settings.category_list]


@router.get("/papers/{arxiv_id:path}", response_model=PaperCard)
async def paper_detail(arxiv_id: str) -> PaperCard:
    async with db.pool().acquire() as conn:
        pid = await conn.fetchval("SELECT id FROM papers WHERE arxiv_id = $1", arxiv_id)
        if pid is None:
            raise HTTPException(404, "Paper not found")
        return (await load_cards(conn, [pid]))[0]


@router.get("/trending", response_model=list[PaperCard])
async def trending(
    category: str | None = Query(default=None, max_length=32), limit: int = Query(default=20, ge=1, le=50)
) -> list[PaperCard]:
    async with db.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT id FROM papers WHERE ready AND ($1::text IS NULL OR $1 = ANY(categories)) "
            "ORDER BY trending_score DESC, published_at DESC LIMIT $2",
            category, limit,
        )
        return await load_cards(conn, [r["id"] for r in rows])
