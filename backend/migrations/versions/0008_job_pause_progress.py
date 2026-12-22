"""let a job pause (for example until a daily AI quota resets) and record its progress

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A queued job is not claimed before this time. NULL: at once.
    op.add_column("jobs", sa.Column("available_at", sa.DateTime(timezone=True)))
    # The attempt that last saved some work, and when. Failed tries are counted from it, so a
    # long document that keeps moving is never given up on.
    op.add_column(
        "jobs", sa.Column("progress_attempt", sa.Integer, nullable=False, server_default="0")
    )
    op.add_column("jobs", sa.Column("progress_at", sa.DateTime(timezone=True)))
    op.add_column("jobs", sa.Column("progress_done", sa.Integer))
    op.add_column("jobs", sa.Column("progress_total", sa.Integer))


def downgrade() -> None:
    for column in (
        "progress_total",
        "progress_done",
        "progress_at",
        "progress_attempt",
        "available_at",
    ):
        op.drop_column("jobs", column)
