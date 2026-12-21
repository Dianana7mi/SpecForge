from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from app.config import settings

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder, SentenceTransformer


@lru_cache
def encoder() -> SentenceTransformer:
    from sentence_transformers import SentenceTransformer
    from torch import set_num_threads

    set_num_threads(settings().model_threads)
    return SentenceTransformer(settings().embedding_model, device="cpu", trust_remote_code=False)


@lru_cache
def reranker() -> CrossEncoder:
    from sentence_transformers import CrossEncoder
    from torch import set_num_threads

    set_num_threads(settings().model_threads)
    return CrossEncoder(settings().reranker_model, device="cpu", trust_remote_code=False)


def embed(texts: list[str]) -> list[list[float]]:
    return encoder().encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False).tolist()


@lru_cache(maxsize=128)
def query_embedding(query: str) -> tuple[float, ...]:
    return tuple(embed([query])[0])


def rerank(query: str, texts: list[str]) -> list[float]:
    if not texts:
        return []
    unique = list(dict.fromkeys(texts))
    scores = reranker().predict([(query, text) for text in unique], show_progress_bar=False).tolist()
    by_text = dict(zip(unique, scores, strict=True))
    return [by_text[text] for text in texts]
