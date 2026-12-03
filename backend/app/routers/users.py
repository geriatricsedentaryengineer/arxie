from uuid import UUID

from fastapi import APIRouter

from app import db
from app.schemas import PaperCard, UserCreated
from app.serializers import load_cards

router = APIRouter(tags=["users"])


@router.post("/users", response_model=UserCreated)
async def create_anonymous_user() -> UserCreated:
    """Anonymous identity: no sign-up. The client stores this id in localStorage."""
    async with db.pool().acquire() as conn:
        user_id = await conn.fetchval("INSERT INTO users DEFAULT VALUES RETURNING id")
    return UserCreated(user_id=user_id)


@router.get("/users/{user_id}/saved", response_model=list[PaperCard])
async def saved_papers(user_id: UUID, limit: int = 50) -> list[PaperCard]:
    async with db.pool().acquire() as conn:
        ids = await conn.fetch(
            "SELECT paper_id FROM user_paper_state WHERE user_id = $1 AND saved ORDER BY last_seen_at DESC LIMIT $2",
            user_id, min(limit, 200),
        )
        return await load_cards(conn, [r["paper_id"] for r in ids])
