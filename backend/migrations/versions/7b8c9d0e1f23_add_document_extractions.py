"""store extracted text and extraction diagnostics

Revision ID: 7b8c9d0e1f23
Revises: 6d2c4e8a1f90
"""

from alembic import op
import sqlalchemy as sa


revision = "7b8c9d0e1f23"
down_revision = "6d2c4e8a1f90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_extractions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_source_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("extracted_text", sa.Text(), nullable=False),
        sa.Column("character_count", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("extracted_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('succeeded', 'incomplete', 'failed')", name="ck_document_extractions_status"),
        sa.ForeignKeyConstraint(["document_source_id"], ["document_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_source_id", name="uq_document_extractions_source"),
    )
    op.create_index("ix_document_extractions_document_source_id", "document_extractions", ["document_source_id"])


def downgrade() -> None:
    op.drop_index("ix_document_extractions_document_source_id", table_name="document_extractions")
    op.drop_table("document_extractions")
