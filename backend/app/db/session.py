import logging
import sqlite3
from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base


@event.listens_for(Engine, "connect")
def _sqlite_translate(dbapi_conn, _record) -> None:
    """SQLite (unit tests only) has no translate(): register it so the accent-insensitive catalogue search runs there too."""
    if isinstance(dbapi_conn, sqlite3.Connection):
        dbapi_conn.create_function(
            "translate", 3, lambda s, a, b: None if s is None else str(s).translate(str.maketrans(a, b)), deterministic=True
        )


# PostgreSQL only: the application no longer ships a file-based (SQLite) database.
engine = create_engine(settings.database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

# Tables that need the pgvector extension (RAG index).
POSTGRES_ONLY_TABLES = {"document_chunks"}


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


def create_tables(bind: Engine) -> None:
    """Create the schema on PostgreSQL (with pgvector when available).

    The in-memory SQLite branch only serves the unit tests (no persisted database).
    """
    import app.models  # noqa: F401  (register tables)

    if bind.dialect.name == "sqlite":
        tables = [t for n, t in Base.metadata.tables.items() if n not in POSTGRES_ONLY_TABLES]
        Base.metadata.create_all(bind, tables=tables)
        return
    try:
        with bind.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception:
        # PostgreSQL without pgvector (e.g. postgres:16-alpine): create everything except the vector tables.
        tables = [t for n, t in Base.metadata.tables.items() if n not in POSTGRES_ONLY_TABLES]
        Base.metadata.create_all(bind, tables=tables)
        _migrate(bind)
        return
    Base.metadata.create_all(bind)
    _migrate(bind)


def _migrate(bind: Engine) -> None:
    """Tiny additive migrations for databases created before a column existed (no Alembic yet)."""
    if bind.dialect.name != "postgresql":
        return
    with bind.begin() as conn:
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE"))
        # Access requests: accounts that existed before are approved (they could already sign in).
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS requested_role VARCHAR(20)"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS approval_status VARCHAR(16) NOT NULL DEFAULT 'approved'"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS reviewed_by_id INTEGER REFERENCES users(id)"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS review_note VARCHAR(500)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_approval_status ON users (approval_status)"))
        # Blocked accounts (distinct from inactive ones): reason, date and administrator are kept.
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN NOT NULL DEFAULT FALSE"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS blocked_reason VARCHAR(500)"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMPTZ"))
        conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS blocked_by_id INTEGER REFERENCES users(id)"))
        # Official information (publication status + validity period). Items entered before this existed were already
        # visible to candidates, so they are backfilled as published; new items start as drafts (ORM default).
        # Interview planning by the team: mode of the interview and rescheduling proposals.
        conn.execute(text("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS mode VARCHAR(32) NOT NULL DEFAULT 'Visioconférence'"))
        conn.execute(text("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS reschedule_of_id INTEGER REFERENCES appointments(id)"))
        for col, typ in (("interview_prep", "TEXT"), ("interview_report", "TEXT"), ("interview_outcome", "VARCHAR(32)"),
                         ("interview_outcome_note", "TEXT"), ("interview_reported_at", "TIMESTAMPTZ"),
                         ("interview_reported_by_id", "INTEGER REFERENCES users(id)"), ("decision", "VARCHAR(16)"),
                         ("decision_note", "TEXT"), ("decided_at", "TIMESTAMPTZ"), ("decided_by_id", "INTEGER REFERENCES users(id)"),
                         ("requested_documents", "JSON NOT NULL DEFAULT '[]'")):
            conn.execute(text(f"ALTER TABLE pre_registrations ADD COLUMN IF NOT EXISTS {col} {typ}"))
        for table in ("fees", "admission_conditions"):
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'published'"))
            conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN status DROP DEFAULT"))
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS valid_from DATE"))
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS valid_until DATE"))
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS academic_year VARCHAR(9)"))
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ"))
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS published_by_id INTEGER REFERENCES users(id)"))
            conn.execute(text(f"UPDATE {table} SET published_at = created_at WHERE status = 'published' AND published_at IS NULL"))
            conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_status ON {table} (status)"))
        # SA-78: who wrote an interview question (the team, or the LLM before a head validated it).
        conn.execute(text("ALTER TABLE interview_questions ADD COLUMN IF NOT EXISTS source VARCHAR(8) NOT NULL DEFAULT 'equipe'"))
        # SA-79 (agent): the bank copied at the start, and the number of main questions planned.
        conn.execute(text("ALTER TABLE ai_interviews ADD COLUMN IF NOT EXISTS pool JSON NOT NULL DEFAULT '[]'"))
        conn.execute(text("ALTER TABLE ai_interviews ADD COLUMN IF NOT EXISTS planned INTEGER"))
    # SA-75: one active appointment per slot and interviewer, enforced by the database. Own transaction: an old database that
    # already holds two active appointments on the same slot must not stop the start-up (the API checks keep working).
    try:
        with bind.begin() as conn:
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_appointments_active_slot ON appointments "
                              "(scheduled_at, COALESCE(interviewer_id, 0)) WHERE status IN ('proposed', 'confirmed')"))
    except Exception:
        logging.getLogger("smartcampus").warning("uq_appointments_active_slot not created: two active appointments share a slot")
    # SA-49 / SA-50: processing state of the official documents. Documents indexed before this existed are "indexed".
    with bind.begin() as conn:
        if conn.execute(text("SELECT to_regclass('rag_documents')")).scalar():
            for col, typ in (("file_path", "VARCHAR(512)"), ("original_filename", "VARCHAR(255)"),
                             ("index_status", "VARCHAR(16) NOT NULL DEFAULT 'indexed'"), ("index_error", "TEXT"),
                             ("indexed_at", "TIMESTAMPTZ"), ("created_by_id", "INTEGER REFERENCES users(id) ON DELETE SET NULL")):
                conn.execute(text(f"ALTER TABLE rag_documents ADD COLUMN IF NOT EXISTS {col} {typ}"))
            conn.execute(text("ALTER TABLE rag_documents ALTER COLUMN index_status DROP DEFAULT"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_rag_documents_index_status ON rag_documents (index_status)"))
    # SA-46: a document_chunks table created by an older version (no link to its document). Its old rows have no document,
    # so the search (joined on published documents) never returns them.
    with bind.begin() as conn:
        if conn.execute(text("SELECT to_regclass('document_chunks')")).scalar():
            conn.execute(text("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS document_id INTEGER "
                              "REFERENCES rag_documents(id) ON DELETE CASCADE"))
            conn.execute(text("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS chunk_index INTEGER NOT NULL DEFAULT 0"))
            conn.execute(text("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS page INTEGER"))
            conn.execute(text("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_document_chunks_document_id ON document_chunks (document_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw ON document_chunks "
                              "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"))


def init_db() -> None:
    from app.seed import seed_programs, seed_team_accounts
    from app.seed_catalog import seed_catalog
    from app.seed_interview import seed_interview_bank
    from app.seed_official import seed_official_catalog, set_demo_programs_active

    create_tables(engine)
    with SessionLocal() as db:
        seed_official_catalog(db)
        seed_interview_bank(db)  # SA-78: starting interview questions and criteria (only while the tables are empty)
        if settings.seed_demo_catalog:
            seed_programs(db)
            seed_catalog(db)
        set_demo_programs_active(db, settings.seed_demo_catalog)
        seed_team_accounts(db)
        if settings.seed_rag_test_documents:
            from app.seed_rag import seed_rag_test_documents

            seed_rag_test_documents(db)
