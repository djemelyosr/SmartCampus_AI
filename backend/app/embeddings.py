from __future__ import annotations

from functools import lru_cache

from .config import settings


@lru_cache(maxsize=2)
def _model(model_name: str):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError("sentence-transformers n'est pas installé dans le backend.") from exc
    return SentenceTransformer(model_name)


def embed_texts(texts: list[str], model_name: str | None = None) -> tuple[str, list[list[float]]]:
    name = model_name or settings.embedding_model
    if not texts:
        return name, []
    vectors = _model(name).encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return name, [vector.tolist() for vector in vectors]
