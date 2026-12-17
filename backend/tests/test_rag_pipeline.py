"""SA-49 / SA-50 / SA-54 / SA-55: document processing, changes and errors, answers generated from the passages, sources.

The unit tests run everywhere (SQLite). The end-to-end tests need PostgreSQL + pgvector: set TEST_PGVECTOR_URL to a
DEDICATED, disposable database (its tables are dropped), see tests/test_vector_store.py.
"""

import io
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.agents import llm
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import create_tables, get_db
from app.main import app as api
from app.models.models import DocumentChunk, Role, User
from app.models.rag import IndexStatus, RagDocument
from app.seed_rag import seed_rag_test_documents
from app.services import document_answer, embeddings, ingestion, vector_store
from app.services.embeddings import EmbeddingError, HashingEmbedder, OpenAICompatibleEmbedder

PG_URL = os.environ.get("TEST_PGVECTOR_URL")
pg = pytest.mark.skipif(not PG_URL, reason="TEST_PGVECTOR_URL not set (PostgreSQL + pgvector needed)")

GUIDE = """Guide des bourses ISB 2026 (document de test)

Bourse d'excellence ISB : les bacheliers ayant une moyenne supérieure à 16 obtiennent une réduction de 30 % des frais.

Demande de bourse : le formulaire est déposé au service de la scolarité avant le 31 octobre."""


def _pdf(text: str) -> bytes:
    """A minimal one-page PDF containing `text` (valid cross-reference table)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, obj in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


# --- SA-49: extraction and chunking -------------------------------------------------------------------------------------

def test_extract_txt_keeps_pages_and_rejects_bad_files():
    pages = ingestion.extract_pages("guide.txt", "Page un.\fPage deux.".encode())
    assert pages == [(1, "Page un."), (2, "Page deux.")]
    assert ingestion.extract_pages("notes.md", "# Titre\n\nTexte".encode("cp1252")) == [(None, "# Titre\n\nTexte")]
    with pytest.raises(ingestion.IngestionError, match="unsupported"):
        ingestion.extract_pages("photo.png", b"\x89PNG")
    with pytest.raises(ingestion.IngestionError, match="no text"):
        ingestion.extract_pages("vide.txt", b"   \n ")
    with pytest.raises(ingestion.IngestionError, match="unreadable PDF"):
        ingestion.extract_pages("faux.pdf", b"not a pdf")


def test_extract_pdf_and_docx():
    pages = ingestion.extract_pages("frais.pdf", _pdf("Frais de scolarite ISB : 6 500 dinars par an"))
    assert pages[0][0] == 1 and "6 500 dinars" in pages[0][1]
    import docx

    d = docx.Document()
    d.add_paragraph("Calendrier : dépôt des dossiers avant le 15 septembre.")
    table = d.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Licence", "3 ans"
    buf = io.BytesIO()
    d.save(buf)
    (page, text), = ingestion.extract_pages("calendrier.docx", buf.getvalue())
    assert page is None and "15 septembre" in text and "Licence | 3 ans" in text


def test_chunking_groups_paragraphs_keeps_pages_and_bounds_size():
    long = " ".join(f"Phrase numéro {i} du règlement des examens." for i in range(60))
    chunks = ingestion.chunk_pages([(1, "Court A.\n\nCourt B."), (2, long)], size=300, overlap=60)
    assert chunks[0] == {"text": "Court A.\n\nCourt B.", "page": 1}  # small paragraphs grouped, never across pages
    rest = chunks[1:]
    assert len(rest) > 3 and all(c["page"] == 2 and len(c["text"]) <= 300 for c in rest)
    # consecutive pieces of a long paragraph share some context
    assert rest[0]["text"].split()[-1] in rest[1]["text"]


# --- SA-49: real embedding model behind an OpenAI-compatible API --------------------------------------------------------

class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_openai_embedder_normalises_and_checks_dimension(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout):
        body = json.loads(req.data)
        calls.append(body)
        return _Resp(json.dumps({"data": [{"index": i, "embedding": [3.0, 4.0]} for i, _ in enumerate(body["input"])]}).encode())

    monkeypatch.setattr(embeddings.urllib.request, "urlopen", fake_urlopen)
    e = OpenAICompatibleEmbedder(base_url="http://emb/v1", model="m", api_key="", dim=2)
    assert e.embed(["a", "b"]) == [[0.6, 0.8], [0.6, 0.8]]
    assert calls[0] == {"model": "m", "input": ["a", "b"]}
    with pytest.raises(EmbeddingError, match="dimension"):
        OpenAICompatibleEmbedder(base_url="http://emb/v1", model="m", dim=768).embed(["a"])

    def down(req, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(embeddings.urllib.request, "urlopen", down)
    with pytest.raises(EmbeddingError, match="unavailable"):
        e.embed(["a"])


def test_embedding_provider_setting(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "openai")
    assert isinstance(embeddings.build_embedder(), OpenAICompatibleEmbedder)
    monkeypatch.setattr(settings, "embedding_provider", "hashing")
    assert isinstance(embeddings.build_embedder(), HashingEmbedder)
    monkeypatch.setattr(settings, "embedding_provider", "nope")
    with pytest.raises(ValueError):
        embeddings.build_embedder()


# --- SA-54: prompt and checks of the generated answer -------------------------------------------------------------------

PASSAGES = [
    {"text": "Frais de scolarité ISB : le parcours en gestion coûte 6 500 dinars par an, payables en trois versements.",
     "title": "Frais ISB", "page": 1, "source": "isb.pdf", "score": 0.6, "document_id": 1, "chunk_id": 1},
    {"text": "Modalités de paiement ISB : virement bancaire, chèque ou espèces.",
     "title": "Frais ISB", "page": 2, "source": "isb.pdf", "score": 0.4, "document_id": 1, "chunk_id": 2},
]


def test_prompt_numbers_passages_and_states_the_rules():
    system, user = document_answer.build_messages("Combien coûte l'ISB ?", PASSAGES, "arabizi")
    assert "UNIQUEMENT" in system["content"] and "Arabizi" in system["content"] and document_answer.NO_ANSWER in system["content"]
    assert "[1] (Frais ISB — p. 1)" in user["content"] and "[2] (Frais ISB — p. 2)" in user["content"]
    assert user["content"].endswith("Question : Combien coûte l'ISB ?")


def test_generated_answer_checks():
    q = "Combien coûte la gestion à l'ISB ?"
    assert document_answer.check_answer("La gestion coûte 6 500 dinars par an [1], en trois versements [1].", PASSAGES, q, "fr") is None
    assert document_answer.check_answer("Elle coûte 7 000 dinars [1].", PASSAGES, q, "fr") == "numbers_not_in_sources"
    assert document_answer.check_answer("6 500 dinars [3].", PASSAGES, q, "fr") == "unknown_citation"
    assert document_answer.check_answer("Soumha 6 500 dinar fel 3am [1].", PASSAGES, q, "tn") == "wrong_script"
    assert document_answer.check_answer("", PASSAGES, q, "fr") == "empty"


def test_extractive_answer_cites_each_passage():
    text = document_answer.extractive_answer("frais gestion ISB", PASSAGES, "fr")
    assert text.startswith("D’après les documents officiels") and "6 500 dinars" in text and "[1]" in text and "[2]" in text


def test_arabizi_question_gets_french_search_words():
    q = document_answer.retrieval_query("9adech el ma3alim fel ISB ?", "arabizi")
    assert "frais de scolarité" in q
    assert document_answer.retrieval_query("Quels sont les débouchés ?", "fr").startswith("Quels sont les débouchés ?")


# --- SA-49 / SA-50 / SA-55 through the API without a vector database (SQLite) -------------------------------------------

def _staff(client, role: Role, email: str) -> dict:
    db = next(api.dependency_overrides[get_db]())
    u = User(email=email, full_name=email, role=role, hashed_password=hash_password("a-long-test-password"))
    db.add(u)
    db.commit()
    return {"Authorization": f"Bearer {create_access_token(str(u.id), role.value)}"}


def _upload(client, headers, name="bourses.txt", data=GUIDE.encode(), **form):
    fields = {"title": "Guide des bourses ISB", "institution": "ISB", "status": "published", **form}
    return client.post("/api/rag/documents", headers=headers, data=fields, files={"file": (name, data, "text/plain")})


def test_answer_api_without_vector_table_is_503(client):
    assert client.post("/api/rag/answer", json={"question": "frais de scolarité"}).status_code == 503


def test_document_api_permissions_and_validation(client, auth, monkeypatch):
    admin = _staff(client, Role.admin, "admin@test.tn")
    iit = _staff(client, Role.iit_head, "iit@test.tn")
    assert _upload(client, auth).status_code == 403  # candidate
    assert client.get("/api/rag/documents").status_code == 401
    assert _upload(client, iit).status_code == 403  # IIT head cannot add an ISB document
    assert _upload(client, admin, name="photo.png").status_code == 415
    assert _upload(client, admin, data=b"").status_code == 422
    assert _upload(client, admin, valid_from="2026-09-01", valid_until="2026-01-01").status_code == 422
    monkeypatch.setattr(settings, "max_upload_bytes", 10)
    assert _upload(client, admin).status_code == 413
    monkeypatch.setattr(settings, "max_upload_bytes", 10 * 1024 * 1024)
    r = _upload(client, iit, institution="")  # a head's document belongs to their institution by default
    assert r.status_code == 201 and r.json()["institution"] == "IIT"
    assert _upload(client, admin).status_code == 201
    assert [d["institution"] for d in client.get("/api/rag/documents", headers=iit).json()] == ["IIT"]
    assert len(client.get("/api/rag/documents", headers=admin).json()) == 2


def test_processing_error_is_recorded_and_document_can_be_deleted(client):
    """SA-50: without a vector database the processing fails cleanly: status `failed` + reason; deletion removes the file."""
    admin = _staff(client, Role.admin, "admin@test.tn")
    doc = _upload(client, admin).json()
    assert doc["index_status"] == "pending"  # answered at once, processed after the response
    after = client.get(f"/api/rag/documents/{doc['id']}", headers=admin).json()
    assert after["index_status"] == "failed" and "vector database unavailable" in after["index_error"]
    stored = list((Path(settings.upload_dir) / "rag").iterdir())
    assert len(stored) == 1
    assert client.delete(f"/api/rag/documents/{doc['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/rag/documents/{doc['id']}", headers=admin).status_code == 404
    assert not stored[0].exists()


# --- End to end on PostgreSQL + pgvector --------------------------------------------------------------------------------

@pytest.fixture()
def pg_client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    engine = create_engine(PG_URL)
    Base.metadata.drop_all(engine)
    create_tables(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as db:
        seed_rag_test_documents(db)
        db.commit()

    def override():
        with Session() as db:
            yield db

    api.dependency_overrides[get_db] = override
    try:
        yield TestClient(api), Session
    finally:
        api.dependency_overrides.clear()
        embeddings.set_embedder(None)
        engine.dispose()


def _token(Session, role: Role, email: str) -> dict:
    with Session() as db:
        u = User(email=email, full_name=email, role=role, hashed_password=hash_password("a-long-test-password"))
        db.add(u)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(str(u.id), role.value)}"}


def _found(c, q: str, text: str, headers=None) -> bool:
    return any(text in p["text"] for p in c.get("/api/rag/search", params={"q": q, "k": 20}, headers=headers or {}).json())


@pg
def test_upload_is_indexed_and_follows_publication(pg_client):
    """SA-49: upload -> automatic indexing; SA-50: publication changes apply to the search at once."""
    c, Session = pg_client
    admin = _token(Session, Role.admin, "admin@test.tn")
    doc = _upload(c, admin, status="draft").json()
    doc = c.get(f"/api/rag/documents/{doc['id']}", headers=admin).json()
    assert doc["index_status"] == "indexed" and doc["chunk_count"] >= 1 and doc["index_error"] is None
    passages = c.get(f"/api/rag/documents/{doc['id']}/passages", headers=admin).json()
    assert any("31 octobre" in p["text"] for p in passages)
    assert not _found(c, "bourse d'excellence", "réduction de 30 %")  # draft: never returned
    assert c.patch(f"/api/rag/documents/{doc['id']}", headers=admin, json={"status": "published"}).json()["published_at"]
    assert _found(c, "bourse d'excellence", "réduction de 30 %")
    c.patch(f"/api/rag/documents/{doc['id']}", headers=admin, json={"active": False})
    assert not _found(c, "bourse d'excellence", "réduction de 30 %")
    c.patch(f"/api/rag/documents/{doc['id']}", headers=admin, json={"active": True, "audience": "staff"})
    assert not _found(c, "bourse d'excellence", "réduction de 30 %")
    assert _found(c, "bourse d'excellence", "réduction de 30 %", headers=admin)
    assert c.patch(f"/api/rag/documents/{doc['id']}", headers=admin, json={"status": None}).status_code == 422


@pg
def test_new_version_reindexed_only_when_text_changes(pg_client):
    c, Session = pg_client
    admin = _token(Session, Role.admin, "admin@test.tn")
    doc_id = _upload(c, admin).json()["id"]
    with Session() as db:
        before = db.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id == doc_id)).all()
    same = c.put(f"/api/rag/documents/{doc_id}/file", headers=admin, files={"file": ("bourses-v2.txt", GUIDE.encode())})
    assert same.status_code == 200
    with Session() as db:  # same text: passages untouched
        assert db.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id == doc_id)).all() == before
        assert db.get(RagDocument, doc_id).index_status == IndexStatus.indexed
    new = GUIDE.replace("31 octobre", "15 novembre")
    c.put(f"/api/rag/documents/{doc_id}/file", headers=admin, files={"file": ("bourses-v3.txt", new.encode())})
    assert _found(c, "demande de bourse formulaire", "15 novembre")
    assert not _found(c, "demande de bourse formulaire", "31 octobre")
    assert len(list((Path(settings.upload_dir) / "rag").iterdir())) == 1  # old versions' files removed


@pg
def test_embedding_failure_keeps_previous_passages(pg_client):
    c, Session = pg_client
    admin = _token(Session, Role.admin, "admin@test.tn")
    doc_id = _upload(c, admin).json()["id"]

    class Down:
        dim = settings.embedding_dim

        def embed(self, texts):
            raise EmbeddingError("embedding service unavailable (test)")

    embeddings.set_embedder(Down())
    assert c.post(f"/api/rag/documents/{doc_id}/reindex", headers=admin, params={"force": True}).status_code == 202
    embeddings.set_embedder(None)
    doc = c.get(f"/api/rag/documents/{doc_id}", headers=admin).json()
    assert doc["index_status"] == "failed" and "embedding service unavailable" in doc["index_error"]
    assert doc["chunk_count"] >= 1 and _found(c, "bourse d'excellence", "réduction de 30 %")  # still answered
    c.post(f"/api/rag/documents/{doc_id}/reindex", headers=admin)  # retry once the service is back
    assert c.get(f"/api/rag/documents/{doc_id}", headers=admin).json()["index_status"] == "indexed"


@pg
def test_delete_removes_passages_and_reindex_all(pg_client):
    c, Session = pg_client
    admin = _token(Session, Role.admin, "admin@test.tn")
    iit = _token(Session, Role.iit_head, "iit@test.tn")
    doc_id = _upload(c, admin).json()["id"]
    assert c.delete(f"/api/rag/documents/{doc_id}", headers=iit).status_code == 403  # ISB document
    assert c.post("/api/rag/documents/reindex-all", headers=iit).status_code == 403
    r = c.post("/api/rag/documents/reindex-all", headers=admin)
    assert r.status_code == 202 and r.json()["scheduled"] == 7
    with Session() as db:
        assert set(db.scalars(select(RagDocument.index_status))) == {IndexStatus.indexed}
    assert c.delete(f"/api/rag/documents/{doc_id}", headers=admin).status_code == 204
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(DocumentChunk).where(DocumentChunk.document_id == doc_id)) == 0
    assert not _found(c, "bourse d'excellence", "réduction de 30 %", headers=admin)


@pg
def test_answer_api_returns_sources_and_falls_back_without_llm(pg_client):
    """SA-54 / SA-55: answer built from the passages, with numbered sources; extractive when the LLM is off."""
    c, _ = pg_client
    r = c.post("/api/rag/answer", json={"question": "Quels sont les frais de scolarité à l'ISB ?"}).json()
    assert r["found"] and not r["used_llm"] and r["fallback"] == "llm_disabled"
    assert "6 500 dinars" in r["answer"]
    top = r["sources"][0]
    assert top["title"].startswith("Frais de scolarité ISB") and top["page"] == 1 and top["label"].endswith("· p. 1")
    assert all("9 999" not in s["excerpt"] for s in r["sources"])  # the draft never leaks
    none = c.post("/api/rag/answer", json={"question": "Quelle est la couleur du ciel sur Mars ?"}).json()
    assert not none["found"] and none["sources"] == [] and "conseiller" in none["answer"]


@pg
def test_answer_uses_llm_and_rejects_invented_numbers(pg_client, monkeypatch):
    c, _ = pg_client
    monkeypatch.setattr(settings, "llm_enabled", True)
    prompts = []

    def fake_post(messages):
        prompts.append(messages)
        return "La gestion à l'ISB coûte 6 500 dinars par an [1]."

    monkeypatch.setattr(llm, "_post", fake_post)
    r = c.post("/api/rag/answer", json={"question": "Combien coûtent les frais de scolarité de l'ISB ?"}).json()
    assert r["used_llm"] and r["answer"].endswith("[1].") and len(r["sources"]) == 1
    assert "6 500 dinars" in prompts[0][1]["content"] and "9 999" not in prompts[0][1]["content"]

    monkeypatch.setattr(llm, "_post", lambda m: "Les frais sont de 4 200 dinars [1].")
    r = c.post("/api/rag/answer", json={"question": "Combien coûtent les frais de scolarité de l'ISB ?"}).json()
    assert not r["used_llm"] and r["fallback"] == "numbers_not_in_sources" and "4 200" not in r["answer"]

    def down(m):
        raise TimeoutError

    monkeypatch.setattr(llm, "_post", down)
    r = c.post("/api/rag/answer", json={"question": "Combien coûtent les frais de scolarité de l'ISB ?"}).json()
    assert r["found"] and r["fallback"] == "llm_unavailable"


@pg
def test_chat_agent_answers_from_documents_with_sources(pg_client):
    """SA-55: the chat agent uses the documents when the catalogue has nothing, and returns their sources."""
    c, Session = pg_client
    admin = _token(Session, Role.admin, "admin@test.tn")
    _upload(c, admin)
    r = c.post("/api/conversations/guest/messages", json={"content": "Comment obtenir une bourse d'excellence ?", "state": None})
    assert r.status_code == 200
    meta = r.json()["meta"]
    assert meta["action"] == "rag_documents"
    assert "30 %" in r.json()["content"]
    assert meta["documents"]["sources"][0]["title"] == "Guide des bourses ISB"
    assert any(s.startswith("Guide des bourses ISB") for s in meta["sources"])
