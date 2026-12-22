"""record every model call (model, prompt hash, schema hash, chunks, output) and every prompt

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)


def upgrade() -> None:
    op.create_table(
        "generations",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("owner_id", sa.Text, nullable=False),
        sa.Column(
            "conversation_id",
            _UUID,
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("message_id", _UUID, sa.ForeignKey("messages.id", ondelete="CASCADE")),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("prompt_version", sa.Text, nullable=False),
        sa.Column("prompt_hash", sa.Text, nullable=False),
        sa.Column("schema_hash", sa.Text, nullable=False),
        sa.Column("temperature", sa.Float, nullable=False),
        sa.Column("retrieved_chunk_ids", postgresql.JSONB, nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("output", postgresql.JSONB, nullable=False),
        sa.Column("tokens_in", sa.Integer),
        sa.Column("tokens_out", sa.Integer),
        sa.Column("latency_ms", sa.BigInteger),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_generations_owner_id", "generations", ["owner_id"])
    op.create_index("ix_generations_message_id", "generations", ["message_id"])
    op.create_index("ix_generations_conversation_id", "generations", ["conversation_id"])
    op.create_table(
        "prompt_registry",
        sa.Column("prompt_version", sa.Text, primary_key=True),
        sa.Column("prompt_hash", sa.Text, primary_key=True),
        sa.Column("schema_hash", sa.Text, primary_key=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("prompt_registry")
    op.drop_index("ix_generations_conversation_id", table_name="generations")
    op.drop_index("ix_generations_message_id", table_name="generations")
    op.drop_index("ix_generations_owner_id", table_name="generations")
    op.drop_table("generations")
