from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.outbox.models import OutboxStatus
from app.core.outbox.repository import OutboxRepository
from app.core.security import sign_n8n_payload
from app.modules.auth.models import User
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


def _claim_for_callback(
    client: TestClient,
    db_session: Session,
    conv_id: str,
    msg_id: str,
    exec_id: str,
) -> dict[str, str]:
    from app.core.outbox.models import OutboxEvent, OutboxStatus
    from app.modules.ai_conversations.models import AIMessage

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
    return {
        "event_id": ev.id,
        "workflow_execution_id": exec_id,
        "lease_token": claim_res.json()["lease_token"],
    }


def _create_student_and_conv(client: TestClient) -> tuple[dict[str, str], str]:
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "clarify_stu@campus.edu",
            "full_name": "Clarify Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, "clarify_stu@campus.edu", "Password123!")
    conv = client.post("/api/v1/conversations", json={"title": "Lab Access"}, headers=hdr).json()
    return hdr, conv["id"]


def test_context_endpoint_auth_and_not_found(client: TestClient) -> None:
    hdr, conv_id = _create_student_and_conv(client)
    settings = get_settings()

    # Unauthenticated -> 401
    assert client.get(f"/api/v1/internal/conversations/{conv_id}/context").status_code == 401
    # Regular user JWT cannot access internal endpoint -> 401
    assert client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=hdr).status_code == 401
    # Non-existent conversation -> 404
    assert (
        client.get(
            "/api/v1/internal/conversations/does-not-exist/context",
            headers={"X-Service-Token": settings.n8n_service_token},
        ).status_code
        == 404
    )


def test_multi_turn_clarification_outbox_and_context_ordering(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    settings = get_settings()
    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
    dept = client.post("/api/v1/departments", json={"code": "LABS", "name": "Labs"}, headers=admin_hdr).json()
    client.post(
        "/api/v1/categories",
        json={"code": "LAB_ACCESS", "name": "Lab Access", "department_id": dept["id"]},
        headers=admin_hdr,
    )

    hdr, conv_id = _create_student_and_conv(client)

    # Turn 1: Student sends vague request
    q1 = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "My lab card stopped working"},
        headers=hdr,
    )
    assert q1.status_code == 202
    msg1_id = q1.json()["message_id"]

    # Callback asks for clarification (even if requires_human_intervention=True, no draft is created!)
    lease1 = _claim_for_callback(client, db_session, conv_id, msg1_id, "exec-clarify-1")
    cb1_payload = {
        "message_id": msg1_id,
        **lease1,
        "processing_status": "COMPLETED",
        "assistant_reply": "Which building and lab room number do you need access to?",
        "intent": "LAB_ACCESS",
        "needs_clarification": True,
        "clarification_questions": ["Which building?", "Which lab room number?"],
        "missing_information": ["building", "room_number"],
        "requires_human_intervention": True,
    }
    cb1 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb1_payload),
        headers=_n8n_headers(cb1_payload),
    )
    assert cb1.status_code == 200

    # Duplicate clarification callback is idempotent
    cb1_dup = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb1_payload),
        headers=_n8n_headers(cb1_payload),
    )
    assert cb1_dup.status_code == 200

    # No TicketDraft or Ticket created while awaiting clarification
    assert client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json() == []
    assert client.get("/api/v1/tickets", headers=hdr).json() == []

    # Context reflects AWAITING_CLARIFICATION, sanitized requester, and chronological messages
    ctx1 = client.get(
        f"/api/v1/internal/conversations/{conv_id}/context",
        headers={"X-Service-Token": settings.n8n_service_token},
    )
    assert ctx1.status_code == 200
    body1 = ctx1.json()
    assert body1["status"] == "AWAITING_CLARIFICATION"
    assert body1["requester"]["role"] == "STUDENT"
    assert "email" not in body1["requester"]
    assert "password_hash" not in ctx1.text
    assert body1["original_user_request"] == "My lab card stopped working"
    assert body1["pending_clarification"]["is_awaiting_clarification"] is True
    assert body1["pending_clarification"]["clarification_questions"] == [
        "Which building?",
        "Which lab room number?",
    ]
    assert [m["sender_type"] for m in body1["messages"]] == ["USER", "ASSISTANT"]

    # Turn 2: Student replies with clarification -> transitions back to ACTIVE + creates OutboxEvent
    q2 = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "CS Block, Room 304"},
        headers=hdr,
    )
    assert q2.status_code == 202
    msg2_id = q2.json()["message_id"]

    outbox_events = OutboxRepository(db_session).list_by_aggregate("AI_MESSAGE", msg2_id)
    assert len(outbox_events) == 1
    assert outbox_events[0].status == OutboxStatus.PENDING

    # Context now shows ACTIVE, no pending clarification, and 3 chronological messages
    ctx2 = client.get(
        f"/api/v1/internal/conversations/{conv_id}/context?limit=2",
        headers={"X-Service-Token": settings.n8n_service_token},
    )
    assert ctx2.status_code == 200
    body2 = ctx2.json()
    assert body2["status"] == "ACTIVE"
    assert body2["original_user_request"] == "My lab card stopped working"
    assert body2["pending_clarification"]["is_awaiting_clarification"] is False
    assert len(body2["messages"]) == 2
    assert [m["content"] for m in body2["messages"]] == [
        "Which building and lab room number do you need access to?",
        "CS Block, Room 304",
    ]

    # Final callback proposes ticket draft -> still no ticket until user confirms
    lease2 = _claim_for_callback(client, db_session, conv_id, msg2_id, "exec-clarify-2")
    cb2_payload = {
        "message_id": msg2_id,
        **lease2,
        "processing_status": "COMPLETED",
        "assistant_reply": "I have prepared a lab access ticket for CS Block, Room 304. Please confirm.",
        "intent": "LAB_ACCESS",
        "needs_clarification": False,
        "requires_human_intervention": True,
        "recommended_category_code": "LAB_ACCESS",
        "recommended_department_code": "LABS",
        "proposed_title": "Lab Card Access - CS Block Room 304",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb2_payload),
            headers=_n8n_headers(cb2_payload),
        ).status_code
        == 200
    )
    drafts = client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json()
    assert len(drafts) == 1
    assert client.get("/api/v1/tickets", headers=hdr).json() == []


def test_invalid_conversation_and_callback_state_transitions(
    client: TestClient, db_session: Session
) -> None:
    hdr, conv_id = _create_student_and_conv(client)
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Test message"},
        headers=hdr,
    ).json()["message_id"]

    # Cannot transition back to PENDING
    p_pending = {
        "message_id": msg_id,
        "workflow_execution_id": "exec-bad-1",
        "processing_status": "PENDING",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(p_pending),
            headers=_n8n_headers(p_pending),
        ).status_code
        == 422
    )

    # Complete the message
    lease_done = _claim_for_callback(client, db_session, conv_id, msg_id, "exec-done-1")
    p_done = {
        "message_id": msg_id,
        **lease_done,
        "processing_status": "COMPLETED",
        "assistant_reply": "Here is your answer.",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(p_done),
            headers=_n8n_headers(p_done),
        ).status_code
        == 200
    )

    # Cannot overwrite COMPLETED with FAILED -> 409 Conflict
    p_fail = {
        "message_id": msg_id,
        **lease_done,
        "processing_status": "FAILED",
        "error_message": "oops",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(p_fail),
            headers=_n8n_headers(p_fail),
        ).status_code
        == 409
    )


def test_concurrent_completed_callbacks_create_single_reply_and_draft(tmp_path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from app.core.database import Base
    from app.core.security import hash_password
    from app.modules.ai_conversations.models import AIConversation, AIMessage, MessageSenderType, TicketDraft
    from app.modules.ai_conversations.schemas import AICallbackRequest
    from app.modules.ai_conversations.service import ConversationService
    from app.modules.auth.models import User, UserRole
    from app.modules.departments.models import Department, TicketCategory

    db_file = tmp_path / "concurrent_callbacks.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False, "timeout": 15})
    Base.metadata.create_all(bind=eng)

    with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as db:
        user = User(
            email="cb_conc@campus.edu",
            full_name="Callback Conc",
            password_hash=hash_password("Password123!"),
            role=UserRole.STUDENT,
            is_active=True,
        )
        dept = Department(code="IT_CB", name="IT CB")
        db.add_all([user, dept])
        db.flush()
        cat = TicketCategory(code="WIFI_CB", name="Wi-Fi CB", department_id=dept.id)
        conv = AIConversation(user_id=user.id, title="Concurrent CB")
        db.add_all([cat, conv])
        db.commit()
        queued = ConversationService(db).queue_user_message(conv.id, user, "Wi-Fi broken")
        conv_id = conv.id
        msg_id = queued.message_id
        msg_obj = db.get(AIMessage, msg_id)
        assert msg_obj is not None
        ev_id = msg_obj.current_outbox_event_id
        assert ev_id is not None
        ev_obj = db.get(OutboxRepository(db).get_by_id(ev_id).__class__, ev_id)
        assert ev_obj is not None
        ev_obj.status = OutboxStatus.PROCESSED
        db.commit()
        claimed = ConversationService(db).claim_message_for_processing(
            conversation_id=conv_id,
            message_id=msg_id,
            event_id=ev_id,
            workflow_execution_id="exec-conc-1",
        )
        lease_token = claimed.lease_token

    barrier = threading.Barrier(2)
    cb_req = AICallbackRequest(
        message_id=msg_id,
        event_id=ev_id,
        workflow_execution_id="exec-conc-1",
        lease_token=lease_token,
        processing_status="COMPLETED",
        assistant_reply="Confirmed issue, draft created.",
        intent="WIFI",
        requires_human_intervention=True,
        recommended_category_code="WIFI_CB",
        recommended_department_code="IT_CB",
        proposed_title="Wi-Fi Issue",
    )

    def _run_callback() -> str:
        with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as thread_db:
            svc = ConversationService(thread_db)
            orig_get = svc.repo.get_message
            waited = False

            def _synced_get(mid: str):
                nonlocal waited
                rec = orig_get(mid)
                if not waited:
                    waited = True
                    barrier.wait(timeout=5)
                return rec

            svc.repo.get_message = _synced_get  # type: ignore[method-assign]
            res = svc.handle_n8n_callback(conv_id, cb_req)
            return res.id

    with ThreadPoolExecutor(max_workers=2) as pool:
        reply_ids = list(pool.map(lambda _: _run_callback(), range(2)))

    assert len(set(reply_ids)) == 1

    with Session(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False) as verify_db:
        assistants = list(
            verify_db.scalars(
                select(AIMessage).where(
                    AIMessage.parent_message_id == msg_id,
                    AIMessage.sender_type == MessageSenderType.ASSISTANT,
                )
            ).all()
        )
        drafts = list(verify_db.scalars(select(TicketDraft).where(TicketDraft.source_message_id == msg_id)).all())
        assert len(assistants) == 1
        assert len(drafts) == 1

    eng.dispose()


def test_late_callback_cannot_overwrite_escalated_or_archived_conversation(
    client: TestClient, admin_user: User, db_session: Session
) -> None:
    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
    dept = client.post("/api/v1/departments", json={"code": "ESC_D", "name": "Esc Dept"}, headers=admin_hdr).json()
    client.post(
        "/api/v1/categories",
        json={"code": "ESC_C", "name": "Esc Cat", "department_id": dept["id"]},
        headers=admin_hdr,
    )

    hdr, conv_id = _create_student_and_conv(client)
    msg1_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Need escalation"},
        headers=hdr,
    ).json()["message_id"]

    lease_esc = _claim_for_callback(client, db_session, conv_id, msg1_id, "exec-esc-1")
    cb_draft = {
        "message_id": msg1_id,
        **lease_esc,
        "processing_status": "COMPLETED",
        "assistant_reply": "Draft ready.",
        "requires_human_intervention": True,
        "recommended_category_code": "ESC_C",
        "recommended_department_code": "ESC_D",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_draft),
            headers=_n8n_headers(cb_draft),
        ).status_code
        == 200
    )
    draft_id = client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json()[0]["id"]
    assert (
        client.post(
            f"/api/v1/conversations/{conv_id}/drafts/{draft_id}/confirm",
            json={},
            headers=hdr,
        ).status_code
        == 200
    )

    # Late callback on ESCALATED_TO_TICKET conversation is rejected
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_draft),
            headers=_n8n_headers(cb_draft),
        ).status_code
        == 422
    )


def test_clarification_validation_rejects_invalid_payloads(client: TestClient) -> None:
    hdr, conv_id = _create_student_and_conv(client)
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Help"},
        headers=hdr,
    ).json()["message_id"]

    invalid_payloads = [
        # Missing assistant_reply when needs_clarification=True
        {
            "message_id": msg_id,
            "workflow_execution_id": "exec-inv-1",
            "processing_status": "COMPLETED",
            "assistant_reply": "   ",
            "needs_clarification": True,
            "clarification_questions": ["Which room?"],
        },
        # Missing clarification_questions when needs_clarification=True
        {
            "message_id": msg_id,
            "workflow_execution_id": "exec-inv-2",
            "processing_status": "COMPLETED",
            "assistant_reply": "Please clarify.",
            "needs_clarification": True,
            "clarification_questions": [],
        },
        # Too many clarification_questions (>5)
        {
            "message_id": msg_id,
            "workflow_execution_id": "exec-inv-3",
            "processing_status": "COMPLETED",
            "assistant_reply": "Please clarify.",
            "needs_clarification": True,
            "clarification_questions": ["Q1?", "Q2?", "Q3?", "Q4?", "Q5?", "Q6?"],
        },
        # Empty question item
        {
            "message_id": msg_id,
            "workflow_execution_id": "exec-inv-4",
            "processing_status": "COMPLETED",
            "assistant_reply": "Please clarify.",
            "needs_clarification": True,
            "clarification_questions": ["  "],
        },
    ]

    for bad in invalid_payloads:
        resp = client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(bad),
            headers=_n8n_headers(bad),
        )
        assert resp.status_code == 422, f"Expected 422 for {bad}, got {resp.status_code}"


def test_clarification_attempt_count_semantics_and_window_independence(
    client: TestClient, db_session: Session
) -> None:
    settings = get_settings()
    svc_hdr = {"X-Service-Token": settings.n8n_service_token}
    hdr, conv_id = _create_student_and_conv(client)

    # 1. Zero attempts initially
    ctx0 = client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=svc_hdr)
    assert ctx0.status_code == 200
    assert ctx0.json()["pending_clarification"]["clarification_attempt_count"] == 0

    # 2. User message + non-clarification assistant response -> still 0
    m1 = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Hello, what are library hours?"},
        headers=hdr,
    ).json()["message_id"]
    ctx_after_user = client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=svc_hdr)
    assert ctx_after_user.json()["pending_clarification"]["clarification_attempt_count"] == 0

    lease_norm = _claim_for_callback(client, db_session, conv_id, m1, "exec-cnt-normal")
    cb_normal = {
        "message_id": m1,
        **lease_norm,
        "processing_status": "COMPLETED",
        "assistant_reply": "The library is open from 8 AM to 8 PM.",
        "needs_clarification": False,
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_normal),
            headers=_n8n_headers(cb_normal),
        ).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=svc_hdr).json()[
            "pending_clarification"
        ]["clarification_attempt_count"]
        == 0
    )

    # 3. Failed callback -> still 0
    m_fail = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "My lab access is broken"},
        headers=hdr,
    ).json()["message_id"]
    lease_fail = _claim_for_callback(client, db_session, conv_id, m_fail, "exec-cnt-fail")
    cb_fail = {
        "message_id": m_fail,
        **lease_fail,
        "processing_status": "FAILED",
        "error_message": "Temporary timeout",
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_fail),
            headers=_n8n_headers(cb_fail),
        ).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=svc_hdr).json()[
            "pending_clarification"
        ]["clarification_attempt_count"]
        == 0
    )

    # 4. First clarification attempt -> 1 (and duplicate callback does not increment)
    m2 = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Need lab access"},
        headers=hdr,
    ).json()["message_id"]
    lease_c1 = _claim_for_callback(client, db_session, conv_id, m2, "exec-cnt-c1")
    cb_c1 = {
        "message_id": m2,
        **lease_c1,
        "processing_status": "COMPLETED",
        "assistant_reply": "Which lab do you need access to?",
        "needs_clarification": True,
        "clarification_questions": ["Which lab do you need access to?"],
        "missing_information": ["lab_name"],
    }
    for _ in range(2):  # second call is duplicate idempotent replay
        assert (
            client.post(
                f"/api/v1/internal/conversations/{conv_id}/ai-callback",
                content=json.dumps(cb_c1),
                headers=_n8n_headers(cb_c1),
            ).status_code
            == 200
        )
    assert (
        client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=svc_hdr).json()[
            "pending_clarification"
        ]["clarification_attempt_count"]
        == 1
    )

    # 5. User follow-up (status -> ACTIVE) does not change count; second clarification -> 2
    m3 = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Computer lab"},
        headers=hdr,
    ).json()["message_id"]
    ctx_active = client.get(f"/api/v1/internal/conversations/{conv_id}/context", headers=svc_hdr).json()
    assert ctx_active["status"] == "ACTIVE"
    assert ctx_active["pending_clarification"]["is_awaiting_clarification"] is False
    assert ctx_active["pending_clarification"]["clarification_attempt_count"] == 1

    lease_c2 = _claim_for_callback(client, db_session, conv_id, m3, "exec-cnt-c2")
    cb_c2 = {
        "message_id": m3,
        **lease_c2,
        "processing_status": "COMPLETED",
        "assistant_reply": "Which building is that computer lab in?",
        "needs_clarification": True,
        "clarification_questions": ["Which building is that computer lab in?"],
        "missing_information": ["building"],
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_c2),
            headers=_n8n_headers(cb_c2),
        ).status_code
        == 200
    )

    # 6. Window truncation (limit=1) still reports full conversation count == 2
    ctx_trunc = client.get(
        f"/api/v1/internal/conversations/{conv_id}/context?limit=1",
        headers=svc_hdr,
    ).json()
    assert len(ctx_trunc["messages"]) == 1
    assert ctx_trunc["pending_clarification"]["clarification_attempt_count"] == 2

    # 7. Public APIs must not expose internal context or clarification_attempt_count
    pub_convs = client.get("/api/v1/conversations", headers=hdr).json()
    assert "pending_clarification" not in pub_convs[0]
    assert "clarification_attempt_count" not in pub_convs[0]
    pub_msgs = client.get(f"/api/v1/conversations/{conv_id}/messages", headers=hdr).json()
    for msg in pub_msgs:
        assert "clarification_attempt_count" not in msg
        assert "analysis_metadata" not in msg
