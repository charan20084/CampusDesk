from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import threading
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import engine as pg_engine
from app.core.exceptions import AppException
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.core.security import sign_n8n_payload
from app.modules.ai_conversations.models import (
    AIConversation,
    AIMessage,
    MessageSenderType,
    ProcessingStatus,
)
from app.modules.ai_conversations.repository import ConversationRepository
from app.modules.auth.models import User, UserRole
from tests.conftest import auth_header


def _n8n_headers(payload: dict) -> dict[str, str]:
    settings = get_settings()
    raw = json.dumps(payload).encode("utf-8")
    ts = str(int(time.time()))
    return {
        "X-Service-Token": settings.n8n_service_token,
        "X-CampusDesk-Timestamp": ts,
        "X-CampusDesk-Signature": sign_n8n_payload(raw, settings.n8n_webhook_secret, timestamp=ts),
        "Content-Type": "application/json",
    }


def _setup_claimed_message(
    client: TestClient, db_session: Session, exec_id: str = "exec-renew-1"
) -> tuple[str, str, AIMessage, OutboxEvent, str]:
    email = f"renew_{uuid.uuid4().hex[:8]}@campus.edu"
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Renew Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, email, "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Renew Test"}, headers=hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Need help with long RAG query"},
        headers=hdr,
    ).json()["message_id"]
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    ev = db_session.get(OutboxEvent, msg.current_outbox_event_id)
    assert ev is not None
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    claim_payload = {"event_id": ev.id, "workflow_execution_id": exec_id}
    claim_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(claim_payload),
        headers=_n8n_headers(claim_payload),
    )
    assert claim_res.status_code == 200
    lease_token = claim_res.json()["lease_token"]
    db_session.refresh(msg)
    return conv_id, msg_id, msg, ev, lease_token


def test_renew_success_and_max_renewals_limit(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg_id, msg, ev, token = _setup_claimed_message(client, db_session)
    orig_expiry = msg.lease_expires_at
    assert orig_expiry is not None

    # Push expiry closer so renewal visibly extends it
    msg.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=10)
    db_session.commit()

    payload = {
        "event_id": ev.id,
        "workflow_execution_id": "exec-renew-1",
        "lease_token": token,
    }
    for expected_count in (1, 2, 3):
        res = client.post(
            f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
            content=json.dumps(payload),
            headers=_n8n_headers(payload),
        )
        assert res.status_code == 200
        body = res.json()
        assert body["message_id"] == msg_id
        assert body["conversation_id"] == conv_id
        assert body["workflow_execution_id"] == "exec-renew-1"
        assert body["lease_renewed_count"] == expected_count
        assert body["processing_status"] == "PROCESSING"
        db_session.refresh(msg)
        assert msg.lease_token == token
        assert msg.lease_renewed_count == expected_count

    # 4th renewal exceeds ai_message_max_lease_renewals (3)
    res_max = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res_max.status_code == 409
    assert res_max.json()["error"]["code"] == "MAX_LEASE_RENEWALS_REACHED"
    db_session.refresh(msg)
    assert msg.lease_renewed_count == 3


def test_renew_validation_and_error_cases(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg_id, msg, ev, token = _setup_claimed_message(client, db_session)
    valid = {"event_id": ev.id, "workflow_execution_id": "exec-renew-1", "lease_token": token}

    # Invalid auth
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
            json=valid,
            headers={"X-Service-Token": "bad-token"},
        ).status_code
        == 401
    )

    # Wrong conversation/message
    assert (
        client.post(
            f"/api/v1/internal/conversations/{uuid.uuid4()}/messages/{msg_id}/renew",
            content=json.dumps(valid),
            headers=_n8n_headers(valid),
        ).status_code
        == 404
    )

    # Wrong event association
    other_ev = OutboxEvent(
        id=str(uuid.uuid4()),
        event_type="ai.message.queued",
        aggregate_type="AI_MESSAGE",
        aggregate_id=msg_id,
        payload={},
        status=OutboxStatus.PROCESSED,
    )
    db_session.add(other_ev)
    db_session.commit()
    p_stale = {**valid, "event_id": other_ev.id}
    r_stale = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(p_stale),
        headers=_n8n_headers(p_stale),
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"]["code"] == "STALE_OUTBOX_EVENT"

    # Wrong execution ID
    p_exec = {**valid, "workflow_execution_id": "other-exec"}
    r_exec = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(p_exec),
        headers=_n8n_headers(p_exec),
    )
    assert r_exec.status_code == 409
    assert r_exec.json()["error"]["code"] == "EXECUTION_MISMATCH"

    # Wrong lease token
    p_tok = {**valid, "lease_token": "wrong-token"}
    r_tok = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(p_tok),
        headers=_n8n_headers(p_tok),
    )
    assert r_tok.status_code == 409
    assert r_tok.json()["error"]["code"] == "INVALID_LEASE_TOKEN"

    # Expired lease
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()
    r_exp = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(valid),
        headers=_n8n_headers(valid),
    )
    assert r_exp.status_code == 409
    assert r_exp.json()["error"]["code"] == "LEASE_EXPIRED"

    # Completed and failed messages rejected
    msg.processing_status = ProcessingStatus.COMPLETED
    db_session.commit()
    r_comp = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(valid),
        headers=_n8n_headers(valid),
    )
    assert r_comp.status_code == 409
    assert r_comp.json()["error"]["code"] == "ALREADY_COMPLETED"

    msg.processing_status = ProcessingStatus.FAILED
    db_session.commit()
    r_fail = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(valid),
        headers=_n8n_headers(valid),
    )
    assert r_fail.status_code == 409
    assert r_fail.json()["error"]["code"] == "ALREADY_FAILED"

    # Legacy message rejected
    msg.requires_claim_lease = False
    msg.processing_status = ProcessingStatus.PROCESSING
    db_session.commit()
    r_leg = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(valid),
        headers=_n8n_headers(valid),
    )
    assert r_leg.status_code == 422
    assert r_leg.json()["error"]["code"] == "LEGACY_MESSAGE_NO_LEASE"


def test_postgres_concurrent_renew_and_recovery_isolation() -> None:
    """PostgreSQL multi-session test: concurrent renew allows one winner & protects from recovery."""
    user_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())
    msg_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    token = "pg-renew-token-123"

    with Session(bind=pg_engine) as setup_db:
        user = User(
            id=user_id,
            email=f"pg_renew_{uuid.uuid4().hex[:8]}@campus.edu",
            full_name="PG Renew Tester",
            password_hash="scrypt$test",
            role=UserRole.STUDENT,
            is_active=True,
        )
        setup_db.add(user)
        setup_db.flush()

        conv = AIConversation(id=conv_id, user_id=user.id, title="PG Renew")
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
                "content": "PG renew test",
            },
            status=OutboxStatus.PROCESSED,
        )
        setup_db.add(ev)
        setup_db.flush()

        msg = AIMessage(
            id=msg_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="PG renew test",
            processing_status=ProcessingStatus.PROCESSING,
            workflow_execution_id="exec-pg-renew",
            current_outbox_event_id=ev_id,
            requires_claim_lease=True,
            lease_token=token,
            lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=30),
            lease_renewed_count=0,
        )
        setup_db.add(msg)
        setup_db.commit()

    try:
        barrier = threading.Barrier(2)
        orig_get_message = ConversationRepository.get_message

        def _sync_get_message(self: ConversationRepository, mid: str) -> AIMessage | None:
            res = orig_get_message(self, mid)
            # Synchronize both workers on their initial read before executing UPDATE
            if res is not None and res.lease_renewed_count == 0 and mid == msg_id:
                try:
                    barrier.wait(timeout=5)
                except threading.BrokenBarrierError:
                    pass
            return res

        def _renew(_: int) -> str:
            with Session(bind=pg_engine) as worker_db:
                repo = ConversationRepository(worker_db)
                repo.get_message = lambda mid: _sync_get_message(repo, mid)  # type: ignore[method-assign]
                try:
                    renewed = repo.renew_message_lease(
                        conversation_id=conv_id,
                        message_id=msg_id,
                        event_id=ev_id,
                        workflow_execution_id="exec-pg-renew",
                        lease_token=token,
                        lease_seconds=180,
                        max_lease_renewals=3,
                    )
                    return f"OK:{renewed.lease_renewed_count}"
                except AppException as exc:
                    return f"ERR:{exc.code}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_renew, range(2)))

        assert sorted(results) == ["ERR:LEASE_RENEWAL_CONFLICT", "OK:1"]

        # Actively renewed lease must not be recovered
        with Session(bind=pg_engine) as rec_db:
            assert rec_db.get(AIMessage, msg_id).lease_renewed_count == 1
            assert ConversationRepository(rec_db).recover_stale_processing_messages() == 0
    finally:
        with Session(bind=pg_engine) as cleanup_db:
            cleanup_db.query(OutboxEvent).filter(OutboxEvent.aggregate_id == msg_id).delete()
            cleanup_db.query(User).filter(User.id == user_id).delete()
            cleanup_db.commit()
