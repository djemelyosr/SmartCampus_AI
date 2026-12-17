"""Text -> embedding vectors for the vector database.

`get_embedder()` is the single entry point used by the indexing and the search. The default `HashingEmbedder` is a
deterministic, dependency-free placeholder (feature hashing of words): it lets the vector database, its filters and the
tests run before the real embedding model is plugged in (SA-45). Replacing it only means returning another object with
the same `dim` and `embed(texts)` interface; stored vectors must then be regenerated (same model for documents and
queries).

SA-49: EMBEDDING_PROVIDER=openai plugs a real model served by any OpenAI-compatible `/embeddings` API (Ollama with
nomic-embed-text, vLLM, Hugging Face TEI...). After a change of model, re-index every document (reindex-all).
"""

import hashlib
import json
import math
import urllib.request
from typing import Protocol

from app.agents.language import tokens
from app.core.config import settings

STOPWORDS = {
    "le", "la", "les", "de", "des", "du", "un", "une", "et", "en", "pour", "est", "ce", "que", "qui", "quoi", "dans",
    "sur", "au", "aux", "a", "d", "l", "par", "avec", "ou", "il", "elle", "on", "se", "sa", "son", "ses", "leur", "plus",
}


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _stem(word: str) -> str:
    """Very light French plural folding so that 'frais'/'conditions'/'condition' meet."""
    return word[:-1] if len(word) > 4 and word.endswith(("s", "x")) else word


class HashingEmbedder:
    """Bag of words hashed into `dim` buckets (signed), L2-normalised: cosine similarity ~ shared vocabulary."""

    def __init__(self, dim: int | None = None):
        self.dim = dim or settings.embedding_dim

    def _vector(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        words = [_stem(t) for t in tokens(text) if t not in STOPWORDS and len(t) > 1]
        for w in words:
            h = hashlib.sha1(w.encode("utf-8")).digest()
            idx = int.from_bytes(h[:4], "big") % self.dim
            v[idx] += 1.0 if h[4] & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v))
        if not norm:  # empty or stop-words-only text: a fixed unit vector (cosine distance must stay defined)
            v[0], norm = 1.0, 1.0
        return [x / norm for x in v]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


class EmbeddingError(RuntimeError):
    """The embedding model could not be reached or returned unusable vectors (SA-50: recorded on the document)."""


class OpenAICompatibleEmbedder:
    """Real embedding model behind an OpenAI-compatible `/embeddings` endpoint (standard library only)."""

    batch_size = 32

    def __init__(self, base_url: str | None = None, model: str | None = None, api_key: str | None = None,
                 dim: int | None = None, timeout: float | None = None):
        self.base_url = (base_url or settings.embedding_base_url).rstrip("/")
        self.model = model or settings.embedding_model
        self.api_key = settings.embedding_api_key if api_key is None else api_key
        self.dim = dim or settings.embedding_dim
        self.timeout = timeout or settings.embedding_timeout_seconds

    def _post(self, texts: list[str]) -> list[list[float]]:
        headers = {"Content-Type": "application/json", "User-Agent": "SmartCampus/1.0"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = json.dumps({"model": self.model, "input": texts}).encode()
        req = urllib.request.Request(self.base_url + "/embeddings", body, headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 (configured endpoint)
                data = json.load(resp)["data"]
        except Exception as exc:  # network, HTTP or JSON error
            raise EmbeddingError(f"embedding service unavailable ({type(exc).__name__}: {exc})") from exc
        return [row["embedding"] for row in sorted(data, key=lambda r: r.get("index", 0))]

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            vectors = self._post(batch)
            if len(vectors) != len(batch):
                raise EmbeddingError(f"embedding service returned {len(vectors)} vectors for {len(batch)} texts")
            for v in vectors:
                if len(v) != self.dim:
                    raise EmbeddingError(f"embedding dimension {len(v)} != EMBEDDING_DIM {self.dim} (model {self.model})")
                n = math.sqrt(sum(x * x for x in v)) or 1.0
                out.append([x / n for x in v])
        return out


_embedder: Embedder | None = None


def build_embedder() -> Embedder:
    """The embedder chosen by EMBEDDING_PROVIDER."""
    provider = settings.embedding_provider.strip().lower()
    if provider in ("openai", "ollama", "api"):
        return OpenAICompatibleEmbedder()
    if provider in ("", "hashing"):
        return HashingEmbedder()
    raise ValueError(f"unknown EMBEDDING_PROVIDER {settings.embedding_provider!r} (expected 'hashing' or 'openai')")


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = build_embedder()
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Plug another model (SA-45) or reset to the default (None). Its dimension must match EMBEDDING_DIM."""
    global _embedder
    if embedder is not None and embedder.dim != settings.embedding_dim:
        raise ValueError(f"embedder dimension {embedder.dim} != EMBEDDING_DIM {settings.embedding_dim}")
    _embedder = embedder
