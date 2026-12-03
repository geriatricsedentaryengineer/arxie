UPDATE papers
SET figure_checked_at = NULL, enrich_attempts = 0, last_error = NULL
WHERE figure_path IS NULL;

ALTER TABLE papers DROP CONSTRAINT IF EXISTS papers_summary_source_check;
ALTER TABLE papers ADD CONSTRAINT papers_summary_source_check
    CHECK (summary_source IN ('llm', 'alphaxiv+llm', 'alphaxiv', 'extractive', 'abstract'));

UPDATE papers SET summary_checked_at = NULL WHERE summary_source = 'extractive';
