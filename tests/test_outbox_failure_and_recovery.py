from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import engine as pg_engine
from app.core.n8n_client import DispatchResult
from app.core.outbox.dispatcher import OutboxDispatcher
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.core.outbox.repository import OutboxRepository
from app.modules.ai_conversations.models import (
    AIConversation,
    AIMessage,
    MessageSenderType,
    ProcessingStatus,
)
from app.modules.ai_conversations.repository import ConversationRepository
from app.modules.ai_conversations.service import ConversationService
from app.modules.auth.models import User, UserRole
from tests.conftest import auth_header


class _FakeDispatcher:
    def __init__(self, results: list[DispatchResult]) -> None:
        self._results = list(results)
        self.calls: list[tuple[str, dict]] = []
        self._lock = threading.Lock()

    def dispatch(self, path: str, payload: dict) -> bool:
        return self.dispatch_with_result(path, payload).ok

    def dispatch_with_result(self, path: str, payload: dict) -> DispatchResult:
        with self._lock:
            self.calls.append((path, payload))
            if len(self._results) > 1:
                return self._results.pop(0)
            return self._results[0]


def _setup_student_and_message(
    client: TestClient, db_session: Session, content: str = "Help with hostel wifi"
) -> tuple[str, str, AIMessage, OutboxEvent]:
    email = f"rec_{uuid.uuid4().hex[:8]}@campus.edu"
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Recovery Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, email, "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Recovery"}, headers=hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": content},
        headers=hdr,
    ).json()["message_id"]
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    event = db_session.get(OutboxEvent, msg.current_outbox_event_id)
    assert event is not None
    return conv_id, msg_id, msg, event


def test_permanent_http_failure_fails_event_and_message_atomically(
    client: TestClient, db_session: Session
) -> None:
    _, msg_id, msg, event = _setup_student_and_message(client, db_session)
    assert msg.requires_claim_lease is True
    assert msg.current_outbox_event_id == event.id

    fake = _FakeDispatcher([DispatchResult(ok=False, status_code=401, is_permanent=True, error_message="HTTP 401")])
    OutboxDispatcher(db_session, dispatcher=fake).run_once()

    db_session.refresh(msg)
    db_session.refresh(event)
    assert event.status == OutboxStatus.FAILED
    assert msg.processing_status == ProcessingStatus.FAILED
    assert msg.error_message == "HTTP 401"


def test_exhausted_retries_fail_event_and_message_atomically(
    client: TestClient, db_session: Session
) -> None:
    _, _, msg, event = _setup_student_and_message(client, db_session)
    event.max_attempts = 2
    db_session.commit()

    fake = _FakeDispatcher([DispatchResult(ok=False, status_code=503, is_permanent=False, error_message="HTTP 503")])
    dispatcher = OutboxDispatcher(db_session, dispatcher=fake, base_backoff_seconds=0.0, max_backoff_seconds=0.0)

    # Attempt 1: transient failure -> remains PENDING / recoverable
    dispatcher.run_once()
    db_session.refresh(msg)
    db_session.refresh(event)
    assert event.status == OutboxStatus.PENDING
    assert msg.processing_status == ProcessingStatus.PENDING

    # Force available_at now and exhaust attempt 2
    event.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    dispatcher.run_once()

    db_session.refresh(msg)
    db_session.refresh(event)
    assert event.status == OutboxStatus.FAILED
    assert msg.processing_status == ProcessingStatus.FAILED
    assert msg.error_message == "HTTP 503"


def test_old_event_failure_cannot_fail_message_with_newer_event(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg_id, msg, old_event = _setup_student_and_message(client, db_session)
    new_event_id = str(uuid.uuid4())
    new_event = OutboxEvent(
        id=new_event_id,
        event_type="ai.message.queued",
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg_id,
        payload={
            "event_id": new_event_id,
            "idempotency_key": new_event_id,
            "conversation_id": conv_id,
            "message_id": msg_id,
            "user_id": "u1",
            "user_role": "STUDENT",
            "content": msg.content,
        },
        status=OutboxStatus.PENDING,
    )
    db_session.add(new_event)
    db_session.flush()
    msg.current_outbox_event_id = new_event_id
    db_session.commit()

    # Old event fails permanently -> old event is FAILED, message stays PENDING under new_event
    old_event.status = OutboxStatus.PROCESSING
    db_session.commit()
    OutboxRepository(db_session).mark_failed_with_ai_message(
        old_event.id,
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg_id,
        attempts=1,
        error_message="HTTP 400",
    )
    db_session.refresh(msg)
    db_session.refresh(old_event)
    assert old_event.status == OutboxStatus.FAILED
    assert msg.processing_status == ProcessingStatus.PENDING
    assert msg.current_outbox_event_id == new_event_id


def test_completed_message_cannot_be_overwritten_by_late_failure(
    client: TestClient, db_session: Session
) -> None:
    _, msg_id, msg, event = _setup_student_and_message(client, db_session)
    msg.processing_status = ProcessingStatus.COMPLETED
    event.status = OutboxStatus.PROCESSING
    db_session.commit()

    OutboxRepository(db_session).mark_failed_with_ai_message(
        event.id,
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg_id,
        attempts=1,
        error_message="HTTP 500",
    )
    db_session.refresh(msg)
    assert msg.processing_status == ProcessingStatus.COMPLETED


def test_stale_recovery_expired_ack_and_claimed_leases_and_active_guard(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg1_id, msg1, ev1 = _setup_student_and_message(client, db_session, "Msg 1")
    _, msg2_id, msg2, ev2 = _setup_student_and_message(client, db_session, "Msg 2")
    _, msg3_id, msg3, ev3 = _setup_student_and_message(client, db_session, "Msg 3")

    now = datetime.now(timezone.utc)
    # msg1: expired unclaimed acknowledgement lease
    msg1.processing_status = ProcessingStatus.PROCESSING
    msg1.lease_token = None
    msg1.lease_expires_at = now - timedelta(seconds=10)
    ev1.status = OutboxStatus.PROCESSED

    # msg2: expired active claimed lease
    msg2.processing_status = ProcessingStatus.PROCESSING
    msg2.lease_token = "old-token"
    msg2.lease_expires_at = now - timedelta(seconds=5)
    msg2.lease_renewed_count = 2
    ev2.status = OutboxStatus.PROCESSED

    # msg3: active non-expired lease (must NOT be recovered)
    msg3.processing_status = ProcessingStatus.PROCESSING
    msg3.lease_token = "active-token"
    msg3.lease_expires_at = now + timedelta(seconds=120)
    ev3.status = OutboxStatus.PROCESSED
    db_session.commit()

    recovered = ConversationRepository(db_session).recover_stale_processing_messages(
        max_recovery_attempts=3, batch_size=10
    )
    assert recovered == 2

    db_session.refresh(msg1)
    db_session.refresh(msg2)
    db_session.refresh(msg3)

    for m, orig_ev in [(msg1, ev1), (msg2, ev2)]:
        assert m.processing_status == ProcessingStatus.PENDING
        assert m.lease_token is None
        assert m.lease_expires_at is None
        assert m.lease_renewed_count == 0
        assert m.recovery_attempts == 1
        assert m.current_outbox_event_id != orig_ev.id
        events = OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", m.id)
        assert len(events) == 2
        rep = [e for e in events if e.id == m.current_outbox_event_id][0]
        assert rep.status == OutboxStatus.PENDING
        assert rep.payload["event_id"] == rep.id
        assert rep.payload["idempotency_key"] == rep.id
        assert rep.payload["message_id"] == m.id
        assert rep.payload["conversation_id"] == m.conversation_id
        assert rep.payload["user_id"] == orig_ev.payload["user_id"]
        assert rep.payload["user_role"] == "STUDENT"
        assert rep.payload["content"] == m.content

    assert msg3.processing_status == ProcessingStatus.PROCESSING
    assert msg3.lease_token == "active-token"
    assert msg3.recovery_attempts == 0


def test_legacy_requires_claim_lease_false_not_recovered(
    client: TestClient, db_session: Session
) -> None:
    _, _, msg, _ = _setup_student_and_message(client, db_session)
    msg.requires_claim_lease = False
    msg.processing_status = ProcessingStatus.PROCESSING
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=60)
    db_session.commit()

    assert ConversationRepository(db_session).recover_stale_processing_messages() == 0
    db_session.refresh(msg)
    assert msg.processing_status == ProcessingStatus.PROCESSING
    assert msg.recovery_attempts == 0


def test_recovery_exhaustion_marks_failed_without_replacement_event(
    client: TestClient, db_session: Session
) -> None:
    _, _, msg, ev = _setup_student_and_message(client, db_session)
    msg.processing_status = ProcessingStatus.PROCESSING
    msg.lease_token = "tok"
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    msg.recovery_attempts = 3
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    recovered = ConversationRepository(db_session).recover_stale_processing_messages(
        max_recovery_attempts=3
    )
    assert recovered == 1
    db_session.refresh(msg)
    assert msg.processing_status == ProcessingStatus.FAILED
    assert msg.lease_token is None
    assert msg.lease_expires_at is None
    assert msg.error_message == "AI processing exceeded maximum recovery attempts"
    assert len(OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg.id)) == 1


def test_recovery_rollback_leaves_message_and_event_unchanged(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, msg, ev = _setup_student_and_message(client, db_session)
    msg.processing_status = ProcessingStatus.PROCESSING
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    orig_execute = db_session.execute

    def _fail_update(stmt, *args, **kwargs):
        if "UPDATE ai_messages" in str(stmt):
            raise RuntimeError("Simulated DB failure during recovery")
        return orig_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", _fail_update)
    with pytest.raises(RuntimeError, match="Simulated DB failure during recovery"):
        ConversationRepository(db_session).recover_stale_processing_messages()

    db_session.refresh(msg)
    assert msg.processing_status == ProcessingStatus.PROCESSING
    assert msg.current_outbox_event_id == ev.id
    assert msg.recovery_attempts == 0
    assert len(OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg.id)) == 1


def test_postgres_skip_locked_concurrent_recovery_creates_single_event() -> None:
    """Multi-session PostgreSQL concurrency test verifying SKIP LOCKED stale recovery."""
    user_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())
    msg_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())

    with Session(bind=pg_engine) as setup_db:
        user = User(
            id=user_id,
            email=f"pg_rec_{uuid.uuid4().hex[:8]}@campus.edu",
            full_name="PG Recovery Tester",
            password_hash="scrypt$test",
            role=UserRole.STUDENT,
            is_active=True,
        )
        setup_db.add(user)
        setup_db.flush()

        conv = AIConversation(id=conv_id, user_id=user.id, title="PG SkipLocked")
        setup_db.add(conv)
        setup_db.flush()

        ev = OutboxEvent(
            id=ev_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id=msg_id,
            payload={
                "event_id": ev_id,
                "idempotency_key": ev_id,
                "conversation_id": conv_id,
                "message_id": msg_id,
                "user_id": user_id,
                "user_role": "STUDENT",
                "content": "Concurrent recovery test",
            },
            status=OutboxStatus.PROCESSED,
        )
        setup_db.add(ev)
        setup_db.flush()

        msg = AIMessage(
            id=msg_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="Concurrent recovery test",
            processing_status=ProcessingStatus.PROCESSING,
            current_outbox_event_id=ev_id,
            requires_claim_lease=True,
            lease_token="stale-pg-token",
            lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=30),
        )
        setup_db.add(msg)
        setup_db.commit()

    try:
        barrier = threading.Barrier(2)

        def _worker() -> int:
            with Session(bind=pg_engine) as worker_db:
                barrier.wait(timeout=5)
                return ConversationRepository(worker_db).recover_stale_processing_messages(
                    max_recovery_attempts=3, batch_size=5
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            counts = list(pool.map(lambda _: _worker(), range(2)))

        assert sum(counts) == 1
        with Session(bind=pg_engine) as verify_db:
            reloaded = verify_db.get(AIMessage, msg_id)
            assert reloaded is not None
            assert reloaded.processing_status == ProcessingStatus.PENDING
            assert reloaded.recovery_attempts == 1
            events = list(
                verify_db.scalars(
                    select(OutboxEvent).where(OutboxEvent.aggregate_id == msg_id)
                ).all()
            )
            assert len(events) == 2
    finally:
        with Session(bind=pg_engine) as cleanup_db:
            cleanup_db.query(OutboxEvent).filter(OutboxEvent.aggregate_id == msg_id).delete()
            cleanup_db.query(User).filter(User.id == user_id).delete()
            cleanup_db.commit()


def test_mark_failed_with_ai_message_rolls_back_when_event_not_processing(
    client: TestClient, db_session: Session
) -> None:
    _, msg_id, msg, event = _setup_student_and_message(client, db_session)
    assert event.status == OutboxStatus.PENDING
    assert msg.processing_status == ProcessingStatus.PENDING

    ok = OutboxRepository(db_session).mark_failed_with_ai_message(
        event.id,
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg_id,
        attempts=1,
        error_message="Should roll back",
    )
    assert ok is False
    db_session.refresh(msg)
    db_session.refresh(event)
    assert msg.processing_status == ProcessingStatus.PENDING
    assert msg.error_message is None
    assert event.status == OutboxStatus.PENDING


def test_unsupported_event_type_fails_both_event_and_message_atomically(
    client: TestClient, db_session: Session
) -> None:
    _, msg_id, msg, event = _setup_student_and_message(client, db_session)
    event.event_type = "ai.unknown.event"
    db_session.commit()

    fake = _FakeDispatcher([DispatchResult(ok=True, status_code=200, is_permanent=False)])
    OutboxDispatcher(db_session, dispatcher=fake).run_once()

    db_session.refresh(msg)
    db_session.refresh(event)
    assert event.status == OutboxStatus.FAILED
    assert msg.processing_status == ProcessingStatus.FAILED
    assert "Unsupported outbox event_type" in (msg.error_message or "")
    assert fake.calls == []


def test_mark_processed_with_ai_message_atomicity_and_legacy_guard(
    client: TestClient, db_session: Session
) -> None:
    _, msg1_id, msg1, ev1 = _setup_student_and_message(client, db_session, "New proto")
    _, msg2_id, msg2, ev2 = _setup_student_and_message(client, db_session, "Legacy proto")
    msg2.requires_claim_lease = False
    ev2.status = OutboxStatus.PROCESSING
    db_session.commit()

    # ev1 is PENDING (not PROCESSING) -> must roll back msg1
    ok1 = OutboxRepository(db_session).mark_processed_with_ai_message(
        ev1.id,
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg1_id,
        attempts=1,
        ack_lease_seconds=30,
    )
    assert ok1 is False
    db_session.refresh(msg1)
    assert msg1.processing_status == ProcessingStatus.PENDING
    assert msg1.lease_expires_at is None

    # ev1 is PROCESSING -> commits both ev1 PROCESSED and msg1 PROCESSING with ack lease
    ev1.status = OutboxStatus.PROCESSING
    db_session.commit()
    ok1_b = OutboxRepository(db_session).mark_processed_with_ai_message(
        ev1.id,
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg1_id,
        attempts=1,
        ack_lease_seconds=30,
    )
    assert ok1_b is True
    db_session.refresh(msg1)
    db_session.refresh(ev1)
    assert ev1.status == OutboxStatus.PROCESSED
    assert msg1.processing_status == ProcessingStatus.PROCESSING
    assert msg1.lease_expires_at is not None

    # Legacy requires_claim_lease=False keeps lease_expires_at=None
    ok2 = OutboxRepository(db_session).mark_processed_with_ai_message(
        ev2.id,
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg2_id,
        attempts=1,
        ack_lease_seconds=30,
    )
    assert ok2 is True
    db_session.refresh(msg2)
    assert msg2.processing_status == ProcessingStatus.PROCESSING
    assert msg2.lease_expires_at is None


def test_run_outbox_tick_continues_dispatch_when_recovery_raises(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.main as main_mod

    dispatched = {"called": False}

    class _CtxSession:
        def __init__(self, session: Session) -> None:
            self._session = session

        def __enter__(self) -> Session:
            return self._session

        def __exit__(self, *_args: object) -> None:
            return None

    def _boom(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("Simulated recovery DB error")

    def _fake_run_once(self) -> int:
        dispatched["called"] = True
        return 0

    monkeypatch.setattr(main_mod, "SessionLocal", lambda: _CtxSession(db_session))
    monkeypatch.setattr(ConversationRepository, "recover_stale_processing_messages", _boom)
    monkeypatch.setattr(OutboxDispatcher, "run_once", _fake_run_once)

    main_mod._run_outbox_tick()
    assert dispatched["called"] is True
