import asyncpg

from app import cache
from app.categories import label
from app.config import settings
from app.schemas import PaperCard
from app.services.summarizer import extractive_summary, needs_summary
from app.services.text import clean_latex

CARD_COLS = (
    "id, arxiv_id, title, abstract, summary, summary_source, figure_path, figure_caption, "
    "primary_category, published_at"
)


def to_card(row: asyncpg.Record | dict) -> PaperCard:
    abstract = row["abstract"]
    if not needs_summary(abstract):
        text, kind = abstract, "abstract"
    elif row["summary"]:
        text = row["summary"]
        kind = "ai_summary" if row["summary_source"] in ("llm", "alphaxiv+llm", "alphaxiv") else "tldr"
    else:
        text, kind = extractive_summary(abstract), "tldr"
    arxiv_id = row["arxiv_id"]
    return PaperCard(
        id=row["id"],
        arxiv_id=arxiv_id,
        title=clean_latex(row["title"]),
        text=clean_latex(text),
        text_kind=kind,
        figure_url=f"/media/{row['figure_path']}" if row["figure_path"] else None,
        figure_caption=row["figure_caption"],
        primary_category=row["primary_category"],
        category_label=label(row["primary_category"]),
        published_at=row["published_at"],
        abs_url=f"https://arxiv.org/abs/{arxiv_id}",
        pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
    )


async def load_cards(conn: asyncpg.Connection, ids: list[int]) -> list[PaperCard]:
    """Cards are cached in Redis; the DB is only hit for misses."""
    if not ids:
        return []
    r = cache.redis()
    cached = await r.mget([cache.card_key(i) for i in ids])
    by_id: dict[int, PaperCard] = {}
    missing: list[int] = []
    for pid, raw in zip(ids, cached):
        if raw:
            by_id[pid] = PaperCard.model_validate_json(raw)
        else:
            missing.append(pid)
    if missing:
        rows = await conn.fetch(f"SELECT {CARD_COLS} FROM papers WHERE id = ANY($1::bigint[])", missing)
        pipe = r.pipeline()
        for row in rows:
            card = to_card(row)
            by_id[card.id] = card
            pipe.set(cache.card_key(card.id), card.model_dump_json(), ex=settings.card_cache_ttl_s)
        await pipe.execute()
    return [by_id[i] for i in ids if i in by_id]


async def invalidate_cards(ids: list[int]) -> None:
    if ids:
        await cache.redis().delete(*[cache.card_key(i) for i in ids])
