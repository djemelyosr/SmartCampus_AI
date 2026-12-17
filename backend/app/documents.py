from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID, uuid4
from typing import Annotated

from fastapi import BackgroundTasks, APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import cast, func, select

from .auth import CurrentUser, DbSession, OptionalUser, require_roles
from .config import settings
from .chunking import split_text
from .chunk_schemas import DocumentChunkRead
from .document_schemas import DocumentChangeEventRead, DocumentRead, DocumentSyncRunRead, DocumentUpdate
from .embeddings import embed_texts
from .extraction import extract_file
from .extraction_schemas import DocumentExtractionRead
from .models import (
    DocumentChangeEvent,
    DocumentChunk,
    DocumentExtraction,
    DocumentSource,
    DocumentSyncRun,
    Program,
    Role,
    User,
    utc_now,
)
from .synchronization import enqueue_sync_run, process_sync_run_by_id
from .search_schemas import DocumentSearchResponse, DocumentSearchResult

try:
    from pgvector.sqlalchemy import Vector
except ImportError:  # SQLite-only environments do not need the PostgreSQL type.
    Vector = None

router = APIRouter(prefix="/api/v1", tags=["documents officiels"])
DocumentEditor = Annotated[User, Depends(require_roles(Role.ACADEMIC_IIT, Role.ACADEMIC_ISB, Role.ADMIN))]
MAX_FILE_SIZE = 20 * 1024 * 1024
ALLOWED_CONTENT_TYPES = {"application/pdf", "text/plain", "text/html", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
ROLE_INSTITUTION = {Role.ACADEMIC_IIT.value: "IIT", Role.ACADEMIC_ISB.value: "ISB"}


def _event_details(values: dict[str, object]) -> dict[str, object]:
    """Convert UUID-like update values to JSON-safe audit details."""
    return {key: str(value) if isinstance(value, UUID) else value for key, value in values.items()}


def _record_change(
    db,
    document: DocumentSource,
    action: str,
    actor: User | None,
    previous_status: str | None,
    details: dict[str, object] | None = None,
) -> DocumentChangeEvent:
    event = DocumentChangeEvent(
            document_source_id=document.id,
            action=action,
            previous_status=previous_status,
            new_status=document.status,
            version=document.version,
            actor_user_id=actor.id if actor else None,
            details=details or {},
        )
    db.add(event)
    db.flush()
    return event


def _queue_sync(db, document: DocumentSource, event: DocumentChangeEvent, background_tasks: BackgroundTasks) -> None:
    run = enqueue_sync_run(db, document, event.id)
    if db.get_bind().dialect.name == "postgresql":
        background_tasks.add_task(process_sync_run_by_id, run.id)


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    """Return a cosine score for SQLite development/fallback searches."""
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(value * value for value in left) ** 0.5
    right_norm = sum(value * value for value in right) ** 0.5
    if not left_norm or not right_norm:
        return 0.0
    return max(0.0, min(1.0, dot / (left_norm * right_norm)))


def _deduplicate_scored(results: list[tuple[DocumentChunk, DocumentSource, float]], limit: int):
    """Remove identical passages while keeping the highest semantic scores."""
    unique: list[tuple[DocumentChunk, DocumentSource, float]] = []
    seen: set[str] = set()
    for chunk, source, score in results:
        fingerprint = " ".join(chunk.content.split()).casefold()
        if not fingerprint or fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append((chunk, source, score))
        if len(unique) >= limit:
            break
    return unique


def _scope(user: User, institution: str) -> None:
    if user.role != Role.ADMIN.value and ROLE_INSTITUTION.get(user.role) != institution:
        raise HTTPException(status_code=403, detail="Vous ne pouvez gérer que les documents de votre établissement.")


def _get(db, document_id: UUID) -> DocumentSource:
    document = db.get(DocumentSource, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    return document


def _validate_institution(value: str) -> str:
    if value not in {"IIT", "ISB"}:
        raise HTTPException(status_code=422, detail="institution doit être IIT ou ISB.")
    return value


def _validate_source_uri(source_uri: str | None, institution: str) -> str | None:
    if not source_uri:
        return None
    hostname = (urlparse(source_uri).hostname or "").lower().removeprefix("www.")
    expected = "iit.tn" if institution == "IIT" else "isb.tn"
    if hostname != expected and not hostname.endswith(f".{expected}"):
        raise HTTPException(status_code=422, detail=f"La source doit appartenir au site officiel {expected}.")
    return source_uri


def _write_upload(upload: UploadFile, storage_key: str) -> tuple[str, int]:
    if upload.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail="Type de document non pris en charge.")
    target_dir = Path(settings.document_storage_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / storage_key
    digest = hashlib.sha256()
    size = 0
    try:
        with target.open("wb") as output:
            while chunk := upload.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    target.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="Le document dépasse 20 Mo.")
                digest.update(chunk)
                output.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return digest.hexdigest(), size


@router.post("/documents", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def create_document(
    db: DbSession,
    user: DocumentEditor,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    institution: str = Form(...),
    title: str = Form(..., min_length=1, max_length=240),
    category: str = Form(default="general", min_length=1, max_length=80),
    program_id: UUID | None = Form(default=None),
    source_uri: str | None = Form(default=None),
) -> DocumentSource:
    institution = _validate_institution(institution)
    _scope(user, institution)
    source_uri = _validate_source_uri(source_uri, institution)
    if program_id is not None:
        program = db.get(Program, program_id)
        if program is None:
            raise HTTPException(status_code=422, detail="La formation associée est introuvable.")
        if program.institution != institution:
            raise HTTPException(status_code=422, detail="La formation doit appartenir au même établissement.")
    storage_key = f"{uuid4()}-{Path(file.filename or 'document').name}"
    checksum, _ = _write_upload(file, storage_key)
    document = DocumentSource(
        institution=institution, title=title.strip(), category=category.strip(), program_id=program_id,
        original_filename=file.filename or "document",
        storage_key=storage_key, source_uri=source_uri, checksum_sha256=checksum,
        content_type=file.content_type or "application/octet-stream", version=1,
        status="draft", uploaded_by_user_id=user.id,
    )
    db.add(document)
    db.flush()
    event = _record_change(db, document, "created", user, None, {"title": document.title})
    _queue_sync(db, document, event, background_tasks)
    db.commit()
    db.refresh(document)
    return document


@router.get("/documents", response_model=list[DocumentRead])
def list_documents(
    db: DbSession,
    user: OptionalUser,
    institution: str | None = Query(default=None),
    include_inactive: bool = False,
) -> list[DocumentSource]:
    query = select(DocumentSource).order_by(DocumentSource.created_at.desc())
    if institution:
        _validate_institution(institution)
        query = query.where(DocumentSource.institution == institution)
    if not user or user.role == Role.CANDIDATE.value:
        query = query.where(DocumentSource.status == "published")
    elif user.role != Role.ADMIN.value and not include_inactive:
        query = query.where(DocumentSource.status == "published", DocumentSource.institution == ROLE_INSTITUTION[user.role])
    return list(db.scalars(query).all())


@router.get("/documents/search", response_model=DocumentSearchResponse)
def search_document_chunks(
    db: DbSession,
    user: OptionalUser,
    query: str = Query(..., min_length=2, max_length=1000),
    institution: str | None = Query(default=None),
    limit: int = Query(default=5, ge=1, le=20),
    min_score: float = Query(default=0.35, ge=0.0, le=1.0),
) -> DocumentSearchResponse:
    """Search only chunks belonging to published, visible documents.

    PostgreSQL uses pgvector's cosine distance. SQLite (used by unit tests and
    local development) uses the same cosine calculation in Python.
    """
    if institution:
        institution = _validate_institution(institution)
    if user and user.role in ROLE_INSTITUTION:
        scoped_institution = ROLE_INSTITUTION[user.role]
        if institution and institution != scoped_institution:
            raise HTTPException(status_code=403, detail="La recherche est limitée à votre établissement.")
        institution = scoped_institution

    try:
        model_name, vectors = embed_texts([query])
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    query_vector = vectors[0]
    source_filter = [DocumentSource.status == "published"]
    if institution:
        source_filter.append(DocumentSource.institution == institution)

    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        if Vector is None:
            raise HTTPException(status_code=503, detail="Le support pgvector n'est pas installé dans le backend.")
        vector_column = cast(DocumentChunk.embedding, Vector(384))
        distance = vector_column.cosine_distance(query_vector).label("distance")
        rows = db.execute(
            select(DocumentChunk, DocumentSource, distance)
            .join(DocumentSource, DocumentSource.id == DocumentChunk.document_source_id)
            .where(*source_filter, distance <= 1.0 - min_score)
            .order_by(distance)
            .limit(min(limit * 3, 60))
        ).all()
        scored = [(chunk, source, max(0.0, min(1.0, 1.0 - float(distance_value)))) for chunk, source, distance_value in rows]
    else:
        chunks = db.scalars(
            select(DocumentChunk)
            .join(DocumentSource, DocumentSource.id == DocumentChunk.document_source_id)
            .where(*source_filter)
        ).all()
        sources = {source.id: source for source in db.scalars(select(DocumentSource).where(*source_filter)).all()}
        scored = [
            (chunk, sources[chunk.document_source_id], _cosine_similarity(chunk.embedding or [], query_vector))
            for chunk in chunks
            if chunk.document_source_id in sources
        ]
        scored.sort(key=lambda item: item[2], reverse=True)
        scored = [item for item in scored if item[2] >= min_score]

    scored = _deduplicate_scored(scored, limit)

    return DocumentSearchResponse(
        query=query,
        results=[
            DocumentSearchResult(
                chunk_id=chunk.id,
                document_id=source.id,
                document_title=source.title,
                institution=source.institution,
                category=source.category,
                source_uri=source.source_uri,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                score=score,
                embedding_model=chunk.embedding_model or model_name,
                created_at=chunk.created_at,
            )
            for chunk, source, score in scored
        ],
    )


@router.get("/documents/{document_id}", response_model=DocumentRead)
def get_document(document_id: UUID, db: DbSession, user: OptionalUser) -> DocumentSource:
    document = _get(db, document_id)
    if document.status != "published":
        if user is None or user.role == Role.CANDIDATE.value:
            raise HTTPException(status_code=404, detail="Document introuvable.")
        _scope(user, document.institution or "")
    return document


@router.get("/documents/{document_id}/sync-runs", response_model=list[DocumentSyncRunRead])
def list_document_sync_runs(document_id: UUID, db: DbSession, user: DocumentEditor) -> list[DocumentSyncRun]:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    return list(
        db.scalars(
            select(DocumentSyncRun)
            .where(DocumentSyncRun.document_source_id == document.id)
            .order_by(DocumentSyncRun.started_at.desc())
        ).all()
    )


@router.post("/documents/{document_id}/sync-runs/{run_id}/retry", response_model=DocumentSyncRunRead)
def retry_document_sync_run(
    document_id: UUID,
    run_id: UUID,
    db: DbSession,
    user: DocumentEditor,
    background_tasks: BackgroundTasks,
) -> DocumentSyncRun:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    run = db.scalar(
        select(DocumentSyncRun).where(
            DocumentSyncRun.id == run_id,
            DocumentSyncRun.document_source_id == document.id,
        )
    )
    if run is None:
        raise HTTPException(status_code=404, detail="Traitement de synchronisation introuvable.")
    if run.status != "failed":
        raise HTTPException(status_code=409, detail="Seuls les traitements échoués peuvent être relancés.")
    run.status = "queued"
    run.failure_message = None
    run.finished_at = None
    db.commit()
    db.refresh(run)
    if db.get_bind().dialect.name == "postgresql":
        background_tasks.add_task(process_sync_run_by_id, run.id)
    return run


@router.get("/documents/{document_id}/changes", response_model=list[DocumentChangeEventRead])
def list_document_changes(
    document_id: UUID, db: DbSession, user: DocumentEditor
) -> list[DocumentChangeEvent]:
    """Return the immutable change journal used by the synchronization worker."""
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    return list(
        db.scalars(
            select(DocumentChangeEvent)
            .where(DocumentChangeEvent.document_source_id == document.id)
            .order_by(DocumentChangeEvent.created_at)
        ).all()
    )


@router.post("/documents/{document_id}/extract", response_model=DocumentExtractionRead)
def extract_document_text(document_id: UUID, db: DbSession, user: DocumentEditor) -> DocumentExtraction:
    """Extrait le texte d'un document et conserve le résultat pour le pipeline RAG."""
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    path = Path(settings.document_storage_dir) / document.storage_key
    if not path.is_file():
        raise HTTPException(status_code=422, detail="Le fichier source est introuvable dans le stockage.")
    try:
        result = extract_file(path, document.content_type)
    except Exception as exc:
        extraction = DocumentExtraction(
            document_source_id=document.id,
            status="failed",
            extracted_text="",
            character_count=0,
            warnings=[f"Extraction impossible : {exc}"],
        )
        db.query(DocumentExtraction).filter(DocumentExtraction.document_source_id == document.id).delete()
        db.add(extraction)
        db.commit()
        raise HTTPException(status_code=422, detail="Le document est illisible ou son format est invalide.") from exc

    db.query(DocumentExtraction).filter(DocumentExtraction.document_source_id == document.id).delete()
    extraction = DocumentExtraction(
        document_source_id=document.id,
        status=result.status,
        extracted_text=result.text,
        character_count=len(result.text),
        page_count=result.page_count,
        warnings=result.warnings,
    )
    db.add(extraction)
    db.commit()
    db.refresh(extraction)
    return extraction


@router.get("/documents/{document_id}/extraction", response_model=DocumentExtractionRead)
def get_document_extraction(document_id: UUID, db: DbSession, user: DocumentEditor) -> DocumentExtraction:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    extraction = db.scalar(
        select(DocumentExtraction).where(DocumentExtraction.document_source_id == document.id)
    )
    if extraction is None:
        raise HTTPException(status_code=404, detail="Aucune extraction n'a encore été réalisée.")
    return extraction


@router.post("/documents/{document_id}/chunks", response_model=list[DocumentChunkRead])
def create_document_chunks(
    document_id: UUID,
    db: DbSession,
    user: DocumentEditor,
    max_chars: int = Query(default=1200, ge=200, le=4000),
    overlap: int = Query(default=160, ge=0, le=1000),
) -> list[DocumentChunk]:
    """Découpe le texte extrait et génère un embedding normalisé par passage."""
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    if overlap >= max_chars:
        raise HTTPException(status_code=422, detail="overlap doit être inférieur à max_chars.")
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_source_id == document.id))
    if extraction is None or extraction.status == "failed" or not extraction.extracted_text.strip():
        raise HTTPException(status_code=422, detail="Effectuez d'abord une extraction exploitable du document.")
    try:
        chunks = split_text(extraction.extracted_text, max_chars=max_chars, overlap=overlap)
        model_name, vectors = embed_texts([chunk.content for chunk in chunks])
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    db.query(DocumentChunk).filter(DocumentChunk.document_source_id == document.id).delete()
    records = [
        DocumentChunk(
            document_source_id=document.id,
            chunk_index=chunk.index,
            content=chunk.content,
            embedding=vectors[chunk.index],
            embedding_model=model_name,
            metadata_json={
                "institution": document.institution,
                "title": document.title,
                "category": document.category,
                "program_id": str(document.program_id) if document.program_id else None,
                "source_uri": document.source_uri,
                "version": document.version,
                "section": chunk.section,
                "start_char": chunk.start_char,
                "end_char": chunk.end_char,
            },
        )
        for chunk in chunks
    ]
    db.add_all(records)
    db.commit()
    for record in records:
        db.refresh(record)
    return records


@router.get("/documents/{document_id}/chunks", response_model=list[DocumentChunkRead])
def list_document_chunks(document_id: UUID, db: DbSession, user: DocumentEditor) -> list[DocumentChunk]:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    return list(
        db.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_source_id == document.id)
            .order_by(DocumentChunk.chunk_index)
        ).all()
    )


@router.patch("/documents/{document_id}", response_model=DocumentRead)
def update_document(
    document_id: UUID,
    payload: DocumentUpdate,
    db: DbSession,
    user: DocumentEditor,
    background_tasks: BackgroundTasks,
) -> DocumentSource:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    changes = payload.model_dump(exclude_unset=True)
    if "program_id" in changes and changes["program_id"] is not None:
        program = db.get(Program, changes["program_id"])
        if program is None:
            raise HTTPException(status_code=422, detail="La formation associée est introuvable.")
        if program.institution != document.institution:
            raise HTTPException(status_code=422, detail="La formation doit appartenir au même établissement.")
    if "source_uri" in changes:
        changes["source_uri"] = _validate_source_uri(
            str(changes["source_uri"]) if changes["source_uri"] is not None else None,
            document.institution or "",
        )
    previous_status = document.status
    for key, value in changes.items():
        setattr(document, key, value)
    if changes and document.status == "published":
        document.status = "draft"
    document.updated_at = utc_now()
    if changes:
        event = _record_change(db, document, "updated", user, previous_status, _event_details(changes))
        _queue_sync(db, document, event, background_tasks)
    db.commit()
    db.refresh(document)
    return document


@router.post("/documents/{document_id}/publish", response_model=DocumentRead)
def publish_document(
    document_id: UUID, db: DbSession, user: DocumentEditor, background_tasks: BackgroundTasks
) -> DocumentSource:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    previous_documents = list(db.scalars(select(DocumentSource).where(
        DocumentSource.institution == document.institution,
        DocumentSource.title == document.title,
        DocumentSource.id != document.id,
        DocumentSource.status == "published",
    )).all())
    for previous in previous_documents:
        previous_status = previous.status
        previous.status = "withdrawn"
        previous.updated_at = utc_now()
        event = _record_change(db, previous, "withdrawn", user, previous_status, {"reason": "superseded"})
        _queue_sync(db, previous, event, background_tasks)
    previous_status = document.status
    document.status = "published"
    document.updated_at = utc_now()
    event = _record_change(db, document, "published", user, previous_status)
    _queue_sync(db, document, event, background_tasks)
    db.commit()
    db.refresh(document)
    return document


@router.delete("/documents/{document_id}", response_model=DocumentRead)
def withdraw_document(
    document_id: UUID, db: DbSession, user: DocumentEditor, background_tasks: BackgroundTasks
) -> DocumentSource:
    document = _get(db, document_id)
    _scope(user, document.institution or "")
    previous_status = document.status
    document.status = "withdrawn"
    document.updated_at = utc_now()
    event = _record_change(db, document, "withdrawn", user, previous_status)
    _queue_sync(db, document, event, background_tasks)
    db.commit()
    db.refresh(document)
    return document
