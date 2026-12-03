# ArXie

An endless TikTok-style feed of arXiv research papers.
Each card shows the title, the paper's architecture figure (when one can be found), the abstract (or an AI
summary when the abstract is long).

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
