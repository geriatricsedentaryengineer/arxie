from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

EventKind = Literal["impression", "dwell", "open_abs", "open_pdf", "like", "unlike", "save", "unsave"]


class PaperCard(BaseModel):
    id: int
    arxiv_id: str
    title: str
    text: str
    text_kind: Literal["abstract", "ai_summary", "tldr"]
    figure_url: str | None
    figure_caption: str | None
    primary_category: str
    category_label: str
    published_at: datetime
    abs_url: str
    pdf_url: str


class FeedPage(BaseModel):
    session_id: UUID
    items: list[PaperCard]
    has_more: bool


class UserCreated(BaseModel):
    user_id: UUID


class EventIn(BaseModel):
    paper_id: int
    kind: EventKind
    dwell_ms: int | None = Field(default=None, ge=0, le=30 * 60 * 1000)
    position: int | None = None


class EventBatch(BaseModel):
    user_id: UUID
    session_id: UUID
    events: list[EventIn] = Field(max_length=200)


class CategoryOut(BaseModel):
    code: str
    label: str
    count: int
