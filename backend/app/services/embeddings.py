import asyncio
from functools import lru_cache

import numpy as np
from fastembed import TextEmbedding

from app.config import settings

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache(maxsize=1)
def _model() -> TextEmbedding:
    return TextEmbedding(model_name=settings.embedding_model)


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


def paper_text(title: str, abstract: str) -> str:
    return f"{title}. {abstract}"


def embed_documents_sync(texts: list[str]) -> np.ndarray:
    return _normalize(np.stack(list(_model().embed(texts, batch_size=32))))


async def embed_documents(texts: list[str]) -> np.ndarray:
    return await asyncio.to_thread(embed_documents_sync, texts)


async def embed_query(query: str) -> np.ndarray:
    return (await asyncio.to_thread(embed_documents_sync, [QUERY_PREFIX + query]))[0]
