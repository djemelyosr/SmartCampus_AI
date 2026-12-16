"""add category and program link to document sources

Revision ID: 6d2c4e8a1f90
Revises: 4c2f7a1e9b5d
"""

from alembic import op
import sqlalchemy as sa


revision = "6d2c4e8a1f90"
down_revision = "4c2f7a1e9b5d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_sources", sa.Column("category", sa.String(length=80), nullable=True))
    op.add_column("document_sources", sa.Column("program_id", sa.Uuid(), nullable=True))
    op.create_index("ix_document_sources_program_id", "document_sources", ["program_id"])
    op.create_foreign_key(
        "fk_document_sources_program_id_programs",
        "document_sources",
        "programs",
        ["program_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute("UPDATE document_sources SET category = 'general' WHERE category IS NULL")
    op.alter_column("document_sources", "category", nullable=False, server_default="general")


def downgrade() -> None:
    op.drop_constraint("fk_document_sources_program_id_programs", "document_sources", type_="foreignkey")
    op.drop_index("ix_document_sources_program_id", table_name="document_sources")
    op.drop_column("document_sources", "program_id")
    op.drop_column("document_sources", "category")
