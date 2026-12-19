from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine, inspect, text

from app.core.config import Settings
from app.modules.ai_conversations.models import (
    AIConversation,
    AIMessage,
    MessageSenderType,
    ProcessingStatus,
)
from app.modules.auth.models import User


def _load_migration_0005():
    path = Path("alembic/versions/20261220_0005_ai_message_claim_lease.py")
    spec = importlib.util.spec_from_file_location("mig_0005", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ai_message_lease_columns_defaults_and_indexes(db_session, admin_user: User) -> None:
    conv = AIConversation(user_id=admin_user.id, title="Lease schema test")
    db_session.add(conv)
    db_session.flush()

    msg = AIMessage(
        conversation_id=conv.id,
        sender_type=MessageSenderType.USER,
        content="Need help",
        processing_status=ProcessingStatus.PENDING,
    )
    db_session.add(msg)
    db_session.commit()
    db_session.refresh(msg)

    assert msg.current_outbox_event_id is None
    assert msg.requires_claim_lease is False
    assert msg.lease_token is None
    assert msg.lease_expires_at is None
    assert msg.lease_renewed_count == 0
    assert msg.recovery_attempts == 0

    index_names = {idx.name for idx in AIMessage.__table__.indexes}
    assert "ix_ai_messages_current_outbox_event_id" in index_names
    assert "ix_ai_messages_lease_expires_at" in index_names
    assert "ix_ai_messages_status_lease_expires" in index_names


def test_settings_ai_message_lease_defaults_and_bounds() -> None:
    defaults = Settings()
    assert defaults.ai_message_ack_lease_seconds == 30
    assert defaults.ai_message_lease_seconds == 180
    assert defaults.ai_message_max_lease_renewals == 3
    assert defaults.ai_message_max_recovery_attempts == 3

    for bad_kwargs in [
        {"ai_message_ack_lease_seconds": 4},
        {"ai_message_ack_lease_seconds": 301},
        {"ai_message_lease_seconds": 14},
        {"ai_message_lease_seconds": 601},
        {"ai_message_max_lease_renewals": -1},
        {"ai_message_max_recovery_attempts": -1},
    ]:
        with pytest.raises(ValidationError):
            Settings(**bad_kwargs)


def test_migration_0005_backfill_upgrade_and_downgrade(tmp_path: Path) -> None:
    db_file = tmp_path / "mig0005.db"
    engine = create_engine(f"sqlite:///{db_file}")

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE outbox_events (
                    id VARCHAR(36) PRIMARY KEY,
                    aggregate_type VARCHAR(64) NOT NULL,
                    aggregate_id VARCHAR(36) NOT NULL,
                    status VARCHAR(20) NOT NULL,
                    created_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE ai_messages (
                    id VARCHAR(36) PRIMARY KEY,
                    conversation_id VARCHAR(36) NOT NULL,
                    sender_type VARCHAR(20) NOT NULL,
                    content TEXT NOT NULL,
                    processing_status VARCHAR(20) NOT NULL,
                    workflow_execution_id VARCHAR(128)
                )
                """
            )
        )
        now = datetime.now(timezone.utc)
        conn.execute(
            text(
                "INSERT INTO ai_messages VALUES "
                "('msg-proc-then-fail', 'conv-1', 'USER', 'pf1', 'PROCESSING', 'exec-1'), "
                "('msg-pend-then-fail', 'conv-1', 'USER', 'pf2', 'PENDING', NULL), "
                "('msg-fail-then-proc', 'conv-1', 'USER', 'fp', 'PROCESSING', 'exec-2'), "
                "('msg-multi-nonfail', 'conv-1', 'USER', 'mnf', 'PENDING', NULL), "
                "('msg-only-fail', 'conv-1', 'USER', 'of', 'PENDING', NULL), "
                "('msg-no-event', 'conv-1', 'USER', 'ne', 'PENDING', NULL), "
                "('msg-comp', 'conv-1', 'USER', 'c', 'COMPLETED', 'exec-3')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO outbox_events (id, aggregate_type, aggregate_id, status, created_at) VALUES "
                "('ev-pf-old', 'AI_MESSAGE', 'msg-proc-then-fail', 'PROCESSED', :t1), "
                "('ev-pf-new', 'AI_MESSAGE', 'msg-proc-then-fail', 'FAILED', :t2), "
                "('ev-pnf-old', 'AI_MESSAGE', 'msg-pend-then-fail', 'PENDING', :t1), "
                "('ev-pnf-new', 'AI_MESSAGE', 'msg-pend-then-fail', 'FAILED', :t2), "
                "('ev-fp-old', 'AI_MESSAGE', 'msg-fail-then-proc', 'FAILED', :t1), "
                "('ev-fp-new', 'AI_MESSAGE', 'msg-fail-then-proc', 'PROCESSED', :t2), "
                "('ev-mnf-old', 'AI_MESSAGE', 'msg-multi-nonfail', 'PENDING', :t1), "
                "('ev-mnf-new', 'AI_MESSAGE', 'msg-multi-nonfail', 'PROCESSING', :t2), "
                "('ev-only-fail', 'AI_MESSAGE', 'msg-only-fail', 'FAILED', :t2), "
                "('ev-comp', 'AI_MESSAGE', 'msg-comp', 'PROCESSED', :t1)"
            ),
            {
                "t1": (now - timedelta(minutes=5)).isoformat(),
                "t2": now.isoformat(),
            },
        )

    mig = _load_migration_0005()

    # Run upgrade in isolated SQLite DB
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("ai_messages")}
    assert {
        "current_outbox_event_id",
        "requires_claim_lease",
        "lease_token",
        "lease_expires_at",
        "lease_renewed_count",
        "recovery_attempts",
    }.issubset(cols)
    idx_names = {i["name"] for i in insp.get_indexes("ai_messages")}
    assert "ix_ai_messages_status_lease_expires" in idx_names

    with engine.connect() as conn:
        rows = {
            r[0]: r[1:]
            for r in conn.execute(
                text(
                    "SELECT id, current_outbox_event_id, requires_claim_lease, "
                    "lease_token, lease_expires_at, lease_renewed_count, recovery_attempts, "
                    "processing_status "
                    "FROM ai_messages"
                )
            ).all()
        }
        assert rows["msg-proc-then-fail"] == (None, 0, None, None, 0, 0, "PROCESSING")
        assert rows["msg-pend-then-fail"] == (None, 0, None, None, 0, 0, "PENDING")
        assert rows["msg-fail-then-proc"] == ("ev-fp-new", 0, None, None, 0, 0, "PROCESSING")
        assert rows["msg-multi-nonfail"] == ("ev-mnf-new", 0, None, None, 0, 0, "PENDING")
        assert rows["msg-only-fail"] == (None, 0, None, None, 0, 0, "PENDING")
        assert rows["msg-no-event"] == (None, 0, None, None, 0, 0, "PENDING")
        assert rows["msg-comp"] == (None, 0, None, None, 0, 0, "COMPLETED")

    # Run downgrade and verify rows are preserved and new columns removed
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.downgrade()

    insp_after = inspect(engine)
    cols_after = {c["name"] for c in insp_after.get_columns("ai_messages")}
    assert "current_outbox_event_id" not in cols_after
    assert "requires_claim_lease" not in cols_after
    with engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM ai_messages")).scalar()
        assert count == 7
    engine.dispose()
