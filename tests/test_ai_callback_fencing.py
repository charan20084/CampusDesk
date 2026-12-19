from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import threading
import time
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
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
    TicketDraft,
)
from app.modules.ai_conversations.repository import ConversationRepository
from app.modules.ai_conversations.schemas import AICallbackRequest
from app.modules.ai_conversations.service import ConversationService
from app.modules.auth.models import User, UserRole
from app.modules.departments.models import Department, TicketCategory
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


def _setup_claimed(
    client: TestClient, db_session: Session, exec_id: str = "exec-fence-1"
) -> tuple[dict[str, str], str, str, AIMessage, OutboxEvent, str]:
    email = f"fence_{uuid.uuid4().hex[:8]}@campus.edu"
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Fence Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, email, "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Fence Test"}, headers=hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Need help with hostel gate pass"},
        headers=hdr,
    ).json()["message_id"]
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    ev = db_session.get(OutboxEvent, msg.current_outbox_event_id)
    assert ev is not None
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    claim_req = {"event_id": ev.id, "workflow_execution_id": exec_id}
    claim_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(claim_req),
        headers=_n8n_headers(claim_req),
    )
    assert claim_res.status_code == 200
    token = claim_res.json()["lease_token"]
    db_session.refresh(msg)
    return hdr, conv_id, msg_id, msg, ev, token


def test_callback_fencing_valid_missing_wrong_expired_and_recovery_replacement(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, msg, ev, token = _setup_claimed(client, db_session)

    # Whitespace-only workflow_execution_id rejected
    blank_exec = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "   ",
        "lease_token": token,
        "processing_status": "COMPLETED",
        "assistant_reply": "Hi",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(blank_exec),
            headers=_n8n_headers(blank_exec),
        ).status_code
        == 422
    )

    # Missing event_id / lease_token for requires_claim_lease=True rejected
    missing_lease = {
        "message_id": msg_id,
        "workflow_execution_id": "exec-fence-1",
        "processing_status": "COMPLETED",
        "assistant_reply": "Hi",
    }
    r_miss = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(missing_lease),
        headers=_n8n_headers(missing_lease),
    )
    assert r_miss.status_code == 422
    assert r_miss.json()["error"]["code"] == "LEASE_FIELDS_REQUIRED"

    # Wrong message_id -> 404
    wrong_msg = {
        "message_id": str(uuid.uuid4()),
        "event_id": ev.id,
        "workflow_execution_id": "exec-fence-1",
        "lease_token": token,
        "processing_status": "COMPLETED",
        "assistant_reply": "Hi",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(wrong_msg),
            headers=_n8n_headers(wrong_msg),
        ).status_code
        == 404
    )

    # Wrong workflow_execution_id -> 409 EXECUTION_MISMATCH
    wrong_exec = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "wrong-exec",
        "lease_token": token,
        "processing_status": "COMPLETED",
        "assistant_reply": "Hi",
    }
    r_wexec = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(wrong_exec),
        headers=_n8n_headers(wrong_exec),
    )
    assert r_wexec.status_code == 409
    assert r_wexec.json()["error"]["code"] == "EXECUTION_MISMATCH"

    # Wrong lease_token -> 409 INVALID_LEASE_TOKEN
    wrong_tok = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-fence-1",
        "lease_token": "wrong-token",
        "processing_status": "COMPLETED",
        "assistant_reply": "Hi",
    }
    r_wtok = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(wrong_tok),
        headers=_n8n_headers(wrong_tok),
    )
    assert r_wtok.status_code == 409
    assert r_wtok.json()["error"]["code"] == "INVALID_LEASE_TOKEN"

    # Expired lease rejected -> 409 LEASE_EXPIRED
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.commit()
    valid_cb = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-fence-1",
        "lease_token": token,
        "processing_status": "COMPLETED",
        "assistant_reply": "Here are gate pass details.",
    }
    r_exp = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(valid_cb),
        headers=_n8n_headers(valid_cb),
    )
    assert r_exp.status_code == 409
    assert r_exp.json()["error"]["code"] == "LEASE_EXPIRED"

    # After stale recovery replaces the event, old callback is rejected -> 409 STALE_OUTBOX_EVENT
    assert ConversationRepository(db_session).recover_stale_processing_messages() == 1
    r_stale = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(valid_cb),
        headers=_n8n_headers(valid_cb),
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"]["code"] == "STALE_OUTBOX_EVENT"

    # New execution claims replacement event and completes successfully
    db_session.refresh(msg)
    new_ev_id = msg.current_outbox_event_id
    assert new_ev_id != ev.id
    new_ev = db_session.get(OutboxEvent, new_ev_id)
    assert new_ev is not None
    new_ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    claim2 = {"event_id": new_ev_id, "workflow_execution_id": "exec-fence-2"}
    c2_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=json.dumps(claim2),
        headers=_n8n_headers(claim2),
    )
    assert c2_res.status_code == 200
    tok2 = c2_res.json()["lease_token"]

    valid_cb2 = {
        "message_id": msg_id,
        "event_id": new_ev_id,
        "workflow_execution_id": "exec-fence-2",
        "lease_token": tok2,
        "processing_status": "COMPLETED",
        "assistant_reply": "Here are gate pass details.",
    }
    r_ok = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(valid_cb2),
        headers=_n8n_headers(valid_cb2),
    )
    assert r_ok.status_code == 200
    assert "lease_token" not in r_ok.text

    # Duplicate callback from same execution -> 200 idempotent
    r_dup = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(valid_cb2),
        headers=_n8n_headers(valid_cb2),
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["id"] == r_ok.json()["id"]

    # Different execution after completion -> 409 EXECUTION_MISMATCH
    other_after_done = {**valid_cb2, "workflow_execution_id": "other-exec-99"}
    r_diff = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(other_after_done),
        headers=_n8n_headers(other_after_done),
    )
    assert r_diff.status_code == 409
    assert r_diff.json()["error"]["code"] == "EXECUTION_MISMATCH"


def test_callback_after_failure_and_legacy_tokenless_compatibility(
    client: TestClient, db_session: Session
) -> None:
    hdr, conv_id, msg_id, msg, ev, token = _setup_claimed(client, db_session, exec_id="exec-fail-1")

    cb_fail = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-fail-1",
        "lease_token": token,
        "processing_status": "FAILED",
        "error_message": "Gemini timeout",
    }
    r_f1 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb_fail),
        headers=_n8n_headers(cb_fail),
    )
    assert r_f1.status_code == 200

    # Same execution FAILED retry -> 200 idempotent
    r_f2 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb_fail),
        headers=_n8n_headers(cb_fail),
    )
    assert r_f2.status_code == 200

    # COMPLETED after FAILED -> 409
    cb_comp = {**cb_fail, "processing_status": "COMPLETED", "assistant_reply": "Too late"}
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_comp),
            headers=_n8n_headers(cb_comp),
        ).status_code
        == 409
    )

    # Legacy message (requires_claim_lease=False) accepts tokenless callback
    leg_msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Legacy message"},
        headers=hdr,
    ).json()["message_id"]
    leg_msg = db_session.get(AIMessage, leg_msg_id)
    assert leg_msg is not None
    leg_msg.requires_claim_lease = False
    db_session.commit()

    leg_cb = {
        "message_id": leg_msg_id,
        "workflow_execution_id": "exec-legacy-1",
        "processing_status": "COMPLETED",
        "assistant_reply": "Legacy reply works.",
    }
    r_leg = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(leg_cb),
        headers=_n8n_headers(leg_cb),
    )
    assert r_leg.status_code == 200


def test_postgres_concurrent_callbacks_recovery_and_outbox_failure_races() -> None:
    """PostgreSQL multi-session concurrency tests for callback vs callback, recovery, and outbox failure."""
    user_id = str(uuid.uuid4())
    dept_id = str(uuid.uuid4())
    cat_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())
    msg1_id = str(uuid.uuid4())
    ev1_id = str(uuid.uuid4())
    tok1 = "pg-cb-tok-1"

    msg2_id = str(uuid.uuid4())
    ev2_id = str(uuid.uuid4())
    tok2 = "pg-cb-tok-2"

    with Session(bind=pg_engine) as setup_db:
        user = User(
            id=user_id,
            email=f"pg_cb_{uuid.uuid4().hex[:8]}@campus.edu",
            full_name="PG CB Tester",
            password_hash="scrypt$test",
            role=UserRole.STUDENT,
            is_active=True,
        )
        dept = Department(id=dept_id, code=f"D_{uuid.uuid4().hex[:6]}", name="PG Dept")
        setup_db.add_all([user, dept])
        setup_db.flush()

        cat = TicketCategory(id=cat_id, code=f"C_{uuid.uuid4().hex[:6]}", name="PG Cat", department_id=dept_id)
        conv = AIConversation(id=conv_id, user_id=user_id, title="PG Races")
        setup_db.add_all([cat, conv])
        setup_db.flush()

        ev1 = OutboxEvent(
            id=ev1_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id=msg1_id,
            payload={"event_id": ev1_id, "message_id": msg1_id},
            status=OutboxStatus.PROCESSED,
        )
        ev2 = OutboxEvent(
            id=ev2_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id=msg2_id,
            payload={"event_id": ev2_id, "message_id": msg2_id},
            status=OutboxStatus.PROCESSING,
        )
        setup_db.add_all([ev1, ev2])
        setup_db.flush()

        msg1 = AIMessage(
            id=msg1_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="Concurrent callback msg",
            processing_status=ProcessingStatus.PROCESSING,
            workflow_execution_id="exec-pg-cb1",
            current_outbox_event_id=ev1_id,
            requires_claim_lease=True,
            lease_token=tok1,
            lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=120),
        )
        msg2 = AIMessage(
            id=msg2_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="Race with failure/recovery",
            processing_status=ProcessingStatus.PROCESSING,
            workflow_execution_id="exec-pg-cb2",
            current_outbox_event_id=ev2_id,
            requires_claim_lease=True,
            lease_token=tok2,
            lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=120),
        )
        setup_db.add_all([msg1, msg2])
        setup_db.commit()

        cat_code = cat.code
        dept_code = dept.code

    try:
        # 1. Two concurrent callbacks on msg1 -> single assistant message & single TicketDraft
        barrier1 = threading.Barrier(2)
        cb_req1 = AICallbackRequest(
            message_id=msg1_id,
            event_id=ev1_id,
            workflow_execution_id="exec-pg-cb1",
            lease_token=tok1,
            processing_status="COMPLETED",
            assistant_reply="Draft created.",
            requires_human_intervention=True,
            recommended_category_code=cat_code,
            recommended_department_code=dept_code,
            proposed_title="PG Draft",
        )

        def _cb_worker(_: int) -> str:
            with Session(bind=pg_engine) as wdb:
                barrier1.wait(timeout=5)
                return ConversationService(wdb).handle_n8n_callback(conv_id, cb_req1).id

        with ThreadPoolExecutor(max_workers=2) as pool:
            reply_ids = list(pool.map(_cb_worker, range(2)))
        assert len(set(reply_ids)) == 1

        with Session(bind=pg_engine) as vdb:
            assistants = list(
                vdb.scalars(
                    select(AIMessage).where(
                        AIMessage.parent_message_id == msg1_id,
                        AIMessage.sender_type == MessageSenderType.ASSISTANT,
                    )
                ).all()
            )
            drafts = list(vdb.scalars(select(TicketDraft).where(TicketDraft.source_message_id == msg1_id)).all())
            assert len(assistants) == 1
            assert len(drafts) == 1

        # 2. Callback racing with outbox failure transition on msg2 -> callback wins, failure cannot overwrite
        barrier2 = threading.Barrier(2)
        cb_req2 = AICallbackRequest(
            message_id=msg2_id,
            event_id=ev2_id,
            workflow_execution_id="exec-pg-cb2",
            lease_token=tok2,
            processing_status="COMPLETED",
            assistant_reply="Completed before outbox failure.",
        )

        def _cb2() -> str:
            with Session(bind=pg_engine) as wdb:
                barrier2.wait(timeout=5)
                return ConversationService(wdb).handle_n8n_callback(conv_id, cb_req2).id

        def _fail2() -> bool:
            with Session(bind=pg_engine) as wdb:
                barrier2.wait(timeout=5)
                return OutboxRepository(wdb).mark_failed_with_ai_message(
                    ev2_id,
                    aggregate_type="AI_MESSAGE",
                    aggregate_id=msg2_id,
                    attempts=1,
                    error_message="Late failure",
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_cb = pool.submit(_cb2)
            f_fail = pool.submit(_fail2)
            assert f_cb.result() is not None
            f_fail.result()

        with Session(bind=pg_engine) as vdb2:
            m2 = vdb2.get(AIMessage, msg2_id)
            assert m2 is not None
            assert m2.processing_status == ProcessingStatus.COMPLETED
            assert ConversationRepository(vdb2).recover_stale_processing_messages() == 0
    finally:
        with Session(bind=pg_engine) as cleanup_db:
            cleanup_db.query(OutboxEvent).filter(OutboxEvent.aggregate_id.in_([msg1_id, msg2_id])).delete(
                synchronize_session=False
            )
            cleanup_db.query(User).filter(User.id == user_id).delete()
            cleanup_db.query(TicketCategory).filter(TicketCategory.id == cat_id).delete()
            cleanup_db.query(Department).filter(Department.id == dept_id).delete()
            cleanup_db.commit()


def test_exact_expiry_boundary_is_expired_across_claim_renew_callback_and_recovery(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.modules.ai_conversations.repository as repo_mod
    import app.modules.ai_conversations.service as svc_mod

    _, conv_id, msg_id, msg, ev, token = _setup_claimed(client, db_session, exec_id="exec-bound-1")
    fixed_now = datetime.now(timezone.utc).replace(microsecond=0)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is not None else fixed_now.replace(tzinfo=None)

    msg.lease_expires_at = fixed_now
    db_session.commit()

    monkeypatch.setattr(repo_mod, "datetime", _FrozenDateTime)
    monkeypatch.setattr(svc_mod, "datetime", _FrozenDateTime)

    # At lease_expires_at == now: renew and callback both reject as expired
    renew_req = {"event_id": ev.id, "workflow_execution_id": "exec-bound-1", "lease_token": token}
    r_renew = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/renew",
        content=json.dumps(renew_req),
        headers=_n8n_headers(renew_req),
    )
    assert r_renew.status_code == 409
    assert r_renew.json()["error"]["code"] == "LEASE_EXPIRED"

    cb_req = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-bound-1",
        "lease_token": token,
        "processing_status": "COMPLETED",
        "assistant_reply": "At boundary",
    }
    r_cb = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb_req),
        headers=_n8n_headers(cb_req),
    )
    assert r_cb.status_code == 409
    assert r_cb.json()["error"]["code"] == "LEASE_EXPIRED"

    # Recovery treats lease_expires_at <= now as expired and recovers cleanly
    assert ConversationRepository(db_session).recover_stale_processing_messages() == 1
    db_session.refresh(msg)
    assert msg.processing_status == ProcessingStatus.PENDING
    assert msg.recovery_attempts == 1


def test_postgres_concurrent_callback_vs_recovery_and_callback_vs_renewal() -> None:
    """PostgreSQL multi-session races: callback vs stale recovery, and callback vs lease renewal."""
    user_id = str(uuid.uuid4())
    dept_id = str(uuid.uuid4())
    cat_id = str(uuid.uuid4())
    conv_id = str(uuid.uuid4())

    msg_exp_id = str(uuid.uuid4())
    ev_exp_id = str(uuid.uuid4())
    tok_exp = "pg-exp-tok"

    msg_ren_id = str(uuid.uuid4())
    ev_ren_id = str(uuid.uuid4())
    tok_ren = "pg-ren-tok"

    with Session(bind=pg_engine) as setup_db:
        user = User(
            id=user_id,
            email=f"pg_r4_{uuid.uuid4().hex[:8]}@campus.edu",
            full_name="PG R4 Tester",
            password_hash="scrypt$test",
            role=UserRole.STUDENT,
            is_active=True,
        )
        dept = Department(id=dept_id, code=f"D4_{uuid.uuid4().hex[:5]}", name="PG R4 Dept")
        setup_db.add_all([user, dept])
        setup_db.flush()

        cat = TicketCategory(id=cat_id, code=f"C4_{uuid.uuid4().hex[:5]}", name="PG R4 Cat", department_id=dept_id)
        conv = AIConversation(id=conv_id, user_id=user_id, title="PG R4 Races")
        setup_db.add_all([cat, conv])
        setup_db.flush()

        ev_exp = OutboxEvent(
            id=ev_exp_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id=msg_exp_id,
            payload={"event_id": ev_exp_id, "message_id": msg_exp_id, "conversation_id": conv_id, "user_id": user_id, "user_role": "STUDENT", "content": "Expired race"},
            status=OutboxStatus.PROCESSED,
        )
        ev_ren = OutboxEvent(
            id=ev_ren_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id=msg_ren_id,
            payload={"event_id": ev_ren_id, "message_id": msg_ren_id, "conversation_id": conv_id, "user_id": user_id, "user_role": "STUDENT", "content": "Renew race"},
            status=OutboxStatus.PROCESSED,
        )
        setup_db.add_all([ev_exp, ev_ren])
        setup_db.flush()

        msg_exp = AIMessage(
            id=msg_exp_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="Expired race",
            processing_status=ProcessingStatus.PROCESSING,
            workflow_execution_id="exec-pg-exp",
            current_outbox_event_id=ev_exp_id,
            requires_claim_lease=True,
            lease_token=tok_exp,
            lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        )
        msg_ren = AIMessage(
            id=msg_ren_id,
            conversation_id=conv_id,
            sender_type=MessageSenderType.USER,
            content="Renew race",
            processing_status=ProcessingStatus.PROCESSING,
            workflow_execution_id="exec-pg-ren",
            current_outbox_event_id=ev_ren_id,
            requires_claim_lease=True,
            lease_token=tok_ren,
            lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        )
        setup_db.add_all([msg_exp, msg_ren])
        setup_db.commit()
        cat_code = cat.code
        dept_code = dept.code

    try:
        # 1. Expired message: callback vs stale recovery
        b_exp = threading.Barrier(2)
        cb_exp_req = AICallbackRequest(
            message_id=msg_exp_id,
            event_id=ev_exp_id,
            workflow_execution_id="exec-pg-exp",
            lease_token=tok_exp,
            processing_status="COMPLETED",
            assistant_reply="Expired callback should lose",
        )

        def _cb_exp() -> str:
            with Session(bind=pg_engine) as wdb:
                b_exp.wait(timeout=5)
                try:
                    ConversationService(wdb).handle_n8n_callback(conv_id, cb_exp_req)
                    return "OK"
                except AppException as exc:
                    return f"ERR:{exc.code}"

        def _rec_exp() -> int:
            with Session(bind=pg_engine) as wdb:
                b_exp.wait(timeout=5)
                return ConversationRepository(wdb).recover_stale_processing_messages()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_cb = pool.submit(_cb_exp)
            f_rec = pool.submit(_rec_exp)
            cb_out = f_cb.result()
            rec_out = f_rec.result()

        assert cb_out in ("ERR:LEASE_EXPIRED", "ERR:STALE_OUTBOX_EVENT")
        assert rec_out == 1

        with Session(bind=pg_engine) as vdb:
            m_exp = vdb.get(AIMessage, msg_exp_id)
            assert m_exp is not None
            assert m_exp.processing_status == ProcessingStatus.PENDING
            assert m_exp.recovery_attempts == 1
            assert m_exp.current_outbox_event_id != ev_exp_id
            assert list(vdb.scalars(select(AIMessage).where(AIMessage.parent_message_id == msg_exp_id)).all()) == []

        # 2. Active message: callback vs lease renewal
        b_ren = threading.Barrier(2)
        cb_ren_req = AICallbackRequest(
            message_id=msg_ren_id,
            event_id=ev_ren_id,
            workflow_execution_id="exec-pg-ren",
            lease_token=tok_ren,
            processing_status="COMPLETED",
            assistant_reply="Completed with draft.",
            requires_human_intervention=True,
            recommended_category_code=cat_code,
            recommended_department_code=dept_code,
            proposed_title="PG R4 Draft",
        )

        def _cb_ren() -> str:
            with Session(bind=pg_engine) as wdb:
                b_ren.wait(timeout=5)
                try:
                    return f"OK:{ConversationService(wdb).handle_n8n_callback(conv_id, cb_ren_req).id}"
                except AppException as exc:
                    return f"ERR:{exc.code}"

        def _ren_win() -> str:
            with Session(bind=pg_engine) as wdb:
                b_ren.wait(timeout=5)
                try:
                    r = ConversationRepository(wdb).renew_message_lease(
                        conversation_id=conv_id,
                        message_id=msg_ren_id,
                        event_id=ev_ren_id,
                        workflow_execution_id="exec-pg-ren",
                        lease_token=tok_ren,
                        lease_seconds=180,
                        max_lease_renewals=3,
                    )
                    return f"RENEW:{r.lease_renewed_count}"
                except AppException as exc:
                    return f"ERR:{exc.code}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_cb2 = pool.submit(_cb_ren)
            f_rn2 = pool.submit(_ren_win)
            cb2_res = f_cb2.result()
            rn2_res = f_rn2.result()

        assert cb2_res.startswith("OK:")
        assert rn2_res in ("RENEW:1", "ERR:ALREADY_COMPLETED")

        with Session(bind=pg_engine) as vdb2:
            m_ren = vdb2.get(AIMessage, msg_ren_id)
            assert m_ren is not None
            assert m_ren.processing_status == ProcessingStatus.COMPLETED
            assistants = list(
                vdb2.scalars(
                    select(AIMessage).where(
                        AIMessage.parent_message_id == msg_ren_id,
                        AIMessage.sender_type == MessageSenderType.ASSISTANT,
                    )
                ).all()
            )
            drafts = list(vdb2.scalars(select(TicketDraft).where(TicketDraft.source_message_id == msg_ren_id)).all())
            assert len(assistants) == 1
            assert len(drafts) == 1
    finally:
        with Session(bind=pg_engine) as cleanup_db:
            cleanup_db.query(OutboxEvent).filter(
                OutboxEvent.aggregate_id.in_([msg_exp_id, msg_ren_id])
            ).delete(synchronize_session=False)
            cleanup_db.query(User).filter(User.id == user_id).delete()
            cleanup_db.query(TicketCategory).filter(TicketCategory.id == cat_id).delete()
            cleanup_db.query(Department).filter(Department.id == dept_id).delete()
            cleanup_db.commit()
