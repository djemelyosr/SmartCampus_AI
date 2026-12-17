"""Vector database of the official documents (SA-46): store passages with their embeddings, search them safely.

Every search goes through `_visible()`: a passage is returned only if its document is
  * published (never a draft nor an archived document),
  * active,
  * inside its validity period (Tunisian calendar date; empty bounds are open),
  * allowed for the reader: `public` documents for everybody, `staff` documents for team members only.

Passage format shared by the RAG chain (Members 2 and 3): {text, source, page, embedding} plus document metadata.
"""

import hashlib
from collections.abc import Iterable
from datetime import date, datetime, timezone

from sqlalchemy import inspect, or_, select
from sqlalchemy.orm import Session

from app.core.dates import tn_today
from app.models.catalog import PublicationStatus
from app.models.models import DocumentChunk, Institution, Role, User
from app.models.rag import Audience, IndexStatus, RagDocument
from app.services.embeddings import get_embedder

MAX_K = 20


class VectorStoreUnavailable(RuntimeError):
    """The database has no vector table (SQLite in unit tests, or PostgreSQL without the pgvector extension)."""


def is_available(db: Session) -> bool:
    bind = db.get_bind()
    return bind.dialect.name == "postgresql" and inspect(bind).has_table(DocumentChunk.__tablename__)


def allowed_audiences(user: User | None) -> set[Audience]:
    """Visitors and candidates read public documents; team members also read internal (staff) ones."""
    if user is None or user.role == Role.candidate:
        return {Audience.public}
    return {Audience.public, Audience.staff}


def _visible(audiences: Iterable[Audience], today: date) -> list:
    return [
        RagDocument.status == PublicationStatus.published,
        RagDocument.active.is_(True),
        RagDocument.audience.in_(list(audiences)),
        or_(RagDocument.valid_from.is_(None), RagDocument.valid_from <= today),
        or_(RagDocument.valid_until.is_(None), RagDocument.valid_until >= today),
    ]


def content_hash(passages: list[dict]) -> str:
    return hashlib.sha256("\n\n".join(p["text"] for p in passages).encode("utf-8")).hexdigest()


def set_passages(db: Session, doc: RagDocument, passages: list[dict]) -> None:
    """Replace the passages of a document. Each passage: {text, page?, embedding?}; missing embeddings are computed."""
    if not is_available(db):
        raise VectorStoreUnavailable("vector table not available (PostgreSQL with pgvector required)")
    passages = [p for p in passages if (p.get("text") or "").strip()]
    missing = [p["text"] for p in passages if p.get("embedding") is None]
    computed = iter(get_embedder().embed(missing)) if missing else iter(())
    doc.chunks.clear()
    db.flush()
    for i, p in enumerate(passages):
        doc.chunks.append(DocumentChunk(
            chunk_index=i, page=p.get("page"), content=p["text"].strip(),
            embedding=p["embedding"] if p.get("embedding") is not None else next(computed),
            source=doc.source, institution=doc.institution, program_id=doc.program_id,
        ))
    doc.content_hash = content_hash(passages)
    db.flush()


def index_document(
    db: Session, *, title: str, source: str, passages: list[dict], institution: Institution | None = None,
    program_id: int | None = None, status: PublicationStatus = PublicationStatus.draft, audience: Audience = Audience.public,
    valid_from: date | None = None, valid_until: date | None = None, language: str = "fr",
) -> RagDocument:
    """Create a document and store its passages and embeddings (the caller commits)."""
    doc = RagDocument(
        title=title, source=source, institution=institution, program_id=program_id, status=status, audience=audience,
        valid_from=valid_from, valid_until=valid_until, language=language,
        published_at=datetime.now(timezone.utc) if status == PublicationStatus.published else None,
        index_status=IndexStatus.processing,
    )
    db.add(doc)
    db.flush()
    set_passages(db, doc, passages)
    doc.index_status, doc.index_error, doc.indexed_at = IndexStatus.indexed, None, datetime.now(timezone.utc)
    return doc


def visible_chunks(db: Session, audiences: Iterable[Audience], today: date | None = None) -> list[DocumentChunk]:
    """Every passage a reader may see (same rule as `search`), in document order; [] without a vector table."""
    if not is_available(db):
        return []
    stmt = (select(DocumentChunk).join(RagDocument, DocumentChunk.document_id == RagDocument.id)
            .where(*_visible(audiences, today or tn_today())).order_by(RagDocument.id, DocumentChunk.chunk_index))
    return list(db.scalars(stmt))


def search(
    db: Session, query: str, *, user: User | None = None, audiences: Iterable[Audience] | None = None, k: int = 5,
    institution: Institution | None = None, program_id: int | None = None, today: date | None = None,
) -> list[dict]:
    """Passages closest to the query (cosine), best first, restricted to published and authorised documents."""
    if not is_available(db):
        raise VectorStoreUnavailable("vector table not available (PostgreSQL with pgvector required)")
    if not query.strip():
        return []
    k = max(1, min(int(k), MAX_K))
    qvec = get_embedder().embed([query])[0]
    distance = DocumentChunk.embedding.cosine_distance(qvec).label("distance")
    stmt = (
        select(DocumentChunk, RagDocument, distance)
        .join(RagDocument, DocumentChunk.document_id == RagDocument.id)
        .where(*_visible(audiences if audiences is not None else allowed_audiences(user), today or tn_today()))
    )
    if institution is not None:
        stmt = stmt.where(RagDocument.institution == institution)
    if program_id is not None:
        stmt = stmt.where(RagDocument.program_id == program_id)
    rows = db.execute(stmt.order_by(distance, DocumentChunk.id).limit(k)).all()
    return [
        {
            "text": c.content, "source": d.source, "page": c.page, "score": round(1.0 - float(dist), 4),
            "document_id": d.id, "title": d.title, "chunk_id": c.id, "chunk_index": c.chunk_index,
            "institution": d.institution.value if d.institution else None, "program_id": d.program_id,
            "audience": d.audience.value,
        }
        for c, d, dist in rows
    ]
