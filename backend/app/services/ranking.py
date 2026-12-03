import random
from dataclasses import dataclass, field
from datetime import datetime, timezone

import asyncpg
import numpy as np

RANK_COLS = "id, embedding, primary_category, published_at, trending_score"
BASE_WHERE = "ready AND NOT (id = ANY($1::bigint[])) AND ($2::text IS NULL OR $2 = ANY(categories))"

FIGURE_FILTER = " AND figure_path IS NOT NULL"


def _queries(figures_only: bool) -> dict[str, str]:
    where = BASE_WHERE + (FIGURE_FILTER if figures_only else "")
    return {
        "personal": f"SELECT {RANK_COLS} FROM papers WHERE {where} ORDER BY embedding <=> $3 LIMIT $4",
        "trending": f"SELECT {RANK_COLS} FROM papers WHERE {where} ORDER BY trending_score DESC, published_at DESC LIMIT $3",
        "fresh": f"SELECT {RANK_COLS} FROM papers WHERE {where} ORDER BY published_at DESC LIMIT $3",
        "explore": f"SELECT {RANK_COLS} FROM papers WHERE {where} ORDER BY random() LIMIT $3",
    }


QUERIES = {True: _queries(True), False: _queries(False)}

WARM_EVENT_THRESHOLD = 5
EXPLORE_EVERY = 4
MMR_LAMBDA = 0.75
FRESH_HALF_LIFE_DAYS = 30.0


@dataclass
class Candidate:
    id: int
    emb: np.ndarray
    category: str
    published_at: datetime
    trending: float
    sources: set[str] = field(default_factory=set)


@dataclass
class UserProfile:
    vector: np.ndarray | None
    affinity: dict[str, float]
    event_count: int

    @property
    def warm(self) -> bool:
        return self.vector is not None and self.event_count >= WARM_EVENT_THRESHOLD


async def gather_candidates(
    conn: asyncpg.Connection, profile: UserProfile, exclude: list[int], category: str | None,
    figures_only: bool = False,
) -> dict[int, Candidate]:
    q = QUERIES[figures_only]
    pools: list[tuple[str, list[asyncpg.Record]]] = []
    if profile.vector is not None:
        pools.append(("personal", await conn.fetch(q["personal"], exclude, category, profile.vector, 80)))
    pools.append(("trending", await conn.fetch(q["trending"], exclude, category, 40)))
    pools.append(("fresh", await conn.fetch(q["fresh"], exclude, category, 40)))
    pools.append(("explore", await conn.fetch(q["explore"], exclude, category, 40)))

    out: dict[int, Candidate] = {}
    for source, rows in pools:
        for r in rows:
            c = out.get(r["id"])
            if c is None:
                c = Candidate(r["id"], np.asarray(r["embedding"], dtype=np.float32), r["primary_category"],
                              r["published_at"], float(r["trending_score"]))
                out[r["id"]] = c
            c.sources.add(source)
    return out


def _minmax(x: np.ndarray) -> np.ndarray:
    lo, hi = float(x.min()), float(x.max())
    return (x - lo) / (hi - lo) if hi > lo else np.zeros_like(x)


def rank(cands: dict[int, Candidate], profile: UserProfile, limit: int, rng: random.Random) -> list[int]:
    if not cands:
        return []
    items = list(cands.values())
    n = len(items)
    E = np.stack([c.emb for c in items])
    now = datetime.now(timezone.utc)
    age_days = np.array([(now - c.published_at).total_seconds() / 86400.0 for c in items])
    fresh = np.exp(-np.log(2) * age_days / FRESH_HALF_LIFE_DAYS)
    trend = _minmax(np.array([c.trending for c in items]))
    noise = np.array([rng.random() for _ in range(n)])
    sim = E @ profile.vector if profile.vector is not None else np.zeros(n)
    sim_n = _minmax(sim)

    if profile.warm:
        cat = _minmax(np.array([profile.affinity.get(c.category, 0.0) for c in items]))
        score = 0.55 * sim_n + 0.15 * cat + 0.15 * trend + 0.10 * fresh + 0.05 * noise
    else:
        score = 0.45 * trend + 0.35 * fresh + 0.20 * noise

    explore_mask = np.array([("explore" in c.sources and "personal" not in c.sources) for c in items])
    remaining = np.ones(n, dtype=bool)
    max_sel_sim = np.zeros(n)
    picked: list[int] = []

    for pos in range(min(limit, n)):
        use_explore = profile.warm and pos % EXPLORE_EVERY == EXPLORE_EVERY - 1 and (remaining & explore_mask).any()
        if use_explore:
            mask = remaining & explore_mask
            value = 0.5 * (1.0 - sim_n) + 0.5 * noise
        else:
            mask = remaining
            value = MMR_LAMBDA * score - (1.0 - MMR_LAMBDA) * max_sel_sim
        value = np.where(mask, value, -np.inf)
        idx = int(np.argmax(value))
        picked.append(items[idx].id)
        remaining[idx] = False
        max_sel_sim = np.maximum(max_sel_sim, E @ E[idx])

    return picked
