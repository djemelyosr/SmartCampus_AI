from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    institution: str | None
    title: str
    category: str
    program_id: UUID | None
    original_filename: str
    storage_key: str
    source_uri: str | None
    checksum_sha256: str
    content_type: str
    version: int
    status: str
    uploaded_by_user_id: UUID | None
    created_at: datetime
    updated_at: datetime


class DocumentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=240)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    program_id: UUID | None = None
    source_uri: HttpUrl | None = None
