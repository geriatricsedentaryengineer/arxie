from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ValidationError

from app import db
from app.schemas import EventBatch
from app.services.profile import reward, update_affinity, update_vector

router = APIRouter(tags=["events"])

UPSERT_STATE = """
INSERT INTO user_paper_state (user_id, paper_id, seen_count, total_dwell_ms, opened, liked, saved, last_seen_at)
VALUES ($1, $2, $3, $4, $5, COALESCE($6::bool, false), COALESCE($7::bool, false), now())
ON CONFLICT (user_id, paper_id) DO UPDATE SET
    seen_count     = user_paper_state.seen_count + EXCLUDED.seen_count,
    total_dwell_ms = user_paper_state.total_dwell_ms + EXCLUDED.total_dwell_ms,
    opened         = user_paper_state.opened OR EXCLUDED.opened,
    liked          = COALESCE($6::bool, user_paper_state.liked),
    saved          = COALESCE($7::bool, user_paper_state.saved),
    last_seen_at   = now()
"""


@router.post("/events", status_code=202)
async def ingest_events(request: Request) -> Response:
    """Batched implicit + explicit signals. Accepts text/plain so the client can use keepalive/beacon without preflight."""
    try:
        batch = EventBatch.model_validate_json(await request.body())
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False)) from exc
    if not batch.events:
        return Response(status_code=202)

    async with db.pool().acquire() as conn, conn.transaction():
        user = await conn.fetchrow(
            "SELECT interest_vector, category_affinity, event_count FROM users WHERE id = $1 FOR UPDATE",
            batch.user_id,
        )
        if user is None:
            raise HTTPException(404, "Unknown user")
        paper_ids = list({e.paper_id for e in batch.events})
        papers = {
            r["id"]: r
            for r in await conn.fetch(
                "SELECT id, embedding, primary_category FROM papers WHERE id = ANY($1::bigint[])", paper_ids
            )
        }
        events = [e for e in batch.events if e.paper_id in papers]

        await conn.executemany(
            "INSERT INTO events (user_id, paper_id, session_id, kind, dwell_ms, position) VALUES ($1,$2,$3,$4,$5,$6)",
            [(batch.user_id, e.paper_id, batch.session_id, e.kind, e.dwell_ms, e.position) for e in events],
        )

        vector = user["interest_vector"]
        affinity = dict(user["category_affinity"] or {})
        count = user["event_count"]
        for e in events:
            liked = True if e.kind == "like" else False if e.kind == "unlike" else None
            saved = True if e.kind == "save" else False if e.kind == "unsave" else None
            await conn.execute(
                UPSERT_STATE,
                batch.user_id, e.paper_id,
                1 if e.kind == "impression" else 0,
                e.dwell_ms if e.kind == "dwell" else 0,
                e.kind in ("open_abs", "open_pdf"),
                liked, saved,
            )
            r = reward(e.kind, e.dwell_ms)
            p = papers[e.paper_id]
            if r != 0.0 and p["embedding"] is not None:
                vector = update_vector(vector, p["embedding"], r, count)
                affinity = update_affinity(affinity, p["primary_category"], r)
                count += 1

        await conn.execute(
            "UPDATE users SET interest_vector = $2, category_affinity = $3, event_count = $4, last_seen_at = now() "
            "WHERE id = $1",
            batch.user_id, vector, affinity, count,
        )
    return Response(status_code=202)
