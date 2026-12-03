# ArXie: architecture and implementation plan

A TikTok-style, full-screen, endlessly scrolling feed of arXiv papers with an alphaXiv-inspired reading surface.
Each card shows only: **title → architecture figure (when one exists) → abstract or AI summary → link to arXiv/PDF**.
No comments, likes, or sign-up in the UI. Identity is an anonymous ID kept in the browser.

## 1. Core principle: fetch once, enrich once, serve forever

```
 ┌──────────────── OFFLINE (worker, rate-limited) ────────────────┐      ┌──────────── ONLINE (API, no external calls) ───────────┐
 │                                                                │      │                                                        │
 │  arXiv API ──(1 req / 3 s, single connection)──► ingest ──┐    │      │   React app ──GET /api/feed──► FastAPI                 │
 │  export.arxiv.org/api/query                              │    │      │      ▲                         │  ├─ Redis: served-set,│
 │                                                          ▼    │      │      │                         │  │  card cache         │
 │  arxiv.org/html/{id} ──► figure extractor ──► /media ──► PostgreSQL ◄──────┼─────────────────────────┘  └─ Postgres+pgvector  │
 │                                                     (papers,   │      │      │                                                 │
 │  alphaXiv MCP ──get_paper_content──► summarizer ──►  vectors,  │      │      └──POST /api/events (dwell, opens)──► profile    │
 │               ──get_hot_feed──────► trending   ──►  scores)    │      │                                         update (EMA)   │
 │  fastembed (local) ─────────────────► embeddings ──►           │      │                                                        │
 └────────────────────────────────────────────────────────────────┘      └────────────────────────────────────────────────────────┘
```

A swipe never triggers a request to arXiv or alphaXiv. Every external call happens in the **worker**,
once per paper. The API only reads Postgres and Redis, and serves figure images from local storage
(`/media`), so not even images are hot-linked to arXiv.

## 2. Components

| Component | Tech | Responsibility |
|---|---|---|
| `api` | FastAPI + asyncpg | Feed ranking, search, events, profile updates, static figures |
| `worker` | asyncio process | Ingest, enrich (embed / summarize / figure), trending, backfill |
| Postgres 16 + pgvector | `pgvector/pgvector:pg16` | Source of truth: papers, vectors, users, events |
| Redis 7 | | Per-session "already served" sets, card cache, backfill signal |
| `web` | React 18 + TS + TanStack Query + Vite, served by nginx | Snap-scroll feed, dwell tracking |

### Data sources ("both")

**arXiv API** (`export.arxiv.org/api/query`) is the system of record for metadata. Queries look like
`cat:cs.LG` sorted by `submittedDate desc`, 100 per page. The arXiv terms require ≤1 request every
3 seconds on a single connection, shared across all of your machines, so every arXiv request goes through
one `SerialRateLimiter` in a single worker process. The worker retries on 429/5xx with backoff and
honours `Retry-After`.

**arXiv HTML** (`arxiv.org/html/{id}v{n}`) is used for figures. Each top-level `<figure>` caption is
scored with keyword weights (architecture, overview, framework and pipeline score up; results, ablation
and plots score down), plus a bonus for appearing early in the paper. The winning image is downloaded
once into `MEDIA_DIR/figures/`. Figures arXiv's HTML converter dropped (and papers with no HTML at all) are cropped from the PDF once with `pdfplumber`: find the `Figure N:` caption line, take the cluster of images and vector graphics directly above it, render it to PNG. Inline TikZ/SVG drawings are saved as standalone `.svg`. Papers with no convincing figure get none;
the card adapts and gives the text more room.

**alphaXiv MCP** (`https://api.alphaxiv.org/mcp/v1`, Streamable HTTP, `Authorization: Bearer <key>`) has two uses:
- `get_paper_content(url)` returns an AI report on the full paper. It is used as extra context so the
  LLM summary covers the full paper, not just the abstract.
- `get_hot_feed(limit)` returns the IDs that are currently hot. These drive `alphaxiv_hot_score`, and
  hot papers in your categories that you don't have yet are ingested through the arXiv API.
- alphaXiv rejects cross-origin browser calls, so it is only ever called from the worker.

### Abstract vs AI summary
- If the abstract is ≤150 words (`SUMMARY_WORD_THRESHOLD`), the card shows the **abstract** verbatim.
- If it is longer, the card shows an **AI summary** (2–3 sentences, ≤70 words) from Claude, using the
  alphaXiv report as extra context when available.
- If there is no LLM key, the card shows an **extractive TL;DR** (lead sentence plus sentences with
  method/result cue words).

## 3. Database schema (`backend/db/schema.sql`)

| Table | Purpose | Key columns |
|---|---|---|
| `papers` | One row per arXiv ID | metadata, `summary`/`summary_source`, `figure_path`/`figure_caption`, `embedding vector(384)`, `alphaxiv_hot_score`, `engagement_score`, `trending_score`, generated `search_tsv`, generated `ready` |
| `users` | Anonymous profiles | `interest_vector vector(384)`, `category_affinity jsonb`, `event_count` |
| `events` | Append-only signal log | `kind` ∈ impression, dwell, open_abs, open_pdf, like/unlike, save/unsave; `dwell_ms`, `position`, `session_id` |
| `user_paper_state` | Per user × paper rollup | `seen_count`, `total_dwell_ms`, `opened`, `liked`, `saved`, `last_seen_at` |
| `feed_sessions` | One per feed tab or category | analytics, plus the key for Redis served-sets |
| `ingest_state` | Per-category target and timestamps | `target_count` grows with backfill |

Design notes:
- **Resumable enrichment.** Each step has its own marker (`embedding IS NULL`, `summary_checked_at IS NULL`,
  `figure_checked_at IS NULL`) with a partial index, so the worker can crash and resume anywhere.
- `ready` = embedded + summarized. Figures arrive later and the card cache is invalidated, so the feed
  works within minutes of bootstrap instead of after the ~1–2 h figure pass.
- The upsert only touches a row when the arXiv `version` or `updated_at` changes, and it resets just the
  enrichment steps that are now stale.
- HNSW (`vector_cosine_ops`) handles personal retrieval and semantic search. GIN on `search_tsv` handles keyword search.

## 4. API endpoints

| Method | Path | Notes |
|---|---|---|
| `POST` | `/api/users` | Creates an anonymous user and returns `user_id` (stored in localStorage) |
| `GET` | `/api/feed?user_id&session_id&category&limit` | One ranked page. Never repeats within a session, skips papers seen in the last 14 days, and wraps around when inventory runs out |
| `GET` | `/api/search?q&category` | Hybrid FTS + vector search with reciprocal-rank fusion |
| `GET` | `/api/categories` | The 5 configured categories with ready counts |
| `GET` | `/api/trending?category` | By `trending_score` |
| `GET` | `/api/papers/{arxiv_id}` | Single card (deep links) |
| `POST` | `/api/events` | Batched signals. Body is JSON sent as `text/plain`, so `fetch(keepalive)` needs no preflight |
| `GET` | `/api/users/{id}/saved` | Phase 2/4 reading list (backend only for now) |
| `GET` | `/api/health` | Total and ready paper counts |
| `GET` | `/media/figures/*` | Locally stored figures (put a CDN in front in production) |

## 5. Feed ranking (`services/ranking.py`)

**Candidate generation** (each source excludes papers already served or seen, and respects the category filter):
- `personal`: top 80 nearest neighbours to the user's `interest_vector` (pgvector `<=>`)
- `trending`: top 40 by `trending_score`
- `fresh`: newest 40
- `explore`: 40 random papers

**Scoring**
- Cold user (<5 rewarded events): `0.45·trend + 0.35·freshness + 0.20·noise`
- Warm user: `0.55·sim + 0.15·category_affinity + 0.15·trend + 0.10·freshness + 0.05·noise`
- Freshness has a 30-day half-life. Each component is min-max normalized within the candidate set.

**Slate construction**
- MMR (λ = 0.75) against the embeddings of papers already picked, so the next 8 cards aren't near-duplicates.
- Every 4th slot is an **exploration** slot, drawn from `explore`-only candidates and favouring low similarity to the profile (ε-greedy style). This prevents filter bubbles and keeps the profile learning.

**Learning from implicit feedback** (`services/profile.py`):

| Signal | Reward |
|---|---|
| dwell < 1.5 s | −0.4 (quick skip) |
| dwell ≥ 1.5 s | `log1p(t−1.5)/log1p(20)`, capped at 1.0 (~20 s read = 1.0) |
| open arXiv / open PDF | +1.0 / +1.5 |
| like / save (API-ready, not in UI) | +1.5 / +2.0 |

`v ← normalize((1−η)·v + η·r·e_paper)`, where `η = 0.05 + 0.25/(1 + n/50)`. It adapts fast at first
and settles over time. `category_affinity` is an EMA per category. Updates run in the same transaction
as the event insert (`SELECT … FOR UPDATE` on the user row).

**Endlessness**
- When unseen inventory for a user or category drops below 50, the API sets a Redis flag.
- The worker's backfill watcher raises that category's `target_count` by 100 and pages deeper into arXiv history.
- If a session truly exhausts everything, its served-set resets and the feed wraps around.

## 6. Frontend (`frontend/src`)
- **Snap scroll.** `.feed` uses `scroll-snap-type: y mandatory`; each `.slide` is `100dvh` with `scroll-snap-stop: always`, so one swipe moves exactly one paper.
- **Active slide.** A single `IntersectionObserver` (threshold 0.6) tracks the active slide.
- **Infinite loading.** `useInfiniteQuery` fetches the next page when the active slide is within 3 of the end. Pages are deduped by ID.
- **Windowed rendering.** Only slides within ±4 of the active one render a card; the rest are empty snap targets, so memory stays flat however far you scroll.
- **Dwell tracking.** An impression is logged when a slide becomes active and dwell when it leaves. Time while the tab is hidden is excluded, and a pending dwell is flushed on `visibilitychange`. Events are batched every 8 s, at 25 events, and on `pagehide`.
- **Opening papers.** Clicking anywhere on the card (except a selection) opens the arXiv abstract page; a separate PDF button opens the PDF. Both are logged as signals.
- **Keyboard.** ↑/↓, j/k and PageUp/PageDown navigate on desktop.

## 7. Implementation plan

### Phase 1: working feed (this repo, done)
- [x] FastAPI app, asyncpg pool, Redis
- [x] arXiv client with compliant rate limiting, Atom parsing and retry
- [x] Postgres schema with pgvector, FTS and generated readiness
- [x] Bootstrap 200 papers × 5 categories (≈1,000 minus cross-list overlap)
- [x] Vertical snap-scroll UI with infinite loading and arXiv/PDF links
- **Done when** `docker compose up` gives a scrollable feed within ~5 minutes and `/api/health` shows ~1,000 ready papers.

### Phase 2: intelligence (this repo, done except UI for like/save)
- [x] alphaXiv MCP client (`get_paper_content`, `get_hot_feed`)
- [x] AI summaries with fallbacks
- [x] Architecture-figure extraction
- [x] Local embeddings (bge-small, 384-d)
- [x] Hybrid search and category tabs
- [x] Like/save events and state (API only; kept out of the UI as requested)
- Next steps:
  - Summary quality eval set (~50 papers, human-rated)
  - Caption-scorer precision check
  - Optional VLM re-rank of the top-3 figures

### Phase 3: personalization (this repo, done in v1 form)
- [x] Interest vectors, category affinity, dwell-based rewards
- [x] Multi-source candidates, MMR and exploration slots
- [x] Session-scoped no-repeat and 14-day seen window
- Next steps:
  - Offline evaluation: replay `events` and measure NDCG@8 / mean dwell per slate
  - Normalize dwell by text length (words per second)
  - Multi-vector profiles (k-means over positives) for users with several interests
  - Daily batch job to recompute vectors from the full history

### Phase 4: product polish (planned)
- **Deep dive mode.** Long-press or swipe right on a card for a full-screen sheet. It renders the stored alphaXiv report, plus an on-demand `answer_pdf_queries` call that is cached per (paper, question).
- **Reading lists.** UI on top of `user_paper_state.saved` and `GET /users/{id}/saved`, plus folders.
- **Researcher following.** Use the alphaXiv `find_researchers` / `get_researcher_papers` tools in the worker and add `researchers` and `paper_authors` tables. Followed authors become an extra candidate source with a boost.
- **Trending.** Add a dedicated tab using `/api/trending`, which already blends alphaXiv hot + internal engagement.
- **Mobile.** The responsive layout already exists. Add a PWA manifest, offline cache of the last 20 cards, and haptics.
- **Optional anonymous-to-account linking.** Merge `users` rows (not in scope, since no sign-up was requested).

## 8. Operations and scaling
- **Throughput.** The feed is 4 indexed queries plus 1 `mget`. At 1k–100k papers this is single-digit milliseconds on one Postgres instance. Past ~1M rows, set `hnsw.iterative_scan = relaxed_order` (pgvector ≥0.8) so filtered ANN still returns enough rows, and replace `ORDER BY random()` with `TABLESAMPLE SYSTEM`.
- **Events.** Partition `events` by month once it grows. `user_paper_state` keeps the hot path small.
- **Media.** Move `MEDIA_DIR` to S3/R2 with a CDN. Paths are already relative (`figures/<id>.png`).
- **Costs.** One LLM call per long-abstract paper, once. At 1,000 papers with a Haiku-class model this is cents. alphaXiv Assistant quota is consumed only for long abstracts, and only when an LLM key is set.
- **Compliance.**
  - Metadata is CC0 per the arXiv API terms; figures and full texts remain under each author's licence.
  - Show the "Thank you to arXiv for use of its open access interoperability" acknowledgement in the footer or about page.
  - Set a real contact email in `USER_AGENT`.

## 9. Known risks

| Risk | Mitigation |
|---|---|
| arXiv 429s / transient empty pages | Single serialized limiter, backoff, `Retry-After`, one retry on empty page |
| No HTML rendering for some papers | Figure stays null; the card layout adapts |
| Caption heuristic picks a teaser rather than the architecture | Position bonus is small and the threshold is 3.0; the eval set in Phase 2 tunes the weights |
| alphaXiv `get_hot_feed` ID format changes | `extract_arxiv_ids` regex-extracts modern arXiv IDs from any JSON shape; on failure the trending blend falls back to internal engagement |
| Profile collapse / filter bubble | MMR plus every-4th exploration slot plus trending/fresh candidates |

## 10. To do
- [ ] Summarisation is shit, might return to original paper abstract
- [ ] Extract the figures properly ~(maybe try html papers; not working very well look later)~
