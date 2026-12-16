from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class DocumentSearchResult(BaseModel):
    chunk_id: UUID
    document_id: UUID
    document_title: str
    institution: str | None
    category: str
    source_uri: str | None
    chunk_index: int
    content: str
    score: float = Field(ge=0, le=1)
    embedding_model: str
    created_at: datetime


class DocumentSearchResponse(BaseModel):
    query: str
    results: list[DocumentSearchResult]
