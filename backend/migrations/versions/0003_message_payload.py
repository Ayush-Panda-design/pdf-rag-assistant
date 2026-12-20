"""keep the full reply (letter parts, questions, choices) so a chat can be shown again

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("payload", postgresql.JSONB))
    op.create_index(
        "ix_conversations_owner_document",
        "conversations",
        ["owner_id", "document_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_conversations_owner_document", table_name="conversations")
    op.drop_column("messages", "payload")
