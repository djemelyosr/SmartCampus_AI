from uuid import UUID
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.config import settings
from app.models import DocumentChangeEvent, DocumentChunk, DocumentSource, DocumentSyncRun, Program, Role, User
from app.chunking import repair_text_encoding, split_text
from app.synchronization import process_sync_run


PASSWORD = "correct-horse-battery"


def test_chunking_repairs_encoding_and_splits_long_paragraphs() -> None:
    assert repair_text_encoding("Ã‰tablissement : IIT") == "Établissement : IIT"
    chunks = split_text("ADMISSION | IIT\n\n" + ("Établissement officiel. " * 160), max_chars=1200, overlap=160)
    assert len(chunks) > 1
    assert max(len(chunk.content) for chunk in chunks) <= 1200
    assert chunks[0].section == "ADMISSION | IIT"


def test_chunk_overlap_keeps_sentence_boundaries() -> None:
    text = (
        "Première phrase sur la formation et ses objectifs. "
        "Deuxième phrase qui décrit les compétences développées. "
        "Troisième phrase consacrée aux débouchés professionnels."
    )
    text = text * 3
    chunks = split_text(text, max_chars=200, overlap=60)
    assert len(chunks) > 1
    assert all(not chunk.content.startswith(("phrase", "qui décrit", "professionnels")) for chunk in chunks[1:])


def register_and_token(client: TestClient, email: str) -> str:
    client.post("/api/v1/auth/register", json={"email": email, "full_name": "Document Manager", "password": PASSWORD})
    return client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).json()["access_token"]


def set_role(client: TestClient, email: str, role: Role) -> None:
    db = client.app.state.session_factory()
    try:
        user = db.scalar(select(User).where(User.email == email))
        user.role = role.value
        db.commit()
    finally:
        db.close()


def test_document_lifecycle_is_scoped_and_public_only_after_publish() -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "iit-docs@example.com")
        set_role(client, "iit-docs@example.com", Role.ACADEMIC_IIT)
        headers = {"Authorization": f"Bearer {token}"}
        files = {"file": ("catalogue.pdf", b"official IIT content", "application/pdf")}
        data = {
            "institution": "IIT", "title": "Catalogue IIT", "category": "catalogue",
            "source_uri": "https://iit.tn/",
        }
        created = client.post("/api/v1/documents", headers=headers, files=files, data=data)
        assert created.status_code == 201, created.text
        document = created.json()
        assert document["status"] == "draft"
        assert document["category"] == "catalogue"
        assert document["program_id"] is None
        assert Path(settings.document_storage_dir, document["storage_key"]).exists()
        assert document["checksum_sha256"]

        assert client.get("/api/v1/documents").json() == []
        published = client.post(f"/api/v1/documents/{document['id']}/publish", headers=headers)
        assert published.status_code == 200
        assert published.json()["status"] == "published"
        assert len(client.get("/api/v1/documents").json()) == 1

        changes = client.get(f"/api/v1/documents/{document['id']}/changes", headers=headers)
        assert changes.status_code == 200
        assert [event["action"] for event in changes.json()] == ["created", "published"]

        runs = client.get(f"/api/v1/documents/{document['id']}/sync-runs", headers=headers)
        assert runs.status_code == 200
        assert len(runs.json()) == 2
        assert {run["status"] for run in runs.json()} == {"queued"}

        updated = client.patch(f"/api/v1/documents/{document['id']}", headers=headers, json={"title": "Catalogue IIT 2026"})
        assert updated.status_code == 200
        assert updated.json()["status"] == "draft"


def test_document_changes_are_recorded_for_sync() -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "iit-change-events@example.com")
        set_role(client, "iit-change-events@example.com", Role.ACADEMIC_IIT)
        headers = {"Authorization": f"Bearer {token}"}
        created = client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("catalogue.txt", b"official content", "text/plain")},
            data={"institution": "IIT", "title": "Catalogue changements", "source_uri": "https://iit.tn/"},
        )
        assert created.status_code == 201, created.text
        document_id = created.json()["id"]
        assert client.post(f"/api/v1/documents/{document_id}/publish", headers=headers).status_code == 200
        assert client.patch(
            f"/api/v1/documents/{document_id}", headers=headers, json={"title": "Catalogue changements 2026"}
        ).status_code == 200
        assert client.delete(f"/api/v1/documents/{document_id}", headers=headers).status_code == 200

        db = client.app.state.session_factory()
        try:
            events = list(
                db.scalars(
                    select(DocumentChangeEvent)
                    .where(DocumentChangeEvent.document_source_id == UUID(document_id))
                    .order_by(DocumentChangeEvent.created_at)
                ).all()
            )
            assert [event.action for event in events] == ["created", "published", "updated", "withdrawn"]
            assert events[0].new_status == "draft"
            assert events[1].previous_status == "draft"
            assert events[2].previous_status == "published"
            assert events[2].new_status == "draft"
            assert events[3].new_status == "withdrawn"
        finally:
            db.close()


def test_sync_run_replaces_chunks_without_duplicates(monkeypatch) -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "iit-sync-worker@example.com")
        set_role(client, "iit-sync-worker@example.com", Role.ACADEMIC_IIT)
        headers = {"Authorization": f"Bearer {token}"}
        created = client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("catalogue.txt", b"Titre. Programme officiel IIT. Admission.", "text/plain")},
            data={"institution": "IIT", "title": "Catalogue synchronisation", "source_uri": "https://iit.tn/"},
        )
        document_id = created.json()["id"]
        client.post(f"/api/v1/documents/{document_id}/publish", headers=headers)
        monkeypatch.setattr(
            "app.synchronization.embed_texts",
            lambda texts: ("test-embedding-model", [[0.6, 0.8] for _ in texts]),
        )
        db = client.app.state.session_factory()
        try:
            run = db.scalar(
                select(DocumentSyncRun)
                .where(DocumentSyncRun.document_source_id == UUID(document_id))
                .order_by(DocumentSyncRun.started_at.desc())
            )
            process_sync_run(db, run.id)
            first_count = db.query(DocumentChunk).filter(DocumentChunk.document_source_id == UUID(document_id)).count()
            process_sync_run(db, run.id)
            second_count = db.query(DocumentChunk).filter(DocumentChunk.document_source_id == UUID(document_id)).count()
            assert run.status == "succeeded"
            assert first_count == second_count > 0
        finally:
            db.close()


def test_candidate_cannot_create_or_modify_documents() -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "candidate-docs@example.com")
        response = client.post(
            "/api/v1/documents",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("doc.pdf", b"x", "application/pdf")},
            data={"institution": "IIT", "title": "Document"},
        )
        assert response.status_code == 403


def test_document_keeps_program_association() -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "iit-program-docs@example.com")
        set_role(client, "iit-program-docs@example.com", Role.ACADEMIC_IIT)
        db = client.app.state.session_factory()
        try:
            program = Program(institution="IIT", name="Licence Big Data", level="bachelor")
            db.add(program)
            db.commit()
            db.refresh(program)
            program_id = str(program.id)
        finally:
            db.close()

        response = client.post(
            "/api/v1/documents",
            headers={"Authorization": f"Bearer {token}"},
            files={"file": ("big-data.txt", b"official content", "text/plain")},
            data={"institution": "IIT", "title": "Programme Big Data", "category": "programme", "program_id": program_id},
        )
        assert response.status_code == 201, response.text
        assert response.json()["program_id"] == program_id


def test_extracts_text_and_reports_extraction_metadata(monkeypatch) -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "iit-extraction@example.com")
        set_role(client, "iit-extraction@example.com", Role.ACADEMIC_IIT)
        headers = {"Authorization": f"Bearer {token}"}
        created = client.post(
            "/api/v1/documents",
            headers=headers,
            files={"file": ("catalogue.txt", b"Titre officiel\nProgramme Big Data", "text/plain")},
            data={"institution": "IIT", "title": "Catalogue", "source_uri": "https://iit.tn/"},
        )
        assert created.status_code == 201, created.text
        document_id = created.json()["id"]

        extracted = client.post(f"/api/v1/documents/{document_id}/extract", headers=headers)
        assert extracted.status_code == 200, extracted.text
        payload = extracted.json()
        assert payload["status"] == "succeeded"
        assert payload["character_count"] > 0
        assert "Programme Big Data" in payload["extracted_text"]

        fetched = client.get(f"/api/v1/documents/{document_id}/extraction", headers=headers)
        assert fetched.status_code == 200
        assert fetched.json()["id"] == payload["id"]

        monkeypatch.setattr(
            "app.documents.embed_texts",
            lambda texts: ("test-embedding-model", [[0.6, 0.8] for _ in texts]),
        )
        chunks = client.post(
            f"/api/v1/documents/{document_id}/chunks?max_chars=200&overlap=20",
            headers=headers,
        )
        assert chunks.status_code == 200, chunks.text
        assert chunks.json()[0]["embedding_model"] == "test-embedding-model"
        assert chunks.json()[0]["metadata_json"]["institution"] == "IIT"


def test_vector_search_returns_only_published_documents(monkeypatch) -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        db = client.app.state.session_factory()
        try:
            published = DocumentSource(
                institution="IIT", title="Catalogue officiel", category="catalogue",
                original_filename="catalogue.txt", storage_key="published.txt",
                source_uri="https://iit.tn/", checksum_sha256="a" * 64,
                content_type="text/plain", status="published",
            )
            draft = DocumentSource(
                institution="IIT", title="Brouillon interne", category="catalogue",
                original_filename="draft.txt", storage_key="draft.txt",
                source_uri="https://iit.tn/", checksum_sha256="b" * 64,
                content_type="text/plain", status="draft",
            )
            duplicate = DocumentSource(
                institution="IIT", title="Version publiée précédente", category="catalogue",
                original_filename="previous.txt", storage_key="previous.txt",
                source_uri="https://iit.tn/archives", checksum_sha256="c" * 64,
                content_type="text/plain", status="published",
            )
            db.add_all([published, draft, duplicate])
            db.flush()
            db.add_all([
                DocumentChunk(document_source_id=published.id, chunk_index=0,
                              content="La Licence Big Data est publiée.", embedding=[1.0, 0.0],
                              embedding_model="test", metadata_json={}),
                DocumentChunk(document_source_id=draft.id, chunk_index=0,
                              content="Information confidentielle du brouillon.", embedding=[0.99, 0.01],
                              embedding_model="test", metadata_json={}),
                DocumentChunk(document_source_id=duplicate.id, chunk_index=0,
                              content="La   Licence Big Data est publiée.", embedding=[1.0, 0.0],
                              embedding_model="test", metadata_json={}),
            ])
            db.commit()
        finally:
            db.close()

        monkeypatch.setattr("app.documents.embed_texts", lambda texts: ("test", [[1.0, 0.0] for _ in texts]))
        response = client.get("/api/v1/documents/search?query=Licence%20Big%20Data&limit=10")
        assert response.status_code == 200, response.text
        results = response.json()["results"]
        assert len(results) == 1
        assert results[0]["document_title"] == "Catalogue officiel"
        assert results[0]["content"] == "La Licence Big Data est publiée."

        monkeypatch.setattr("app.documents.embed_texts", lambda texts: ("test", [[0.6, 0.8] for _ in texts]))
        filtered = client.get("/api/v1/documents/search?query=Licence%20Big%20Data&min_score=0.9")
        assert filtered.status_code == 200
        assert filtered.json()["results"] == []


def test_vector_search_scopes_academic_user_to_institution(monkeypatch) -> None:
    with TestClient(create_app("sqlite://", auto_create_tables=True)) as client:
        token = register_and_token(client, "search-iit@example.com")
        set_role(client, "search-iit@example.com", Role.ACADEMIC_IIT)
        monkeypatch.setattr("app.documents.embed_texts", lambda texts: ("test", [[1.0, 0.0] for _ in texts]))
        response = client.get(
            "/api/v1/documents/search?query=formation&institution=ISB",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 403
