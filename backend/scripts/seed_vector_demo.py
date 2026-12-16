"""Insert two RAG documents to verify published-document filtering.

Run after ``alembic upgrade head``. The draft document must never be returned
by ``GET /api/v1/documents/search``.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from sqlalchemy import select

# Allow both ``python scripts/seed_vector_demo.py`` and
# ``python -m scripts.seed_vector_demo`` from the backend/container root.
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.database import create_database_engine, create_session_factory
from app.embeddings import embed_texts
from app.models import DocumentChunk, DocumentSource


DEMO_DOCUMENTS = (
    ("IIT", "Catalogue RAG publié - démonstration", "La Licence Big Data de l'IIT est une formation officielle de démonstration.", "published"),
    ("IIT", "Brouillon RAG non publié - démonstration", "Ce passage ne doit jamais apparaître dans une recherche publique.", "draft"),
)


def main() -> None:
    engine = create_database_engine(settings.database_url)
    db = create_session_factory(engine)()
    try:
        texts = [item[2] for item in DEMO_DOCUMENTS]
        model_name, vectors = embed_texts(texts)
        inserted = 0
        for (institution, title, text, status), vector in zip(DEMO_DOCUMENTS, vectors):
            existing = db.scalar(select(DocumentSource).where(DocumentSource.title == title))
            if existing:
                continue
            document = DocumentSource(
                institution=institution,
                title=title,
                category="demo-rag",
                original_filename=f"{title}.txt",
                storage_key=f"demo-{hashlib.sha256(title.encode()).hexdigest()[:16]}.txt",
                source_uri="https://iit.tn/",
                checksum_sha256=hashlib.sha256(text.encode()).hexdigest(),
                content_type="text/plain",
                status=status,
            )
            db.add(document)
            db.flush()
            db.add(DocumentChunk(
                document_source_id=document.id,
                chunk_index=0,
                content=text,
                embedding=vector,
                embedding_model=model_name,
                metadata_json={"demo": True, "institution": institution},
            ))
            inserted += 1
        db.commit()
        print(f"{inserted} document(s) vectoriel(s) de démonstration inséré(s).")
    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    main()
