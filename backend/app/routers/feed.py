import random
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query

from app import cache, db
from app.config import settings
from app.schemas import FeedPage
from app.serializers import load_cards
from app.services.ranking import UserProfile, gather_candidates, rank

router = APIRouter(tags=["feed"])

LOW_INVENTORY_THRESHOLD = 50


@router.get("/feed", response_model=FeedPage)
async def get_feed(
    user_id: UUID,
    session_id: UUID | None = None,
    category: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=settings.feed_page_size, ge=1, le=20),
) -> FeedPage:
    """One page of the endless feed. Served only from Postgres + Redis; never calls arXiv/AlphaXiv."""
    session_id = session_id or uuid4()
    r = cache.redis()
    skey = cache.served_key(str(session_id))

    async with db.pool().acquire() as conn:
        user = await conn.fetchrow(
            "UPDATE users SET last_seen_at = now() WHERE id = $1 "
            "RETURNING interest_vector, category_affinity, event_count",
            user_id,
        )
        if user is None:
            raise HTTPException(404, "Unknown user")
        await conn.execute(
            "INSERT INTO feed_sessions (id, user_id, category) VALUES ($1, $2, $3) ON CONFLICT (id) DO NOTHING",
            session_id, user_id, category,
        )
        profile = UserProfile(user["interest_vector"], user["category_affinity"] or {}, user["event_count"])

        served = [int(x) for x in await r.smembers(skey)]
        recently_seen = [
            row["paper_id"]
            for row in await conn.fetch(
                "SELECT paper_id FROM user_paper_state WHERE user_id = $1 "
                "AND last_seen_at > now() - make_interval(days => $2)",
                user_id, settings.seen_window_days,
            )
        ]

        exclude = list(set(served) | set(recently_seen))
        cands = {}
        if settings.feed_figures_first:
            cands = await gather_candidates(conn, profile, exclude, category, figures_only=True)
        if len(cands) < limit:
            cands = await gather_candidates(conn, profile, exclude, category)
        if len(cands) < limit:
            cands = await gather_candidates(conn, profile, served, category)
        if len(cands) < limit:
            await r.delete(skey)
            cands = await gather_candidates(conn, profile, [], category)

        unseen_total = await conn.fetchval(
            "SELECT count(*) FROM papers WHERE ready AND NOT (id = ANY($1::bigint[])) "
            "AND ($2::text IS NULL OR $2 = ANY(categories))",
            exclude, category,
        )
        if unseen_total < LOW_INVENTORY_THRESHOLD:
            await r.set(cache.BACKFILL_FLAG, category or "*", ex=3600)

        ids = rank(cands, profile, limit, random.Random())
        cards = await load_cards(conn, ids)

    if ids:
        await r.sadd(skey, *ids)
        await r.expire(skey, settings.feed_session_ttl_s)
    return FeedPage(session_id=session_id, items=cards, has_more=bool(cards))
