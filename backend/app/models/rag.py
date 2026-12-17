"""Official documents indexed in the vector database (SA-46).

A RagDocument is one official source (guide, regulation, fee schedule...). Its passages and their embeddings are stored
in `document_chunks` (app.models.models.DocumentChunk). Only documents that are published, active, inside their validity
period and allowed for the reader's audience may ever be returned by a search.
"""

import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.catalog import PublicationStatus
from app.models.models import DocumentChunk, Institution


class Audience(str, enum.Enum):
    public = "public"  # visitors, candidates and the agent's answers
    staff = "staff"  # team members only (academic heads, interviewers, direction, admin)


class IndexStatus(str, enum.Enum):
    """Processing state of a document (SA-49 / SA-50): what the team sees in the document list."""

    pending = "pending"  # uploaded, waiting for the background indexing
    processing = "processing"  # text extraction, chunking and embeddings in progress
    indexed = "indexed"  # its passages are in the vector database
    failed = "failed"  # see index_error; the previous passages (if any) are kept


class RagDocument(Base):
    __tablename__ = "rag_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(512))  # file name or URL of the original document
    institution: Mapped[Institution | None] = mapped_column(Enum(Institution))
    program_id: Mapped[int | None] = mapped_column(ForeignKey("programs.id", ondelete="SET NULL"))
    status: Mapped[PublicationStatus] = mapped_column(
        Enum(PublicationStatus, native_enum=False, length=16), default=PublicationStatus.draft, index=True
    )
    audience: Mapped[Audience] = mapped_column(Enum(Audience, native_enum=False, length=16), default=Audience.public, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    valid_from: Mapped[date | None] = mapped_column(Date)  # empty bound = open
    valid_until: Mapped[date | None] = mapped_column(Date)
    language: Mapped[str] = mapped_column(String(8), default="fr")
    content_hash: Mapped[str | None] = mapped_column(String(64))  # sha256 of the extracted text (change detection)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # SA-49 / SA-50: original file, automatic processing and its errors
    file_path: Mapped[str | None] = mapped_column(String(512))  # stored copy of the uploaded file (None = text given directly)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    index_status: Mapped[IndexStatus] = mapped_column(
        Enum(IndexStatus, native_enum=False, length=16), default=IndexStatus.pending, index=True
    )
    index_error: Mapped[str | None] = mapped_column(Text)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True, order_by=DocumentChunk.chunk_index
    )
