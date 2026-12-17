from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .chunking import split_text
from .config import settings
from .database import create_database_engine, create_session_factory
from .embeddings import embed_texts
from .extraction import extract_file
from .models import DocumentChunk, DocumentExtraction, DocumentSource, DocumentSyncRun, utc_now


def enqueue_sync_run(db: Session, document: DocumentSource, event_id: UUID) -> DocumentSyncRun:
    """Create one idempotent queue item for a document change event."""
    key = f"event:{event_id}"
    existing = db.scalar(select(DocumentSyncRun).where(DocumentSyncRun.idempotency_key == key))
    if existing is not None:
        return existing
    run = DocumentSyncRun(
        document_source_id=document.id,
        status="queued",
        idempotency_key=key,
        processed_count=0,
        started_at=utc_now(),
    )
    db.add(run)
    db.flush()
    return run


def _mark_failed(db: Session, run_id: UUID, message: str) -> None:
    db.rollback()
    run = db.get(DocumentSyncRun, run_id)
    if run is None:
        return
    run.status = "failed"
    run.failure_message = message[:4000]
    run.finished_at = utc_now()
    db.commit()


def process_sync_run(db: Session, run_id: UUID) -> DocumentSyncRun:
    """Process one queue item and replace its chunks atomically.

    Draft, withdrawn and failed documents have their old chunks removed. A
    published document is extracted, chunked and embedded from scratch, so a
    retry never creates duplicate rows.
    """
    run = db.get(DocumentSyncRun, run_id)
    if run is None:
        raise ValueError("Traitement de synchronisation introuvable.")
    if run.status == "succeeded":
        return run
    document = db.get(DocumentSource, run.document_source_id)
    if document is None:
        run.status = "cancelled"
        run.finished_at = utc_now()
        db.commit()
        return run
    run.status = "running"
    run.failure_message = None
    run.started_at = utc_now()
    run.finished_at = None
    db.commit()
    try:
        db.execute(delete(DocumentChunk).where(DocumentChunk.document_source_id == document.id))
        if document.status == "published":
            path = Path(settings.document_storage_dir) / document.storage_key
            if not path.is_file():
                raise FileNotFoundError("Le fichier source est introuvable dans le stockage.")
            result = extract_file(path, document.content_type)
            db.query(DocumentExtraction).filter(
                DocumentExtraction.document_source_id == document.id
            ).delete()
            extraction = DocumentExtraction(
                document_source_id=document.id,
                status=result.status,
                extracted_text=result.text,
                character_count=len(result.text),
                page_count=result.page_count,
                warnings=result.warnings,
            )
            db.add(extraction)
            if result.status == "failed" or not result.text.strip():
                raise ValueError("Aucun texte exploitable n'a été extrait du document.")
            chunks = split_text(result.text)
            model_name, vectors = embed_texts([chunk.content for chunk in chunks])
            db.add_all(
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
            )
            run.processed_count = len(chunks)
        else:
            run.processed_count = 0
        run.status = "succeeded"
        run.finished_at = utc_now()
        db.commit()
    except (Exception, SQLAlchemyError) as exc:
        _mark_failed(db, run.id, str(exc))
    db.refresh(run)
    return run


def process_sync_run_by_id(run_id: UUID) -> None:
    """Background-task entry point with an independent database session."""
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    db = session_factory()
    try:
        process_sync_run(db, run_id)
    finally:
        db.close()
        engine.dispose()
