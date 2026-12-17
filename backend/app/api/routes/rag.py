"""RAG over the official documents.

* GET  /api/rag/search    (SA-46) passages of published, valid, authorised documents.
* POST /api/rag/answer    (SA-54 / SA-55) answer generated from the passages, returned with its sources.
* /api/rag/documents      (SA-49 / SA-50) team management of the documents: upload -> automatic processing in the
  background (extraction, passages, embeddings, indexing), metadata and publication changes, new version of the file
  (re-indexed only if its text changed), re-indexing, deletion, and the processing state / error of each document.

Visitors and candidates only get passages of published public documents; team members also get internal ones.
Drafts, archived, inactive and expired documents are never returned. An academic head manages the documents of their
institution only; documents common to both institutions (no institution) are managed by the administrator.
"""

from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.api.catalog import manager_only, scope_of
from app.api.deps import optional_user, require_roles
from app.core.config import settings
from app.db.session import get_db
from app.models.catalog import PublicationStatus
from app.models.models import DocumentChunk, Institution, Program, Role, User
from app.models.rag import Audience, IndexStatus, RagDocument
from app.services import document_answer, ingestion, vector_store

router = APIRouter(prefix="/rag", tags=["rag"])
admin_only = require_roles(Role.admin)
UNAVAILABLE = "Vector database unavailable (PostgreSQL with pgvector required)"


# --- Search (SA-46) -----------------------------------------------------------------------------------------------------

class PassageOut(BaseModel):
    text: str
    source: str
    page: int | None
    score: float
    document_id: int
    title: str
    chunk_id: int
    chunk_index: int
    institution: str | None
    program_id: int | None
    audience: str


@router.get("/search", response_model=list[PassageOut])
def search(
    q: str = Query(..., min_length=2, max_length=500),
    k: int = Query(5, ge=1, le=vector_store.MAX_K),
    institution: Institution | None = None,
    program_id: int | None = None,
    user: User | None = Depends(optional_user),
    db: Session = Depends(get_db),
):
    try:
        return vector_store.search(db, q, user=user, k=k, institution=institution, program_id=program_id)
    except vector_store.VectorStoreUnavailable:
        raise HTTPException(503, UNAVAILABLE)


# --- Answer with sources (SA-54 / SA-55) --------------------------------------------------------------------------------

class AnswerIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    k: int | None = Field(None, ge=1, le=vector_store.MAX_K)
    institution: Institution | None = None
    program_id: int | None = None
    language: Literal["fr", "tn", "arabizi"] | None = None  # detected from the question when omitted


class SourceOut(BaseModel):
    n: int  # the [n] cited in the answer
    title: str
    source: str
    page: int | None
    score: float
    document_id: int
    chunk_id: int
    institution: str | None
    excerpt: str
    label: str  # short text for a chip: "Title · p. 2"


class AnswerOut(BaseModel):
    answer: str
    language: str
    found: bool  # False: no sufficiently relevant passage -> the answer says so and offers a human advisor
    used_llm: bool
    fallback: str | None  # why the extractive answer was used (llm_disabled, llm_unavailable, numbers_not_in_sources...)
    model: str | None = None
    sources: list[SourceOut]


@router.post("/answer", response_model=AnswerOut)
def answer(body: AnswerIn, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    try:
        res = document_answer.answer(db, body.question, lang=body.language, user=user, k=body.k,
                                institution=body.institution, program_id=body.program_id)
    except vector_store.VectorStoreUnavailable:
        raise HTTPException(503, UNAVAILABLE)
    res["sources"] = [{**s, "label": document_answer.source_label(s)} for s in res["sources"]]
    return res


# --- Document management (SA-49 / SA-50) --------------------------------------------------------------------------------

class DocumentOut(BaseModel):
    id: int
    title: str
    source: str
    original_filename: str | None
    institution: Institution | None
    program_id: int | None
    status: PublicationStatus
    audience: Audience
    active: bool
    valid_from: date | None
    valid_until: date | None
    language: str
    index_status: IndexStatus
    index_error: str | None
    indexed_at: datetime | None
    published_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None
    chunk_count: int


class DocumentPatch(BaseModel):
    title: str | None = Field(None, min_length=2, max_length=255)
    institution: Institution | None = None
    program_id: int | None = None
    status: PublicationStatus | None = None
    audience: Audience | None = None
    active: bool | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    language: Literal["fr", "tn", "arabizi", "ar", "en"] | None = None


class PassageAdminOut(BaseModel):
    chunk_index: int
    page: int | None
    text: str


def _chunk_counts(db: Session, ids: list[int]) -> dict[int, int]:
    if not ids or not vector_store.is_available(db):
        return {}
    rows = db.execute(select(DocumentChunk.document_id, func.count()).where(DocumentChunk.document_id.in_(ids))
                      .group_by(DocumentChunk.document_id)).all()
    return dict(rows)


def _out(doc: RagDocument, count: int) -> dict:
    data = {c: getattr(doc, c) for c in DocumentOut.model_fields if c != "chunk_count"}
    return {**data, "chunk_count": count}


def _one_out(db: Session, doc: RagDocument) -> dict:
    return _out(doc, _chunk_counts(db, [doc.id]).get(doc.id, 0))


def _ensure_can_manage(user: User, institution: Institution | None) -> None:
    scope = scope_of(user)
    if scope is not None and institution != scope:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Only {institution.value if institution else 'administrator'} "
                                                       "managers can manage this document")


def _get_doc(db: Session, doc_id: int, user: User) -> RagDocument:
    doc = db.get(RagDocument, doc_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    _ensure_can_manage(user, doc.institution)
    return doc


def _check_metadata(db: Session, institution: Institution | None, program_id: int | None,
                    valid_from: date | None, valid_until: date | None) -> None:
    if valid_from and valid_until and valid_until < valid_from:
        raise HTTPException(422, "valid_until must be on or after valid_from")
    if program_id is not None:
        prog = db.get(Program, program_id)
        if prog is None:
            raise HTTPException(422, "Unknown program")
        if institution is not None and prog.institution != institution:
            raise HTTPException(422, f"This program belongs to {prog.institution.value}, not {institution.value}")


def _schedule(background: BackgroundTasks, db: Session, doc_id: int, force: bool = False) -> None:
    """Process after the response, in a session of its own on the same database."""
    factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    background.add_task(ingestion.run_in_background, factory, doc_id, force)


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"File too large (max {settings.max_upload_bytes // (1024 * 1024)} MB)")
    try:
        ingestion.check_upload(file.filename or "", data)
    except ingestion.IngestionError as exc:
        code = 415 if "type" in str(exc) else 422
        raise HTTPException(code, str(exc))
    return data


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(
    status_filter: PublicationStatus | None = Query(None, alias="status"),
    index_status: IndexStatus | None = None,
    institution: Institution | None = None,
    user: User = Depends(manager_only),
    db: Session = Depends(get_db),
):
    stmt = select(RagDocument).order_by(RagDocument.updated_at.desc(), RagDocument.id.desc())
    scope = scope_of(user)
    if scope is not None:
        stmt = stmt.where(RagDocument.institution == scope)
    if institution is not None:
        stmt = stmt.where(RagDocument.institution == institution)
    if status_filter is not None:
        stmt = stmt.where(RagDocument.status == status_filter)
    if index_status is not None:
        stmt = stmt.where(RagDocument.index_status == index_status)
    docs = db.scalars(stmt).all()
    counts = _chunk_counts(db, [d.id for d in docs])
    return [_out(d, counts.get(d.id, 0)) for d in docs]


@router.post("/documents", response_model=DocumentOut, status_code=201)
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(..., min_length=2, max_length=255),
    institution: Institution | None = Form(None),
    program_id: int | None = Form(None),
    audience: Audience = Form(Audience.public),
    status_value: PublicationStatus = Form(PublicationStatus.draft, alias="status"),
    valid_from: date | None = Form(None),
    valid_until: date | None = Form(None),
    language: str = Form("fr", max_length=8),
    user: User = Depends(manager_only),
    db: Session = Depends(get_db),
):
    """Upload an official document; it is processed and indexed automatically in the background (SA-49)."""
    institution = institution or scope_of(user)  # a head's document belongs to their institution by default
    _ensure_can_manage(user, institution)
    _check_metadata(db, institution, program_id, valid_from, valid_until)
    data = await _read_upload(file)
    doc = RagDocument(
        title=title.strip(), source=file.filename or "document", original_filename=file.filename,
        file_path=ingestion.store_file(file.filename or "document", data), institution=institution, program_id=program_id,
        audience=audience, status=status_value, valid_from=valid_from, valid_until=valid_until, language=language,
        index_status=IndexStatus.pending, created_by_id=user.id,
        published_at=datetime.now(timezone.utc) if status_value == PublicationStatus.published else None,
    )
    db.add(doc)
    db.commit()
    _schedule(background, db, doc.id)
    return _out(doc, 0)


@router.post("/documents/reindex-all", status_code=202)
def reindex_all(background: BackgroundTasks, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    """Recompute every document's passages and embeddings (after a change of embedding model)."""
    ids = list(db.scalars(select(RagDocument.id).order_by(RagDocument.id)))
    db.execute(update(RagDocument).where(RagDocument.id.in_(ids)).values(index_status=IndexStatus.pending, index_error=None))
    db.commit()
    for doc_id in ids:
        _schedule(background, db, doc_id, force=True)
    return {"scheduled": len(ids)}


@router.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: int, user: User = Depends(manager_only), db: Session = Depends(get_db)):
    return _one_out(db, _get_doc(db, doc_id, user))


@router.get("/documents/{doc_id}/passages", response_model=list[PassageAdminOut])
def document_passages(doc_id: int, user: User = Depends(manager_only), db: Session = Depends(get_db)):
    """What was indexed for this document (to check the extraction)."""
    doc = _get_doc(db, doc_id, user)
    if not vector_store.is_available(db):
        raise HTTPException(503, UNAVAILABLE)
    return [{"chunk_index": c.chunk_index, "page": c.page, "text": c.content} for c in doc.chunks]


@router.patch("/documents/{doc_id}", response_model=DocumentOut)
def update_document(doc_id: int, body: DocumentPatch, user: User = Depends(manager_only), db: Session = Depends(get_db)):
    """Change metadata or publication (publish, archive, deactivate, validity...). The search follows at once (SA-50)."""
    doc = _get_doc(db, doc_id, user)
    changes = body.model_dump(exclude_unset=True)
    for field in ("title", "status", "audience", "active", "language"):
        if field in changes and changes[field] is None:
            raise HTTPException(422, f"{field} cannot be empty")
    institution = changes.get("institution", doc.institution)
    if "institution" in changes:
        _ensure_can_manage(user, institution)
    program_id = changes.get("program_id", doc.program_id)
    _check_metadata(db, institution, program_id, changes.get("valid_from", doc.valid_from),
                    changes.get("valid_until", doc.valid_until))
    for field, value in changes.items():
        setattr(doc, field, value)
    if changes.get("status") == PublicationStatus.published and doc.published_at is None:
        doc.published_at = datetime.now(timezone.utc)
    if ({"institution", "program_id"} & changes.keys()) and vector_store.is_available(db):
        db.execute(update(DocumentChunk).where(DocumentChunk.document_id == doc.id)
                   .values(institution=doc.institution, program_id=doc.program_id))
    db.commit()
    return _one_out(db, doc)


@router.put("/documents/{doc_id}/file", response_model=DocumentOut)
async def replace_file(doc_id: int, background: BackgroundTasks, file: UploadFile = File(...),
                       user: User = Depends(manager_only), db: Session = Depends(get_db)):
    """New version of the document: re-indexed in the background, only if its text changed (SA-50)."""
    doc = _get_doc(db, doc_id, user)
    data = await _read_upload(file)
    old_path = doc.file_path
    doc.file_path = ingestion.store_file(file.filename or "document", data)
    doc.original_filename, doc.source = file.filename, file.filename or doc.source
    doc.index_status, doc.index_error = IndexStatus.pending, None
    db.commit()
    if old_path != doc.file_path:
        ingestion.remove_file(old_path)
    _schedule(background, db, doc.id)
    return _one_out(db, doc)


@router.post("/documents/{doc_id}/reindex", response_model=DocumentOut, status_code=202)
def reindex(doc_id: int, background: BackgroundTasks, force: bool = False,
            user: User = Depends(manager_only), db: Session = Depends(get_db)):
    """Retry after a failure, or recompute (force=true) even if the text did not change."""
    doc = _get_doc(db, doc_id, user)
    doc.index_status, doc.index_error = IndexStatus.pending, None
    db.commit()
    _schedule(background, db, doc.id, force)
    return _one_out(db, doc)


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: int, user: User = Depends(manager_only), db: Session = Depends(get_db)):
    """Delete the document, its passages (ON DELETE CASCADE) and its stored file: nothing of it can be returned anymore."""
    doc = _get_doc(db, doc_id, user)
    path = doc.file_path
    db.delete(doc)
    db.commit()
    ingestion.remove_file(path)
    return Response(status_code=204)
