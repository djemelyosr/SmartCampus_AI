from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DocumentExtractionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_source_id: UUID
    status: str
    extracted_text: str
    character_count: int
    page_count: int | None
    warnings: list[str]
    extracted_at: datetime
