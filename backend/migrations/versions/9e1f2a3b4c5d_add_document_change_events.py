"""record document changes for automatic vector synchronization

Revision ID: 9e1f2a3b4c5d
Revises: 8c9d0e1f2345
"""

from alembic import op
import sqlalchemy as sa


revision = "9e1f2a3b4c5d"
down_revision = "8c9d0e1f2345"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_change_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_source_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("previous_status", sa.String(length=16), nullable=True),
        sa.Column("new_status", sa.String(length=16), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('created', 'updated', 'published', 'withdrawn')",
            name="ck_document_change_events_action",
        ),
        sa.ForeignKeyConstraint(["document_source_id"], ["document_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_change_events_document_source_id", "document_change_events", ["document_source_id"])
    op.create_index(
        "ix_document_change_events_document_created",
        "document_change_events",
        ["document_source_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_change_events_document_created", table_name="document_change_events")
    op.drop_index("ix_document_change_events_document_source_id", table_name="document_change_events")
    op.drop_table("document_change_events")
