"""store embeddings and embedding model metadata for document chunks

Revision ID: 8c9d0e1f2345
Revises: 7b8c9d0e1f23
"""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision = "8c9d0e1f2345"
down_revision = "7b8c9d0e1f23"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("embedding", Vector(384), nullable=True))
    op.add_column("document_chunks", sa.Column("embedding_model", sa.String(length=160), nullable=True))
    zero_vector = "[" + ",".join("0" for _ in range(384)) + "]"
    op.execute(
        sa.text("UPDATE document_chunks SET embedding = CAST(:embedding AS vector) WHERE embedding IS NULL")
        .bindparams(embedding=zero_vector)
    )
    op.execute(
        "UPDATE document_chunks SET embedding_model = "
        "'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2' "
        "WHERE embedding_model IS NULL"
    )
    op.alter_column("document_chunks", "embedding", nullable=False)
    op.alter_column("document_chunks", "embedding_model", nullable=False)


def downgrade() -> None:
    op.drop_column("document_chunks", "embedding_model")
    op.drop_column("document_chunks", "embedding")
