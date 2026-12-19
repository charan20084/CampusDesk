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
from app.core.outbox.repository import OutboxRepository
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


def _setup_message(client: TestClient, db_session: Session) -> tuple[str, str, AIMessage, OutboxEvent]:
    email = f"claim_{uuid.uuid4().hex[:8]}@campus.edu"
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Claim Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, email, "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Claim Test"}, headers=hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Need help with portal login"},
        headers=hdr,
    ).json()["message_id"]
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    ev = db_session.get(OutboxEvent, msg.current_outbox_event_id)
    assert ev is not None
    return conv_id, msg_id, msg, ev


def test_claim_success_and_dispatcher_does_not_overwrite(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg_id, msg, ev = _setup_message(client, db_session)
    ev.status = OutboxStatus.PROCESSING
    db_session.commit()

    payload = {"event_id": ev.id, "workflow_execution_id": "exec-claim-1"}
    res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["message_id"] == msg_id
    assert body["conversation_id"] == conv_id
    assert body["workflow_execution_id"] == "exec-claim-1"
    assert body["processing_status"] == "PROCESSING"
    assert len(body["lease_token"]) >= 32
    assert body["lease_expires_at"] is not None

    db_session.refresh(msg)
    db_session.refresh(ev)
    assert ev.status == OutboxStatus.PROCESSED
    assert msg.lease_token == body["lease_token"]
    assert msg.lease_renewed_count == 0

    # Late dispatcher acknowledgement must not overwrite the active claim
    assert ConversationRepository(db_session).mark_message_processing_if_pending(
        msg_id, ack_lease_seconds=30, expected_outbox_event_id=ev.id
    ) is False
    db_session.refresh(msg)
    assert msg.lease_token == body["lease_token"]


def test_claim_auth_and_association_validation(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg_id, msg, ev = _setup_message(client, db_session)
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    payload = {"event_id": ev.id, "workflow_execution_id": "exec-1"}
    # Invalid service token / missing HMAC
    r_unauth = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        json=payload,
        headers={"X-Service-Token": "wrong-token"},
    )
    assert r_unauth.status_code == 401

    # Wrong conversation/message association
    r_wrong_conv = client.post(
        f"/api/v1/internal/conversations/{uuid.uuid4()}/messages/{msg_id}/claim",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert r_wrong_conv.status_code == 404

    # Wrong event aggregate_type
    bad_type_ev = OutboxEvent(
        id=str(uuid.uuid4()),
        event_type="ticket.created",
        aggregate_type="TICKET",
        aggregate_id=msg_id,
        payload={},
        status=OutboxStatus.PROCESSED,
    )
    db_session.add(bad_type_ev)
    db_session.commit()
    p_bad_type = {"event_id": bad_type_ev.id, "workflow_execution_id": "exec-1"}
    r_bad_type = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p_bad_type),
        headers=_n8n_headers(p_bad_type),
    )
    assert r_bad_type.status_code == 422

    # Stale/wrong event association (message points to a different current_outbox_event_id)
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
    p_stale = {"event_id": other_ev.id, "workflow_execution_id": "exec-1"}
    r_stale = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p_stale),
        headers=_n8n_headers(p_stale),
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"]["code"] == "STALE_OUTBOX_EVENT"


def test_claim_event_status_legacy_duplicate_active_and_expired_rejections(
    client: TestClient, db_session: Session
) -> None:
    conv_id, msg_id, msg, ev = _setup_message(client, db_session)

    # PENDING event rejected
    p = {"event_id": ev.id, "workflow_execution_id": "exec-1"}
    r_pend = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p),
        headers=_n8n_headers(p),
    )
    assert r_pend.status_code == 409
    assert r_pend.json()["error"]["code"] == "EVENT_NOT_DISPATCHED"

    # FAILED event rejected
    ev.status = OutboxStatus.FAILED
    db_session.commit()
    r_fail = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p),
        headers=_n8n_headers(p),
    )
    assert r_fail.status_code == 409
    assert r_fail.json()["error"]["code"] == "OUTBOX_EVENT_FAILED"

    # Legacy message rejected
    ev.status = OutboxStatus.PROCESSED
    msg.requires_claim_lease = False
    db_session.commit()
    r_leg = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p),
        headers=_n8n_headers(p),
    )
    assert r_leg.status_code == 422
    assert r_leg.json()["error"]["code"] == "LEGACY_MESSAGE_NO_LEASE"

    # Enable lease and claim once
    msg.requires_claim_lease = True
    db_session.commit()
    r_ok = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p),
        headers=_n8n_headers(p),
    )
    assert r_ok.status_code == 200
    orig_token = r_ok.json()["lease_token"]

    # Duplicate same-execution claim rejected without generating new token
    r_dup = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p),
        headers=_n8n_headers(p),
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "DUPLICATE_EXECUTION_CLAIM"
    db_session.refresh(msg)
    assert msg.lease_token == orig_token

    # Different-execution active lease rejected
    p_other = {"event_id": ev.id, "workflow_execution_id": "exec-2"}
    r_other = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p_other),
        headers=_n8n_headers(p_other),
    )
    assert r_other.status_code == 409
    assert r_other.json()["error"]["code"] == "ACTIVE_LEASE"

    # Expired lease rejected (must go through recovery)
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()
    r_exp = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(p_other),
        headers=_n8n_headers(p_other),
    )
    assert r_exp.status_code == 409
    assert r_exp.json()["error"]["code"] == "LEASE_EXPIRED_PENDING_RECOVERY"


def test_postgres_concurrent_claim_allows_single_winner() -> None:
    """Two concurrent PostgreSQL claim attempts; exactly one succeeds."""
    user_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())
    msg_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())

    with Session(bind=pg_engine) as setup_db:
        user = User(
            id=user_id,
            email=f"pg_claim_{uuid.uuid4().hex[:8]}@campus.edu",
            full_name="PG Claim Tester",
            password_hash="scrypt$test",
            role=UserRole.STUDENT,
            is_active=True,
        )
        setup_db.add(user)
        setup_db.flush()

        conv = AIConversation(id=conv_id, user_id=user.id, title="PG Concurrent Claim")
        setup_db.add(conv)
        setup_db.flush()

        ev = OutboxEvent(
            id=ev_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id=msg_id,
            payload={"event_id": ev_id, "message_id": msg_id},
            status=OutboxStatus.PROCESSED,
        )
        setup_db.add(ev)
        setup_db.flush()

        msg = AIMessage(
            id=msg_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="Concurrent claim test",
            processing_status=ProcessingStatus.PENDING,
            current_outbox_event_id=ev_id,
            requires_claim_lease=True,
        )
        setup_db.add(msg)
        setup_db.commit()

    try:
        barrier = threading.Barrier(2)

        def _claim(exec_id: str) -> str:
            with Session(bind=pg_engine) as worker_db:
                barrier.wait(timeout=5)
                try:
                    claimed = ConversationRepository(worker_db).claim_message_for_processing(
                        conversation_id=conv_id,
                        message_id=msg_id,
                        event_id=ev_id,
                        workflow_execution_id=exec_id,
                        lease_seconds=180,
                    )
                    return f"OK:{claimed.lease_token}"
                except AppException as exc:
                    return f"ERR:{exc.code}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_claim, ["exec-pg-1", "exec-pg-2"]))

        oks = [r for r in results if r.startswith("OK:")]
        errs = [r for r in results if r == "ERR:ACTIVE_LEASE"]
        assert len(oks) == 1
        assert len(errs) == 1
    finally:
        with Session(bind=pg_engine) as cleanup_db:
            cleanup_db.query(OutboxEvent).filter(OutboxEvent.aggregate_id == msg_id).delete()
            cleanup_db.query(User).filter(User.id == user_id).delete()
            cleanup_db.commit()
