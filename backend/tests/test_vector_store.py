"""SA-46: vector database of the official documents.

The search must only return passages of documents that are published, active, valid today and allowed for the reader.
The vector table needs PostgreSQL + pgvector: those tests run when TEST_PGVECTOR_URL points to a DEDICATED, disposable
database (its tables are dropped), e.g.
    docker run -d --name sc-pgvector-test -e POSTGRES_USER=sc -e POSTGRES_PASSWORD=sc -e POSTGRES_DB=sc_test \
        -p 127.0.0.1:55433:5432 pgvector/pgvector:pg17
    TEST_PGVECTOR_URL=postgresql+psycopg://sc:sc@127.0.0.1:55433/sc_test pytest tests/test_vector_store.py
"""

import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.core.dates import tn_today
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import create_tables, get_db
from app.main import app as api
from app.models.catalog import PublicationStatus
from app.models.models import DocumentChunk, Institution, Role, User
from app.models.rag import Audience, RagDocument
from app.seed_rag import TEST_DOCUMENTS, seed_rag_test_documents
from app.services import vector_store
from app.services.embeddings import HashingEmbedder

PG_URL = os.environ.get("TEST_PGVECTOR_URL")
pg = pytest.mark.skipif(not PG_URL, reason="TEST_PGVECTOR_URL not set (PostgreSQL + pgvector needed)")

HIDDEN = {d["title"] for d in TEST_DOCUMENTS if d["status"] != PublicationStatus.published or "valid_until" in d}
STAFF_ONLY = {d["title"] for d in TEST_DOCUMENTS if d["audience"] == Audience.staff}


def test_search_api_without_vector_table_is_503(client):
    """SQLite (unit tests) has no vector table: the API says so instead of failing or returning unfiltered data."""
    r = client.get("/api/rag/search", params={"q": "frais de scolarité"})
    assert r.status_code == 503


def test_hashing_embedder_is_normalised_and_deterministic():
    e = HashingEmbedder(dim=64)
    a, b, empty = e.embed(["Frais de scolarité ISB", "frais de scolarite isb", "le la de"])
    assert a == b  # accents and case do not matter
    assert abs(sum(x * x for x in a) - 1) < 1e-9
    assert abs(sum(x * x for x in empty) - 1) < 1e-9  # never a zero vector (cosine distance stays defined)


@pytest.fixture()
def pg_db():
    engine = create_engine(PG_URL)
    Base.metadata.drop_all(engine)
    create_tables(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        assert vector_store.is_available(db), "pgvector extension missing on the test database"
        assert seed_rag_test_documents(db) == len(TEST_DOCUMENTS)
        yield db
    engine.dispose()


def _user(db, role: Role, email: str) -> User:
    u = User(email=email, full_name=email, role=role, hashed_password=hash_password("a-long-test-password"))
    db.add(u)
    db.commit()
    return u


QUERIES = ["frais de scolarité", "dossier de candidature", "grille d'évaluation des entretiens", "règlement des examens",
           "calendrier des inscriptions", "brouillon 9 999 dinars", "conditions d'admission"]


@pg
def test_seed_is_idempotent_and_stores_embeddings(pg_db):
    assert seed_rag_test_documents(pg_db) == 0
    assert pg_db.scalar(select(func.count()).select_from(RagDocument)) == len(TEST_DOCUMENTS)
    chunks = pg_db.scalars(select(DocumentChunk)).all()
    assert len(chunks) == sum(len(d["passages"]) for d in TEST_DOCUMENTS)
    assert all(len(c.embedding) == vector_store.get_embedder().dim and c.document_id for c in chunks)


@pg
@pytest.mark.parametrize("role", [None, Role.candidate])
def test_public_readers_only_get_published_public_valid_documents(pg_db, role):
    user = _user(pg_db, role, "reader@example.com") if role else None
    for q in QUERIES:
        for p in vector_store.search(pg_db, q, user=user, k=20):
            assert p["title"] not in HIDDEN | STAFF_ONLY, (q, p["title"])
            assert p["audience"] == "public"
            assert "9 999" not in p["text"]


@pg
def test_team_members_also_get_internal_documents_but_never_drafts(pg_db):
    head = _user(pg_db, Role.iit_head, "head@example.com")
    titles = {p["title"] for q in QUERIES for p in vector_store.search(pg_db, q, user=head, k=20)}
    assert STAFF_ONLY <= titles
    assert not titles & HIDDEN


@pg
def test_results_are_ranked_by_similarity_with_their_source(pg_db):
    top = vector_store.search(pg_db, "dossier de candidature IIT diplôme du baccalauréat", k=3)[0]
    assert top["title"].startswith("Guide d'admission IIT") and top["page"] == 2
    assert top["source"].endswith("iit-guide-admission-2026.pdf") and 0 < top["score"] <= 1
    isb = vector_store.search(pg_db, "frais", k=5, institution=Institution.ISB)
    assert isb and all(p["institution"] == "ISB" for p in isb)


@pg
def test_unpublishing_expiring_or_deleting_a_document_hides_it(pg_db):
    doc = pg_db.scalar(select(RagDocument).where(RagDocument.title.startswith("Frais de scolarité ISB")))
    q = "frais de scolarité ISB gestion"
    assert any(p["document_id"] == doc.id for p in vector_store.search(pg_db, q))

    doc.status = PublicationStatus.archived
    pg_db.commit()
    assert all(p["document_id"] != doc.id for p in vector_store.search(pg_db, q))

    doc.status, doc.valid_from = PublicationStatus.published, tn_today() + timedelta(days=1)  # not valid yet
    pg_db.commit()
    assert all(p["document_id"] != doc.id for p in vector_store.search(pg_db, q))

    doc.valid_from, doc.active = None, False
    pg_db.commit()
    assert all(p["document_id"] != doc.id for p in vector_store.search(pg_db, q))

    pg_db.delete(doc)
    pg_db.commit()
    assert pg_db.scalar(select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == doc.id)) == 0


@pg
def test_search_api_filters_by_reader(pg_db):
    def override():
        yield pg_db

    api.dependency_overrides[get_db] = override
    try:
        c = TestClient(api)
        q = {"q": "grille d'évaluation des entretiens", "k": 20}
        anon = c.get("/api/rag/search", params=q)
        assert anon.status_code == 200
        assert not {p["title"] for p in anon.json()} & (STAFF_ONLY | HIDDEN)
        head = _user(pg_db, Role.iit_head, "head.api@example.com")
        tok = create_access_token(str(head.id), head.role.value)
        staff = c.get("/api/rag/search", params=q, headers={"Authorization": f"Bearer {tok}"})
        assert staff.status_code == 200 and STAFF_ONLY <= {p["title"] for p in staff.json()}
        assert "embedding" not in staff.json()[0]
    finally:
        api.dependency_overrides.clear()


@pg
def test_agent_retrieval_never_uses_unpublished_or_internal_passages(pg_db):
    from app.agents.rag import retrieve

    for q in QUERIES:
        for r in retrieve(pg_db, q, limit=10):
            assert r["name"] not in HIDDEN | STAFF_ONLY
