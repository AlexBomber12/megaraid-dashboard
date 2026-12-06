"""Record explicit event outcomes without rewriting historical events."""

import sqlalchemy as sa
from alembic import op

revision = "0010_event_outcome"
down_revision = "0009_event_deliveries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column(
            "outcome",
            sa.String(),
            sa.CheckConstraint(
                "outcome IN ('problem', 'resolved', 'change')", name="event_outcome"
            ),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("events", "outcome")
