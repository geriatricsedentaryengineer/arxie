DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'papers' AND column_name = 'ready'
          AND generation_expression ILIKE '%summary_checked_at%'
    ) THEN
        ALTER TABLE papers DROP COLUMN ready;
        ALTER TABLE papers ADD COLUMN ready BOOLEAN GENERATED ALWAYS AS (embedding IS NOT NULL) STORED;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS papers_published_idx ON papers (published_at DESC) WHERE ready;
CREATE INDEX IF NOT EXISTS papers_trending_idx  ON papers (trending_score DESC) WHERE ready;
