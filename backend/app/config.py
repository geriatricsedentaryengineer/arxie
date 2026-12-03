from functools import cached_property

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://arxie:arxie@localhost:5432/arxie"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: str = "http://localhost:5173"
    media_dir: str = "./media"

    categories: str = "cs.LG,cs.CL,cs.CV,cs.AI,cs.RO"
    papers_per_category: int = 200
    backfill_step: int = 100
    arxiv_min_interval_s: float = 3.1
    arxiv_page_size: int = 100
    user_agent: str = "arxie/0.1 (mailto:you@example.com)"

    alphaxiv_mcp_url: str = "https://api.alphaxiv.org/mcp/v1"
    alphaxiv_api_key: str | None = None

    anthropic_api_key: str | None = None
    summary_model: str = "claude-haiku-5-5"
    summary_word_threshold: int = 150

    figure_strategy: str = "first"

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384

    feed_page_size: int = 8
    feed_figures_first: bool = True
    feed_session_ttl_s: int = 6 * 3600
    seen_window_days: int = 14
    card_cache_ttl_s: int = 24 * 3600

    @cached_property
    def category_list(self) -> list[str]:
        return [c.strip() for c in self.categories.split(",") if c.strip()]

    @cached_property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
