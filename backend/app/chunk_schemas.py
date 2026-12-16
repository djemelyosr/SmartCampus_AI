from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DocumentChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_source_id: UUID
    chunk_index: int
    content: str
    embedding: list[float]
    embedding_model: str
    metadata_json: dict[str, object]
    created_at: datetime
