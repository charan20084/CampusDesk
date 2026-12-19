"""Add AIMessage claim/lease/recovery columns and backfill current_outbox_event_id.

Revision ID: 20261220_0005
Revises: 20261219_0004
Create Date: 2026-12-20
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261220_0005"
down_revision = "20261219_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ai_messages") as batch_op:
        batch_op.add_column(sa.Column("current_outbox_event_id", sa.String(length=36), nullable=True))
        batch_op.add_column(
            sa.Column(
                "requires_claim_lease",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(sa.Column("lease_token", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column(
                "lease_renewed_count",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "recovery_attempts",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )
        batch_op.create_foreign_key(
            "fk_ai_messages_current_outbox_event_id",
            "outbox_events",
            ["current_outbox_event_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index(
            "ix_ai_messages_current_outbox_event_id",
            ["current_outbox_event_id"],
        )
        batch_op.create_index(
            "ix_ai_messages_lease_expires_at",
            ["lease_expires_at"],
        )
        batch_op.create_index(
            "ix_ai_messages_status_lease_expires",
            ["processing_status", "lease_expires_at"],
        )

    # Backfill current_outbox_event_id for historical active USER messages by
    # selecting the single latest outbox_events row per aggregate_id first, and
    # associating it only if its status is non-FAILED (never falling back to older events).
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            """
            UPDATE ai_messages AS m
            SET current_outbox_event_id = CASE
                WHEN latest.status IN ('PENDING', 'PROCESSING', 'PROCESSED') THEN latest.id
                ELSE NULL
            END
            FROM (
                SELECT DISTINCT ON (aggregate_id) id, aggregate_id, status
                FROM outbox_events
                WHERE aggregate_type = 'AI_MESSAGE'
                ORDER BY aggregate_id, created_at DESC, id DESC
            ) AS latest
            WHERE m.id = latest.aggregate_id
              AND m.sender_type = 'USER'
              AND m.processing_status IN ('PENDING', 'PROCESSING')
              AND m.current_outbox_event_id IS NULL
            """
        )
    else:
        op.execute(
            """
            UPDATE ai_messages
            SET current_outbox_event_id = (
                SELECT CASE
                    WHEN oe.status IN ('PENDING', 'PROCESSING', 'PROCESSED') THEN oe.id
                    ELSE NULL
                END
                FROM outbox_events AS oe
                WHERE oe.aggregate_type = 'AI_MESSAGE'
                  AND oe.aggregate_id = ai_messages.id
                ORDER BY oe.created_at DESC, oe.id DESC
                LIMIT 1
            )
            WHERE sender_type = 'USER'
              AND processing_status IN ('PENDING', 'PROCESSING')
              AND current_outbox_event_id IS NULL
            """
        )


def downgrade() -> None:
    with op.batch_alter_table("ai_messages") as batch_op:
        batch_op.drop_index("ix_ai_messages_status_lease_expires")
        batch_op.drop_index("ix_ai_messages_lease_expires_at")
        batch_op.drop_index("ix_ai_messages_current_outbox_event_id")
        batch_op.drop_constraint("fk_ai_messages_current_outbox_event_id", type_="foreignkey")
        batch_op.drop_column("recovery_attempts")
        batch_op.drop_column("lease_renewed_count")
        batch_op.drop_column("lease_expires_at")
        batch_op.drop_column("lease_token")
        batch_op.drop_column("requires_claim_lease")
        batch_op.drop_column("current_outbox_event_id")
