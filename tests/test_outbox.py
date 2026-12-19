from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.database import Base
from app.core.n8n_client import DispatchResult
from app.core.outbox.dispatcher import OutboxDispatcher, compute_backoff_seconds
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.core.outbox.repository import OutboxRepository
from app.modules.ai_conversations.models import AIConversation, AIMessage, ProcessingStatus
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


def _setup_student_and_conversation(client: TestClient) -> tuple[dict[str, str], str]:
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "outbox_stu@campus.edu",
            "full_name": "Outbox Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, "outbox_stu@campus.edu", "Password123!")
    conv = client.post("/api/v1/conversations", json={"title": "Exam Help"}, headers=hdr).json()
    return hdr, conv["id"]


def test_ai_message_and_outbox_committed_together(client: TestClient, db_session: Session) -> None:
    hdr, conv_id = _setup_student_and_conversation(client)

    resp = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "When do exams start?"},
        headers=hdr,
    )
    assert resp.status_code == 202
    msg_id = resp.json()["message_id"]
    assert resp.json()["processing_status"] == "PENDING"

    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    events = OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg_id)
    assert len(events) == 1
    assert events[0].status == OutboxStatus.PENDING
    assert events[0].event_type == "ai.message.queued"
    assert events[0].payload["message_id"] == msg_id
    assert events[0].payload["event_id"] == events[0].id


def test_outbox_failure_rolls_back_ai_message(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = User(
        email="rollback@campus.edu",
        full_name="Rollback User",
        password_hash="scrypt$test",
        role=UserRole.STUDENT,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    svc = ConversationService(db_session)
    conv = svc.create_conversation(user.id, title="Rollback Test")

    orig_add = db_session.add

    def _fail_on_outbox(obj: object) -> None:
        if isinstance(obj, OutboxEvent):
            raise RuntimeError("Simulated outbox insert failure")
        orig_add(obj)

    monkeypatch.setattr(db_session, "add", _fail_on_outbox)
    with pytest.raises(RuntimeError, match="Simulated outbox insert failure"):
        svc.queue_user_message(conv.id, user, "This should roll back")

    assert list(db_session.scalars(select(AIMessage)).all()) == []
    assert list(db_session.scalars(select(OutboxEvent)).all()) == []


def test_dispatcher_processes_pending_and_marks_processed(
    client: TestClient, db_session: Session
) -> None:
    hdr, conv_id = _setup_student_and_conversation(client)
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Hostel rules?"},
        headers=hdr,
    ).json()["message_id"]

    fake = _FakeDispatcher([DispatchResult(ok=True, status_code=200, is_permanent=False)])
    processed_count = OutboxDispatcher(db_session, dispatcher=fake).run_once()
    assert processed_count == 1
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == "ai-message"

    event = OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg_id)[0]
    assert event.status == OutboxStatus.PROCESSED
    assert event.attempts == 1
    assert event.processed_at is not None

    db_session.expire_all()
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    assert msg.processing_status == ProcessingStatus.PROCESSING


def test_exponential_backoff_and_max_attempts_failure(
    client: TestClient, db_session: Session
) -> None:
    assert compute_backoff_seconds(1, base_seconds=5.0, max_seconds=300.0) == 5.0
    assert compute_backoff_seconds(2, base_seconds=5.0, max_seconds=300.0) == 10.0
    assert compute_backoff_seconds(3, base_seconds=5.0, max_seconds=300.0) == 20.0
    assert compute_backoff_seconds(10, base_seconds=5.0, max_seconds=300.0) == 300.0

    hdr, conv_id = _setup_student_and_conversation(client)
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Retry test"},
        headers=hdr,
    ).json()["message_id"]

    event = OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg_id)[0]
    event.max_attempts = 2
    db_session.add(event)
    db_session.commit()

    # Attempt 1: transient 503 -> schedules retry (PENDING with future available_at)
    fake = _FakeDispatcher(
        [
            DispatchResult(ok=False, status_code=503, is_permanent=False, error_message="HTTP 503 from n8n"),
            DispatchResult(ok=False, status_code=503, is_permanent=False, error_message="HTTP 503 from n8n"),
        ]
    )
    disp = OutboxDispatcher(db_session, dispatcher=fake, base_backoff_seconds=5.0)
    assert disp.run_once() == 1

    db_session.expire_all()
    ev_after_1 = OutboxRepository(db_session).get_by_id(event.id)
    assert ev_after_1 is not None
    assert ev_after_1.status == OutboxStatus.PENDING
    assert ev_after_1.attempts == 1
    assert ev_after_1.last_error == "HTTP 503 from n8n"

    # Not eligible yet before available_at
    assert disp.run_once() == 0

    # Make eligible for attempt 2 -> hits max_attempts=2 -> FAILED
    ev_after_1.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.add(ev_after_1)
    db_session.commit()

    assert disp.run_once() == 1
    db_session.expire_all()
    ev_after_2 = OutboxRepository(db_session).get_by_id(event.id)
    assert ev_after_2 is not None
    assert ev_after_2.status == OutboxStatus.FAILED
    assert ev_after_2.attempts == 2


def test_permanent_auth_failure_does_not_retry(client: TestClient, db_session: Session) -> None:
    hdr, conv_id = _setup_student_and_conversation(client)
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Auth fail test"},
        headers=hdr,
    ).json()["message_id"]

    fake = _FakeDispatcher([DispatchResult(ok=False, status_code=401, is_permanent=True, error_message="HTTP 401")])
    disp = OutboxDispatcher(db_session, dispatcher=fake)
    assert disp.run_once() == 1

    ev = OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg_id)[0]
    assert ev.status == OutboxStatus.FAILED
    assert ev.attempts == 1


def test_concurrent_dispatchers_cannot_claim_same_event(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent_outbox.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)

    with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as db:
        user = User(
            email="conc_outbox@campus.edu",
            full_name="Conc User",
            password_hash="scrypt$test",
            role=UserRole.STUDENT,
            is_active=True,
        )
        db.add(user)
        db.flush()
        conv = AIConversation(user_id=user.id, title="Conc")
        db.add(conv)
        db.commit()
        ConversationService(db).queue_user_message(conv.id, user, "Concurrent outbox message")

    shared_fake = _FakeDispatcher([DispatchResult(ok=True, status_code=200, is_permanent=False)])
    barrier = threading.Barrier(2)

    def _run_worker(worker_name: str) -> int:
        with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as worker_db:
            disp = OutboxDispatcher(worker_db, dispatcher=shared_fake, lock_owner=worker_name)
            barrier.wait(timeout=5)
            return disp.run_once()

    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(_run_worker, ["worker-1", "worker-2"]))

    assert sorted(counts) == [0, 1]
    assert len(shared_fake.calls) == 1
    eng.dispose()


def test_restart_recovery_reclaims_stale_locks(client: TestClient, db_session: Session) -> None:
    hdr, conv_id = _setup_student_and_conversation(client)
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Crash recovery test"},
        headers=hdr,
    ).json()["message_id"]

    repo = OutboxRepository(db_session)
    event = repo.list_by_aggregate("AI_MESSAGE", msg_id)[0]
    event.status = OutboxStatus.PROCESSING
    event.locked_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    event.lock_owner = "crashed-worker"
    db_session.add(event)
    db_session.commit()

    reclaimed = repo.reclaim_stale_locks(stale_after_seconds=60)
    assert reclaimed == 1

    fake = _FakeDispatcher([DispatchResult(ok=True, status_code=200, is_permanent=False)])
    assert OutboxDispatcher(db_session, dispatcher=fake).run_once() == 1
    db_session.expire_all()
    assert repo.get_by_id(event.id).status == OutboxStatus.PROCESSED  # type: ignore[union-attr]
