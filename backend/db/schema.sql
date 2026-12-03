CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS papers (
    id                  BIGSERIAL PRIMARY KEY,
    arxiv_id            TEXT        NOT NULL UNIQUE,
    version             INT         NOT NULL DEFAULT 1,
    title               TEXT        NOT NULL,
    abstract            TEXT        NOT NULL,
    authors             TEXT[]      NOT NULL DEFAULT '{}',
    primary_category    TEXT        NOT NULL,
    categories          TEXT[]      NOT NULL DEFAULT '{}',
    comment             TEXT,
    published_at        TIMESTAMPTZ NOT NULL,
    updated_at          TIMESTAMPTZ NOT NULL,

    summary             TEXT,
    summary_source      TEXT CHECK (summary_source IN ('llm', 'alphaxiv+llm', 'alphaxiv', 'extractive', 'abstract')),
    summary_checked_at  TIMESTAMPTZ,

    figure_path         TEXT,
    figure_caption      TEXT,
    figure_score        REAL,
    figure_checked_at   TIMESTAMPTZ,

    embedding           vector(384),

    alphaxiv_hot_score  REAL        NOT NULL DEFAULT 0,
    engagement_score    REAL        NOT NULL DEFAULT 0,
    trending_score      REAL        NOT NULL DEFAULT 0,

    enrich_attempts     INT         NOT NULL DEFAULT 0,
    last_error          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    search_tsv tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', coalesce(title, '')), 'A') ||
        setweight(to_tsvector('english', coalesce(abstract, '')), 'B')
    ) STORED,

    ready BOOLEAN GENERATED ALWAYS AS (embedding IS NOT NULL) STORED
);

CREATE INDEX IF NOT EXISTS papers_categories_gin   ON papers USING GIN (categories);
CREATE INDEX IF NOT EXISTS papers_published_idx    ON papers (published_at DESC) WHERE ready;
CREATE INDEX IF NOT EXISTS papers_trending_idx     ON papers (trending_score DESC) WHERE ready;
CREATE INDEX IF NOT EXISTS papers_search_gin       ON papers USING GIN (search_tsv);
CREATE INDEX IF NOT EXISTS papers_embedding_hnsw   ON papers USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS papers_pending_embed    ON papers (id) WHERE embedding IS NULL;
CREATE INDEX IF NOT EXISTS papers_pending_figure   ON papers (id) WHERE figure_checked_at IS NULL;
CREATE INDEX IF NOT EXISTS papers_pending_summary  ON papers (id) WHERE summary_checked_at IS NULL;

CREATE TABLE IF NOT EXISTS users (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    interest_vector    vector(384),
    category_affinity  JSONB       NOT NULL DEFAULT '{}'::jsonb,
    event_count        INT         NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS feed_sessions (
    id          UUID PRIMARY KEY,
    user_id     UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS events (
    id          BIGSERIAL PRIMARY KEY,
    user_id     UUID   NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    paper_id    BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    session_id  UUID   NOT NULL,
    kind        TEXT   NOT NULL CHECK (kind IN ('impression', 'dwell', 'open_abs', 'open_pdf', 'like', 'unlike', 'save', 'unsave')),
    dwell_ms    INT,
    position    INT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS events_user_time_idx  ON events (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS events_paper_time_idx ON events (paper_id, created_at DESC);
CREATE INDEX IF NOT EXISTS events_time_idx       ON events (created_at DESC);

CREATE TABLE IF NOT EXISTS user_paper_state (
    user_id         UUID   NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    paper_id        BIGINT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    seen_count      INT    NOT NULL DEFAULT 0,
    total_dwell_ms  BIGINT NOT NULL DEFAULT 0,
    opened          BOOLEAN NOT NULL DEFAULT false,
    liked           BOOLEAN NOT NULL DEFAULT false,
    saved           BOOLEAN NOT NULL DEFAULT false,
    last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, paper_id)
);

CREATE INDEX IF NOT EXISTS ups_recent_idx ON user_paper_state (user_id, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS ups_saved_idx  ON user_paper_state (user_id) WHERE saved;

CREATE TABLE IF NOT EXISTS ingest_state (
    category             TEXT PRIMARY KEY,
    target_count         INT NOT NULL,
    last_bootstrap_at    TIMESTAMPTZ,
    last_incremental_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    name        TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
