UPDATE papers SET summary_checked_at = NULL WHERE summary_source = 'alphaxiv';

UPDATE papers
SET figure_checked_at = NULL, enrich_attempts = 0, last_error = NULL
WHERE figure_path IS NULL;
