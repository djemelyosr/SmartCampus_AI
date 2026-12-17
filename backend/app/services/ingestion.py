"""Automatic processing of the official documents (SA-49) and of their changes, deletions and errors (SA-50).

Pipeline of one document:  stored file -> text per page (txt / md / pdf / docx) -> passages (~RAG_DOC_CHUNK_CHARS characters,
page kept, overlap between pieces of a long paragraph) -> embeddings -> vector database (app.services.vector_store).

Rules:
  * the processing runs after the upload (background task): the team gets an answer at once, the document shows
    `pending` -> `processing` -> `indexed` | `failed`;
  * a new version is re-indexed only when its text changed (sha256 of the passages); `force` recomputes anyway
    (needed after a change of embedding model);
  * a failure never loses the previous passages: the transaction is rolled back, the document is marked `failed` with a
    readable reason (`index_error`) and can be re-indexed later;
  * deleting a document removes its passages (ON DELETE CASCADE) and its stored file.
"""

import io
import logging
import re
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.rag import IndexStatus, RagDocument
from app.services import vector_store
from app.services.embeddings import EmbeddingError

log = logging.getLogger("smartcampus.ingestion")

SUPPORTED = {".txt", ".md", ".pdf", ".docx"}
MAX_ERROR_CHARS = 500


class IngestionError(ValueError):
    """The document cannot be processed (unsupported type, unreadable file, no text...)."""


# --- 1. Text extraction -------------------------------------------------------------------------------------------------

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def extract_pages(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    """[(page number or None, text)] of a document. Raises IngestionError when nothing usable comes out."""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED:
        raise IngestionError(f"unsupported file type {ext or '(none)'} (accepted: {', '.join(sorted(SUPPORTED))})")
    if ext in (".txt", ".md"):
        text = _decode(data)
        # A form feed separates pages in text exports: keep that page number.
        parts = text.split("\f")
        pages = [(i + 1 if len(parts) > 1 else None, t) for i, t in enumerate(parts)]
    elif ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - dependency listed in requirements.txt
            raise IngestionError("PDF support missing (pip install pypdf)") from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise IngestionError("encrypted PDF")
            pages = [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
        except IngestionError:
            raise
        except Exception as exc:
            raise IngestionError(f"unreadable PDF ({type(exc).__name__})") from exc
    else:  # .docx
        try:
            import docx
        except ImportError as exc:  # pragma: no cover
            raise IngestionError("Word support missing (pip install python-docx)") from exc
        try:
            d = docx.Document(io.BytesIO(data))
        except Exception as exc:
            raise IngestionError(f"unreadable Word document ({type(exc).__name__})") from exc
        lines = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                lines.append(" | ".join(c.text.strip() for c in row.cells))
        pages = [(None, "\n".join(lines))]
    pages = [(n, t) for n, t in pages if t and t.strip()]
    if not pages:
        raise IngestionError("no text found in the document (scanned PDF? OCR is not supported)")
    return pages


# --- 2. Chunking --------------------------------------------------------------------------------------------------------

_SPACES = re.compile(r"[ \t ]+")
_SENTENCE = re.compile(r"(?<=[.!?;:])\s+")


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)  # word cut at the end of a PDF line
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _split_long(paragraph: str, size: int, overlap: int) -> list[str]:
    """Split a paragraph longer than `size` on sentences (then words), repeating `overlap` characters of context."""
    pieces, current = [], ""
    units = [u for s in _SENTENCE.split(paragraph) for u in ([s] if len(s) <= size else s.split(" ")) if u]
    for unit in units:
        if current and len(current) + 1 + len(unit) > size:
            pieces.append(current)
            tail = current[-overlap:] if overlap else ""
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail  # start the overlap on a word
            current = (tail + " " + unit).strip() if tail else unit
        else:
            current = (current + " " + unit).strip()
    if current:
        pieces.append(current)
    return pieces


def chunk_pages(pages: list[tuple[int | None, str]], size: int | None = None, overlap: int | None = None) -> list[dict]:
    """Passages {text, page}: whole paragraphs grouped up to `size` characters, never across two pages."""
    size = max(200, size or settings.rag_doc_chunk_chars)
    overlap = max(0, min(overlap if overlap is not None else settings.rag_doc_chunk_overlap, size // 2))
    out: list[dict] = []
    for page, raw in pages:
        current = ""
        for para in (p.replace("\n", " ").strip() for p in _clean(raw).split("\n\n")):
            if not para:
                continue
            if len(para) > size:
                if current:
                    out.append({"text": current, "page": page})
                    current = ""
                out.extend({"text": piece, "page": page} for piece in _split_long(para, size, overlap))
            elif current and len(current) + 2 + len(para) > size:
                out.append({"text": current, "page": page})
                current = para
            else:
                current = f"{current}\n\n{para}" if current else para
        if current:
            out.append({"text": current, "page": page})
    return [c for c in out if len(c["text"].strip()) >= 3]


# --- 3. Stored files ----------------------------------------------------------------------------------------------------

def storage_dir() -> Path:
    return Path(settings.upload_dir) / "rag"


def check_upload(filename: str, data: bytes) -> None:
    """Fast checks done in the request (the heavy processing runs later)."""
    if Path(filename).suffix.lower() not in SUPPORTED:
        raise IngestionError(f"unsupported file type (accepted: {', '.join(sorted(SUPPORTED))})")
    if not data:
        raise IngestionError("empty file")


def store_file(filename: str, data: bytes) -> str:
    folder = storage_dir()
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)[-120:] or "document"
    path = folder / f"{uuid.uuid4().hex}_{safe}"
    path.write_bytes(data)
    return str(path)


def remove_file(path: str | None) -> None:
    if not path:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        log.warning("could not delete stored document file %s", path)


# --- 4. Processing ------------------------------------------------------------------------------------------------------

def passages_of(doc: RagDocument) -> list[dict]:
    """Passages to index: from the stored file, or (no file: seeded / text documents) the current passages' text."""
    if doc.file_path:
        path = Path(doc.file_path)
        if not path.is_file():
            raise IngestionError("stored file not found")
        passages = chunk_pages(extract_pages(doc.original_filename or path.name, path.read_bytes()))
    else:
        passages = [{"text": c.content, "page": c.page} for c in doc.chunks]
    if not passages:
        raise IngestionError("no passage to index")
    return passages


def _error_message(exc: Exception) -> str:
    if isinstance(exc, vector_store.VectorStoreUnavailable):
        msg = "vector database unavailable (PostgreSQL with pgvector required)"
    elif isinstance(exc, (IngestionError, EmbeddingError)):
        msg = str(exc)
    else:
        msg = f"unexpected error ({type(exc).__name__}: {exc})"
    return msg[:MAX_ERROR_CHARS]


def process_document(db: Session, doc_id: int, *, force: bool = False) -> RagDocument | None:
    """Extract, split, embed and store one document; commits. Returns None if the document no longer exists."""
    doc = db.get(RagDocument, doc_id)
    if doc is None:  # deleted before its background processing ran
        return None
    doc.index_status, doc.index_error = IndexStatus.processing, None
    db.commit()
    try:
        passages = passages_of(doc)
        unchanged = doc.content_hash == vector_store.content_hash(passages) and bool(doc.chunks)
        if force or not unchanged:
            vector_store.set_passages(db, doc, passages)
        elif not vector_store.is_available(db):
            raise vector_store.VectorStoreUnavailable("vector table not available")
        doc.index_status, doc.index_error, doc.indexed_at = IndexStatus.indexed, None, datetime.now(timezone.utc)
        db.commit()
        log.info("document %s %s (%d passages)", doc_id, "re-indexed" if force or not unchanged else "unchanged", len(doc.chunks))
    except Exception as exc:
        db.rollback()  # the previous passages stay as they were
        doc = db.get(RagDocument, doc_id)
        if doc is None:
            return None
        doc.index_status, doc.index_error = IndexStatus.failed, _error_message(exc)
        db.commit()
        log.warning("document %s not indexed: %s", doc_id, doc.index_error)
    return doc


def run_in_background(session_factory: Callable[[], Session], doc_id: int, force: bool = False) -> None:
    """Entry point of the background task: its own session (the request's one is closed by then)."""
    with session_factory() as db:
        process_document(db, doc_id, force=force)
