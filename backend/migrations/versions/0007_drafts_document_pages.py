"""court-document drafts, the deponent's saved details, and each document's page text

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def _ts(name: str, *, nullable: bool = True, now: bool = False) -> sa.Column[object]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if now else None,
        nullable=nullable,
    )


def upgrade() -> None:
    # The text of every page as extracted, so a draft can quote and check the order exactly.
    op.create_table(
        "document_pages",
        sa.Column(
            "document_id",
            _UUID,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("page_number", sa.Integer, primary_key=True),
        sa.Column("text", sa.Text, nullable=False),
    )

    op.create_table(
        "officer_profiles",
        sa.Column("owner_id", sa.Text, primary_key=True),
        sa.Column("data", postgresql.JSONB, nullable=False),
        _ts("updated_at", nullable=False, now=True),
    )

    op.create_table(
        "drafts",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("owner_id", sa.Text, nullable=False),
        sa.Column(
            "document_id",
            _UUID,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("template", sa.Text, nullable=False),
        sa.Column("template_version", sa.Integer, nullable=False),
        sa.Column("facts", postgresql.JSONB, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
        _ts("created_at", nullable=False, now=True),
        _ts("updated_at", nullable=False, now=True),
        _ts("exported_at"),
        sa.Column("export_count", sa.Integer, nullable=False, server_default="0"),
    )
    op.create_index("ix_drafts_owner_document", "drafts", ["owner_id", "document_id"])

    # A model call made for a draft is recorded like a chat's, against the draft.
    op.alter_column("generations", "conversation_id", nullable=True)
    op.add_column(
        "generations",
        sa.Column("draft_id", _UUID, sa.ForeignKey("drafts.id", ondelete="CASCADE")),
    )
    op.create_index("ix_generations_draft_id", "generations", ["draft_id"])
    op.create_check_constraint(
        "ck_generations_parent",
        "generations",
        "conversation_id IS NOT NULL OR draft_id IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_generations_parent", "generations", type_="check")
    op.drop_index("ix_generations_draft_id", table_name="generations")
    op.drop_column("generations", "draft_id")
    op.execute("DELETE FROM generations WHERE conversation_id IS NULL")
    op.alter_column("generations", "conversation_id", nullable=False)
    op.drop_index("ix_drafts_owner_document", table_name="drafts")
    op.drop_table("drafts")
    op.drop_table("officer_profiles")
    op.drop_table("document_pages")
