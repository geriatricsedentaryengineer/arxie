import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import cache, db
from app.config import settings
from app.migrate import run_migrations
from app.routers import events, feed, papers, search, users

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
Path(settings.media_dir, "figures").mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.init_pool()
    await cache.init_redis()
    await run_migrations()
    yield
    await cache.close_redis()
    await db.close_pool()


app = FastAPI(title="arxie API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

for r in (users.router, feed.router, papers.router, search.router, events.router):
    app.include_router(r, prefix="/api")

app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")


@app.get("/api/health")
async def health() -> dict:
    async with db.pool().acquire() as conn:
        totals = await conn.fetchrow(
            "SELECT count(*) AS total, count(*) FILTER (WHERE ready) AS ready, "
            "count(*) FILTER (WHERE summary_checked_at IS NOT NULL) AS summarized, "
            "count(*) FILTER (WHERE figure_checked_at IS NOT NULL) AS figure_checked, "
            "count(*) FILTER (WHERE figure_path IS NOT NULL) AS with_figure FROM papers"
        )
        per_cat = await conn.fetch(
            "SELECT c AS category, count(*) AS total, count(*) FILTER (WHERE ready) AS ready "
            "FROM papers, unnest(categories) AS c WHERE c = ANY($1::text[]) GROUP BY c ORDER BY c",
            settings.category_list,
        )
    return {
        "status": "ok",
        "papers_total": totals["total"],
        "papers_ready": totals["ready"],
        "papers_summarized": totals["summarized"],
        "figures_checked": totals["figure_checked"],
        "papers_with_figure": totals["with_figure"],
        "categories": {r["category"]: {"total": r["total"], "ready": r["ready"]} for r in per_cat},
    }
