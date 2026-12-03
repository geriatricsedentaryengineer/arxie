# arxie

An endless, full-screen, TikTok-style feed of arXiv research papers with an alphaXiv-inspired reading surface.
Each card shows the title, the paper's architecture figure (when one can be found), the abstract (or an AI
summary when the abstract is long), and opens the paper on arXiv when clicked.

Papers are fetched from the official arXiv API **once**, enriched **once** (embedding, summary, figure),
stored in Postgres, and served from your own backend. Swiping never calls arXiv or alphaXiv.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design, ranking model and phased plan.

## Quick start (Docker)

```bash
cp .env.example .env
# Optional but recommended:
#   ANTHROPIC_API_KEY=...   (AI summaries for long abstracts)
#   ALPHAXIV_API_KEY=...    (alphaXiv MCP: full-paper reports + hot feed; create under alphaXiv Settings → MCP/API)
#   USER_AGENT=arxie/0.1 (mailto:you@yourdomain)
docker compose up --build

# docker compose build worker api web
# docker compose up -d

# docker compose logs -f worker    
```

- Open the web app at http://localhost:8080.
- Check http://localhost:8000/api/health to watch `papers_ready` climb.
- The first ~1,000 papers take about **1 minute** to fetch, since arXiv allows one request every 3 s.
- They become scrollable as soon as they are embedded and summarized, which takes a few minutes.
- Architecture figures fill in over the next 1–2 hours, also at one request every 3 s.

## Local development

```bash
docker compose up -d postgres redis

cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=postgresql://arxie:arxie@localhost:5432/arxie
python -m app.jobs.ingest --bootstrap
python -m app.jobs.worker &
uvicorn app.main:app --reload --port 8000

cd ../frontend
npm install
npm run dev
```

Then open http://localhost:5173. The Vite dev server proxies `/api` and `/media` to the API.

### One-off jobs

```bash
python -m app.jobs.ingest --bootstrap
python -m app.jobs.ingest --incremental
python -m app.jobs.ingest --backfill cs.CV
python -m app.jobs.enrich
python -m app.jobs.enrich --forever
python -m app.jobs.figure_debug 2612.03092
```

## Layout

```
backend/
  db/schema.sql              Postgres + pgvector schema
  app/main.py                FastAPI app, routers, /media
  app/routers/               feed, search, papers, events, users
  app/services/
    arxiv_client.py          official arXiv API client (rate-limited)
    alphaxiv_mcp.py          alphaXiv MCP client (get_paper_content, get_hot_feed)
    figures.py               architecture-figure extraction from arXiv HTML
    summarizer.py            LLM / extractive summaries
    embeddings.py            local bge-small embeddings (fastembed)
    ranking.py               candidate generation + scoring + MMR + exploration
    profile.py               dwell/open rewards → interest vector updates
  app/jobs/                  ingest, enrich, trending, worker
frontend/
  src/components/Feed.tsx    snap-scroll infinite feed, windowed rendering
  src/components/PaperCard.tsx
  src/hooks/                 active-slide + dwell tracking
docs/ARCHITECTURE.md
```

Thank you to arXiv for use of its open access interoperability.
