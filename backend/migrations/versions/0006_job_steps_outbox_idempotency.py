"""checkpointed job steps, a transactional outbox, and idempotency keys for repeated POSTs

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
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
    op.create_table(
        "job_steps",
        sa.Column(
            "job_id",
            _UUID,
            sa.ForeignKey("jobs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("step", sa.Text, primary_key=True),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_key", sa.Text),
        sa.Column("error", sa.Text),
        _ts("started_at"),
        _ts("finished_at"),
        sa.CheckConstraint("status IN ('running', 'done', 'failed')", name="ck_job_steps_status"),
    )

    op.create_table(
        "outbox",
        sa.Column("event_id", _UUID, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("aggregate_type", sa.Text, nullable=False),
        sa.Column("aggregate_id", sa.Text, nullable=False),
        sa.Column("aggregate_seq", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        _ts("created_at", nullable=False, now=True),
        _ts("available_at", nullable=False, now=True),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text),
        _ts("delivered_at"),
        _ts("dead_at"),
    )
    # The relay only ever looks for rows still to deliver, oldest due first.
    op.create_index(
        "ix_outbox_due",
        "outbox",
        ["available_at"],
        postgresql_where=sa.text("delivered_at IS NULL AND dead_at IS NULL"),
    )
    op.create_index(
        "ix_outbox_aggregate", "outbox", ["aggregate_type", "aggregate_id", "aggregate_seq"]
    )

    # No foreign key to outbox: delivered events are purged, the dedup record must outlive them.
    op.create_table(
        "outbox_consumed",
        sa.Column("consumer", sa.Text, primary_key=True),
        sa.Column("event_id", _UUID, primary_key=True),
        _ts("consumed_at", nullable=False, now=True),
    )

    op.create_table(
        "idempotency_keys",
        sa.Column("user_id", sa.Text, primary_key=True),
        sa.Column("route", sa.Text, primary_key=True),
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("request_hash", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("status_code", sa.Integer),
        sa.Column("response", postgresql.JSONB),
        _ts("locked_until", nullable=False),
        _ts("created_at", nullable=False, now=True),
        _ts("expires_at", nullable=False),
        sa.CheckConstraint("state IN ('in_progress', 'done')", name="ck_idempotency_state"),
        sa.CheckConstraint(
            "state <> 'done' OR (status_code IS NOT NULL AND response IS NOT NULL)",
            name="ck_idempotency_done_has_response",
        ),
    )
    op.create_index("ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_idempotency_keys_expires_at", table_name="idempotency_keys")
    op.drop_table("idempotency_keys")
    op.drop_table("outbox_consumed")
    op.drop_index("ix_outbox_aggregate", table_name="outbox")
    op.drop_index("ix_outbox_due", table_name="outbox")
    op.drop_table("outbox")
    op.drop_table("job_steps")
