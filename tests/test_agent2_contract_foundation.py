from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.core.security import sign_n8n_payload, sign_retrieval_receipt
from app.modules.ai_conversations.models import (
    AIMessage,
    ProcessingStatus,
    TicketDraft,
)
from app.modules.auth.models import User, UserRole
from app.modules.departments.models import Department, TicketCategory
from app.modules.knowledge.models import (
    DocumentApprovalStatus,
    DocumentChunk,
    IngestionStatus,
    KnowledgeDocument,
)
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
    client: TestClient,
    db_session: Session,
    *,
    exec_id: str = "exec-a2-1",
) -> tuple[dict[str, str], str, str, AIMessage, OutboxEvent, str]:
    email = f"a2_{uuid.uuid4().hex[:8]}@campus.edu"
    client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "Agent2 Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    hdr = auth_header(client, email, "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Agent2 Test"}, headers=hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Need help with confidential campus issue"},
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
    assert claim_res.status_code == 200, claim_res.text
    lease_token = claim_res.json()["lease_token"]
    db_session.expire_all()
    return hdr, conv_id, msg_id, msg, ev, lease_token


def _seed_department_and_category(
    db_session: Session,
    *,
    dept_code: str,
    cat_code: str,
    dept_confidential: bool,
    cat_confidential: bool,
    dept_active: bool = True,
    cat_active: bool = True,
) -> tuple[Department, TicketCategory]:
    dept = Department(
        code=dept_code,
        name=f"Dept {dept_code}",
        is_confidential_handler=dept_confidential,
        is_active=dept_active,
    )
    db_session.add(dept)
    db_session.flush()
    cat = TicketCategory(
        code=cat_code,
        name=f"Cat {cat_code}",
        department_id=dept.id,
        default_priority="HIGH",
        requires_confidential_handling=cat_confidential,
        is_active=cat_active,
    )
    db_session.add(cat)
    db_session.commit()
    return dept, cat


def _seed_approved_chunk(
    db_session: Session,
    *,
    approval_status: DocumentApprovalStatus = DocumentApprovalStatus.APPROVED,
    content: str = "Official hostel quiet hours begin at 10:00 PM every night.",
) -> tuple[KnowledgeDocument, DocumentChunk]:
    uploader = User(
        email=f"admin_{uuid.uuid4().hex[:8]}@campus.edu",
        full_name="Doc Admin",
        password_hash="not-used",
        role=UserRole.ADMIN,
        is_active=True,
    )
    db_session.add(uploader)
    db_session.flush()

    doc = KnowledgeDocument(
        title="Hostel Policy Handbook",
        document_type="POLICY",
        source_uri="https://campus.edu/docs/hostel-policy.pdf",
        version=2,
        approval_status=approval_status,
        ingestion_status=IngestionStatus.INDEXED,
        uploaded_by=uploader.id,
    )
    db_session.add(doc)
    db_session.flush()

    chunk = DocumentChunk(
        document_id=doc.id,
        chunk_index=0,
        content=content,
        embedding=[0.01] * 768,
    )
    db_session.add(chunk)
    db_session.commit()
    return doc, chunk


# ---------------------------------------------------------------------------
# 1. Agent 1 Sensitivity Persistence
# ---------------------------------------------------------------------------


def test_agent1_sensitivity_persistence_and_idempotent_no_downgrade(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, _, ev, lease_token = _setup_claimed_message(client, db_session)

    payload = {
        "event_id": ev.id,
        "workflow_execution_id": "exec-a2-1",
        "lease_token": lease_token,
        "is_sensitive": True,
        "primary_request_type": "COMPLAINT",
        "intent": "HARASSMENT_REPORT",
        "intent_confidence": 0.94,
        "multiple_requests_detected": False,
        "needs_clarification": False,
    }
    res1 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/agent1-result",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res1.status_code == 200, res1.text
    assert res1.json()["persisted_is_sensitive"] is True
    assert res1.json()["already_persisted"] is False

    # Duplicate submission with False must NOT downgrade persisted sensitivity
    downgrade_payload = {**payload, "is_sensitive": False}
    res2 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/agent1-result",
        content=json.dumps(downgrade_payload),
        headers=_n8n_headers(downgrade_payload),
    )
    assert res2.status_code == 200, res2.text
    assert res2.json()["persisted_is_sensitive"] is True
    assert res2.json()["already_persisted"] is True


def test_agent1_sensitivity_persistence_rejects_stale_lease(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, _, ev, lease_token = _setup_claimed_message(client, db_session)

    bad_exec = {
        "event_id": ev.id,
        "workflow_execution_id": "exec-wrong",
        "lease_token": lease_token,
        "is_sensitive": True,
    }
    r_exec = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/agent1-result",
        content=json.dumps(bad_exec),
        headers=_n8n_headers(bad_exec),
    )
    assert r_exec.status_code == 409

    bad_token = {
        "event_id": ev.id,
        "workflow_execution_id": "exec-a2-1",
        "lease_token": "wrong-token",
        "is_sensitive": True,
    }
    r_tok = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/agent1-result",
        content=json.dumps(bad_token),
        headers=_n8n_headers(bad_token),
    )
    assert r_tok.status_code == 409


# ---------------------------------------------------------------------------
# 2. Monotonic Sensitivity & Confidential Routing
# ---------------------------------------------------------------------------


def test_monotonic_sensitivity_agent1_true_agent2_false_enforced(
    client: TestClient, db_session: Session
) -> None:
    _seed_department_and_category(
        db_session,
        dept_code="CONF_GRIEV",
        cat_code="CONF_HARASS",
        dept_confidential=True,
        cat_confidential=True,
    )
    hdr, conv_id, msg_id, _, ev, lease_token = _setup_claimed_message(client, db_session)

    a1_payload = {
        "event_id": ev.id,
        "workflow_execution_id": "exec-a2-1",
        "lease_token": lease_token,
        "is_sensitive": True,
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/agent1-result",
            content=json.dumps(a1_payload),
            headers=_n8n_headers(a1_payload),
        ).status_code
        == 200
    )

    cb_payload = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-a2-1",
        "lease_token": lease_token,
        "processing_status": "COMPLETED",
        "assistant_reply": "I have prepared a confidential support draft for review.",
        "requires_human_intervention": True,
        "is_sensitive": False,  # Agent 2 attempts to mark non-sensitive
        "answer_status": "ESCALATE_TO_TICKET",
        "recommended_category_code": "CONF_HARASS",
        "recommended_department_code": "CONF_GRIEV",
        "proposed_title": "Confidential Support Request",
        "proposed_description": "User requested confidential assistance.",
    }
    cb_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb_payload),
        headers=_n8n_headers(cb_payload),
    )
    assert cb_res.status_code == 200, cb_res.text
    assert cb_res.json()["analysis_metadata"]["is_sensitive"] is True
    assert cb_res.json()["analysis_metadata"]["agent1_is_sensitive"] is True

    drafts = client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json()
    assert len(drafts) == 1
    assert drafts[0]["is_sensitive"] is True


def test_monotonic_sensitivity_agent1_false_agent2_true_and_both_false(
    client: TestClient, db_session: Session
) -> None:
    _seed_department_and_category(
        db_session,
        dept_code="CONF_D2",
        cat_code="CONF_C2",
        dept_confidential=True,
        cat_confidential=True,
    )
    _seed_department_and_category(
        db_session,
        dept_code="GEN_IT",
        cat_code="GEN_WIFI",
        dept_confidential=False,
        cat_confidential=False,
    )

    # Case A: Agent 1 False + Agent 2 True => Final True
    hdr1, conv1, msg1, _, ev1, tok1 = _setup_claimed_message(client, db_session, exec_id="exec-a1f-a2t")
    a1_f = {"event_id": ev1.id, "workflow_execution_id": "exec-a1f-a2t", "lease_token": tok1, "is_sensitive": False}
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv1}/messages/{msg1}/agent1-result",
            content=json.dumps(a1_f),
            headers=_n8n_headers(a1_f),
        ).status_code
        == 200
    )
    cb_t = {
        "message_id": msg1,
        "event_id": ev1.id,
        "workflow_execution_id": "exec-a1f-a2t",
        "lease_token": tok1,
        "processing_status": "COMPLETED",
        "assistant_reply": "Confidential draft ready.",
        "requires_human_intervention": True,
        "is_sensitive": True,
        "recommended_category_code": "CONF_C2",
        "recommended_department_code": "CONF_D2",
        "proposed_title": "Confidential Case",
        "proposed_description": "Sensitive details.",
    }
    res_t = client.post(
        f"/api/v1/internal/conversations/{conv1}/ai-callback",
        content=json.dumps(cb_t),
        headers=_n8n_headers(cb_t),
    )
    assert res_t.status_code == 200, res_t.text
    assert res_t.json()["analysis_metadata"]["is_sensitive"] is True
    assert client.get(f"/api/v1/conversations/{conv1}/drafts", headers=hdr1).json()[0]["is_sensitive"] is True

    # Case B: Both False => Final False
    hdr2, conv2, msg2, _, ev2, tok2 = _setup_claimed_message(client, db_session, exec_id="exec-both-f")
    a1_f2 = {"event_id": ev2.id, "workflow_execution_id": "exec-both-f", "lease_token": tok2, "is_sensitive": False}
    assert (
        client.post(
            f"/api/v1/internal/conversations/{conv2}/messages/{msg2}/agent1-result",
            content=json.dumps(a1_f2),
            headers=_n8n_headers(a1_f2),
        ).status_code
        == 200
    )
    cb_f = {
        "message_id": msg2,
        "event_id": ev2.id,
        "workflow_execution_id": "exec-both-f",
        "lease_token": tok2,
        "processing_status": "COMPLETED",
        "assistant_reply": "IT draft ready.",
        "requires_human_intervention": True,
        "is_sensitive": False,
        "recommended_category_code": "GEN_WIFI",
        "recommended_department_code": "GEN_IT",
        "proposed_title": "WiFi Issue",
        "proposed_description": "No WiFi in room.",
    }
    res_f = client.post(
        f"/api/v1/internal/conversations/{conv2}/ai-callback",
        content=json.dumps(cb_f),
        headers=_n8n_headers(cb_f),
    )
    assert res_f.status_code == 200, res_f.text
    assert res_f.json()["analysis_metadata"]["is_sensitive"] is False
    assert client.get(f"/api/v1/conversations/{conv2}/drafts", headers=hdr2).json()[0]["is_sensitive"] is False


def test_confidential_routing_rejects_invalid_or_non_confidential_mappings(
    client: TestClient, db_session: Session
) -> None:
    _seed_department_and_category(
        db_session,
        dept_code="CONF_INACTIVE_D",
        cat_code="CONF_INACTIVE_C",
        dept_confidential=True,
        cat_confidential=True,
        cat_active=False,
    )
    _seed_department_and_category(
        db_session,
        dept_code="CONF_OK_D",
        cat_code="NORM_CAT",
        dept_confidential=True,
        cat_confidential=False,
    )
    _seed_department_and_category(
        db_session,
        dept_code="NORM_DEPT",
        cat_code="CONF_CAT_BAD_DEPT",
        dept_confidential=False,
        cat_confidential=True,
    )
    _seed_department_and_category(
        db_session,
        dept_code="CONF_OTHER_D",
        cat_code="CONF_OTHER_C",
        dept_confidential=True,
        cat_confidential=True,
    )

    scenarios = [
        ("MISSING_CAT", None, None),
        ("INACTIVE_CAT", "CONF_INACTIVE_C", "CONF_INACTIVE_D"),
        ("NON_CONF_CAT", "NORM_CAT", "CONF_OK_D"),
        ("NON_CONF_DEPT", "CONF_CAT_BAD_DEPT", "NORM_DEPT"),
        ("MISMATCH_DEPT", "CONF_OTHER_C", "CONF_OK_D"),
    ]

    for idx, (label, cat_code, dept_code) in enumerate(scenarios):
        exec_id = f"exec-conf-fail-{idx}"
        hdr, conv_id, msg_id, _, ev, tok = _setup_claimed_message(client, db_session, exec_id=exec_id)
        cb_payload = {
            "message_id": msg_id,
            "event_id": ev.id,
            "workflow_execution_id": exec_id,
            "lease_token": tok,
            "processing_status": "COMPLETED",
            "assistant_reply": "Should be replaced by safe neutral fallback",
            "requires_human_intervention": True,
            "is_sensitive": True,
            "recommended_category_code": cat_code,
            "recommended_department_code": dept_code,
            "proposed_title": f"Sensitive {label}",
            "proposed_description": "Sensitive description",
        }
        res = client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(cb_payload),
            headers=_n8n_headers(cb_payload),
        )
        assert res.status_code == 200, f"{label}: {res.text}"
        body = res.json()
        assert body["analysis_metadata"]["answer_status"] == "CONFIDENTIAL_ROUTE_UNAVAILABLE"
        assert body["analysis_metadata"]["requires_human_intervention"] is False
        assert "confidential_routing_error" in body["analysis_metadata"]
        assert "confidential grievance office" in body["content"].lower()
        assert client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json() == []


# ---------------------------------------------------------------------------
# 3. Citation Provenance & Signed Retrieval Receipt
# ---------------------------------------------------------------------------


def test_citation_provenance_valid_receipt_and_authoritative_override(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    hdr, conv_id, msg_id, _, ev, tok = _setup_claimed_message(client, db_session, exec_id="exec-cit-ok")

    settings = get_settings()
    now = datetime.now(timezone.utc)
    receipt = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": conv_id,
            "message_id": msg_id,
            "event_id": ev.id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=300)).timestamp()),
            "hits": [
                {
                    "chunk_id": chunk.id,
                    "document_id": doc.id,
                    "document_title": doc.title,
                    "source_uri": doc.source_uri,
                    "version": doc.version,
                    "chunk_index": chunk.chunk_index,
                    "similarity_score": 0.912345,
                }
            ],
        },
        settings.n8n_webhook_secret,
    )

    cb_payload = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-cit-ok",
        "lease_token": tok,
        "processing_status": "COMPLETED",
        "assistant_reply": "Quiet hours begin at 10:00 PM.",
        "retrieval_receipt": receipt,
        "source_references": [
            {
                "chunk_id": chunk.id,
                "document_id": doc.id,
                "title": "MODEL FABRICATED TITLE",
                "chunk_index": 99,
                "source_uri": "https://evil.example/fake.pdf",
                "version": 999,
                "similarity_score": 0.999999,
                "excerpt": "quiet hours begin at 10:00 PM",
            }
        ],
        "answer_status": "ANSWERED",
        "can_answer": True,
        "evidence_sufficiency": "SUFFICIENT",
        "evidence_confidence": 0.92,
        "evidence_conflict_detected": False,
        "proposed_priority": "LOW",
    }
    res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(cb_payload),
        headers=_n8n_headers(cb_payload),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    ref = body["source_references"][0]
    # Authoritative metadata from receipt/DB must override model-supplied values
    assert ref["title"] == "Hostel Policy Handbook"
    assert ref["chunk_index"] == 0
    assert ref["source_uri"] == "https://campus.edu/docs/hostel-policy.pdf"
    assert ref["version"] == 2
    assert ref["similarity_score"] == 0.912345
    assert body["analysis_metadata"]["answer_status"] == "ANSWERED"
    assert body["analysis_metadata"]["proposed_priority"] == "LOW"

    # Public messages endpoint must NOT expose internal analysis_metadata
    pub_msgs = client.get(f"/api/v1/conversations/{conv_id}/messages", headers=hdr).json()
    assistant_pub = [m for m in pub_msgs if m["sender_type"] == "ASSISTANT"][0]
    assert "analysis_metadata" not in assistant_pub


def test_citation_provenance_rejects_tampered_expired_mismatched_unapproved_and_fabricated(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    draft_doc, draft_chunk = _seed_approved_chunk(
        db_session, approval_status=DocumentApprovalStatus.DRAFT, content="Draft policy text."
    )
    settings = get_settings()

    def _make_receipt(conv_id: str, msg_id: str, ev_id: str, hits: list[dict], exp_offset: int = 300) -> str:
        now = datetime.now(timezone.utc)
        return sign_retrieval_receipt(
            {
                "v": 1,
                "conversation_id": conv_id,
                "message_id": msg_id,
                "event_id": ev_id,
                "iat": int(now.timestamp()) - 60,
                "exp": int((now + timedelta(seconds=exp_offset)).timestamp()),
                "hits": hits,
            },
            settings.n8n_webhook_secret,
        )

    hit_ok = {
        "chunk_id": chunk.id,
        "document_id": doc.id,
        "document_title": doc.title,
        "source_uri": doc.source_uri,
        "version": doc.version,
        "chunk_index": chunk.chunk_index,
        "similarity_score": 0.88,
    }

    # 1. Invalid signature
    _, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-cit-1")
    r_bad_sig = _make_receipt(c1, m1, e1.id, [hit_ok])[:-4] + "AAAA"
    res1 = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps({
            "message_id": m1, "event_id": e1.id, "workflow_execution_id": "exec-cit-1",
            "lease_token": t1, "processing_status": "COMPLETED", "assistant_reply": "ok",
            "retrieval_receipt": r_bad_sig,
            "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
        }),
        headers=_n8n_headers({
            "message_id": m1, "event_id": e1.id, "workflow_execution_id": "exec-cit-1",
            "lease_token": t1, "processing_status": "COMPLETED", "assistant_reply": "ok",
            "retrieval_receipt": r_bad_sig,
            "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
        }),
    )
    assert res1.status_code == 422

    # 2. Expired receipt
    _, c2, m2, _, e2, t2 = _setup_claimed_message(client, db_session, exec_id="exec-cit-2")
    r_exp = _make_receipt(c2, m2, e2.id, [hit_ok], exp_offset=-10)
    p2 = {
        "message_id": m2, "event_id": e2.id, "workflow_execution_id": "exec-cit-2",
        "lease_token": t2, "processing_status": "COMPLETED", "assistant_reply": "ok",
        "retrieval_receipt": r_exp,
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    assert client.post(f"/api/v1/internal/conversations/{c2}/ai-callback", content=json.dumps(p2), headers=_n8n_headers(p2)).status_code == 422

    # 3. Wrong event/message binding
    _, c3, m3, _, e3, t3 = _setup_claimed_message(client, db_session, exec_id="exec-cit-3")
    r_wrong_bind = _make_receipt(c3, m1, e1.id, [hit_ok])
    p3 = {
        "message_id": m3, "event_id": e3.id, "workflow_execution_id": "exec-cit-3",
        "lease_token": t3, "processing_status": "COMPLETED", "assistant_reply": "ok",
        "retrieval_receipt": r_wrong_bind,
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    assert client.post(f"/api/v1/internal/conversations/{c3}/ai-callback", content=json.dumps(p3), headers=_n8n_headers(p3)).status_code == 422

    # 4. Citation not present in receipt
    _, c4, m4, _, e4, t4 = _setup_claimed_message(client, db_session, exec_id="exec-cit-4")
    r_empty = _make_receipt(c4, m4, e4.id, [])
    p4 = {
        "message_id": m4, "event_id": e4.id, "workflow_execution_id": "exec-cit-4",
        "lease_token": t4, "processing_status": "COMPLETED", "assistant_reply": "ok",
        "retrieval_receipt": r_empty,
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    assert client.post(f"/api/v1/internal/conversations/{c4}/ai-callback", content=json.dumps(p4), headers=_n8n_headers(p4)).status_code == 422

    # 5. Chunk/document mismatch
    _, c5, m5, _, e5, t5 = _setup_claimed_message(client, db_session, exec_id="exec-cit-5")
    r_mismatch = _make_receipt(c5, m5, e5.id, [{**hit_ok, "document_id": draft_doc.id}])
    p5 = {
        "message_id": m5, "event_id": e5.id, "workflow_execution_id": "exec-cit-5",
        "lease_token": t5, "processing_status": "COMPLETED", "assistant_reply": "ok",
        "retrieval_receipt": r_mismatch,
        "source_references": [{"chunk_id": chunk.id, "document_id": draft_doc.id}],
    }
    assert client.post(f"/api/v1/internal/conversations/{c5}/ai-callback", content=json.dumps(p5), headers=_n8n_headers(p5)).status_code == 422

    # 6. Unapproved document
    _, c6, m6, _, e6, t6 = _setup_claimed_message(client, db_session, exec_id="exec-cit-6")
    r_draft = _make_receipt(c6, m6, e6.id, [{**hit_ok, "chunk_id": draft_chunk.id, "document_id": draft_doc.id}])
    p6 = {
        "message_id": m6, "event_id": e6.id, "workflow_execution_id": "exec-cit-6",
        "lease_token": t6, "processing_status": "COMPLETED", "assistant_reply": "ok",
        "retrieval_receipt": r_draft,
        "source_references": [{"chunk_id": draft_chunk.id, "document_id": draft_doc.id}],
    }
    assert client.post(f"/api/v1/internal/conversations/{c6}/ai-callback", content=json.dumps(p6), headers=_n8n_headers(p6)).status_code == 422

    # 7. Fabricated excerpt
    _, c7, m7, _, e7, t7 = _setup_claimed_message(client, db_session, exec_id="exec-cit-7")
    r_ok7 = _make_receipt(c7, m7, e7.id, [hit_ok])
    p7 = {
        "message_id": m7, "event_id": e7.id, "workflow_execution_id": "exec-cit-7",
        "lease_token": t7, "processing_status": "COMPLETED", "assistant_reply": "ok",
        "retrieval_receipt": r_ok7,
        "source_references": [{
            "chunk_id": chunk.id, "document_id": doc.id,
            "excerpt": "Completely fabricated quote not in chunk"
        }],
    }
    assert client.post(f"/api/v1/internal/conversations/{c7}/ai-callback", content=json.dumps(p7), headers=_n8n_headers(p7)).status_code == 422


# ---------------------------------------------------------------------------
# 4. Existing Fenced FAILED Callback Regression
# ---------------------------------------------------------------------------


def test_existing_fenced_failed_callback_regression(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, _, ev, tok = _setup_claimed_message(client, db_session, exec_id="exec-fail-reg")

    fail_payload = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-fail-reg",
        "lease_token": tok,
        "processing_status": "FAILED",
        "error_message": "RAG infrastructure unavailable after retries",
    }
    res1 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(fail_payload),
        headers=_n8n_headers(fail_payload),
    )
    assert res1.status_code == 200, res1.text
    assert res1.json()["processing_status"] == ProcessingStatus.FAILED.value

    # Idempotent replay with same lease
    res2 = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(fail_payload),
        headers=_n8n_headers(fail_payload),
    )
    assert res2.status_code == 200, res2.text


# ---------------------------------------------------------------------------
# 5. Phase 5.2A Security Hardening Regression Tests
# ---------------------------------------------------------------------------


def test_citation_rejects_missing_chunk_id_and_missing_receipt(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    settings = get_settings()
    _, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-miss-1")

    now = datetime.now(timezone.utc)
    receipt = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": c1,
            "message_id": m1,
            "event_id": e1.id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=300)).timestamp()),
            "hits": [{"chunk_id": chunk.id, "document_id": doc.id}],
        },
        settings.n8n_webhook_secret,
    )

    # 1. Missing chunk_id when receipt is present
    p_no_chunk = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-miss-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "retrieval_receipt": receipt,
        "source_references": [{"document_id": doc.id}],
    }
    r1 = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps(p_no_chunk),
        headers=_n8n_headers(p_no_chunk),
    )
    assert r1.status_code == 422

    # 2. Missing receipt with non-empty source_references
    p_no_receipt = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-miss-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    r2 = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps(p_no_receipt),
        headers=_n8n_headers(p_no_receipt),
    )
    assert r2.status_code == 422


def test_receipt_reuse_across_different_event_ids_rejected(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    settings = get_settings()
    _, c1, m1, _, e1, _ = _setup_claimed_message(client, db_session, exec_id="exec-ev-1")
    _, c2, m2, _, e2, t2 = _setup_claimed_message(client, db_session, exec_id="exec-ev-2")

    now = datetime.now(timezone.utc)
    receipt_for_e1 = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": c2,
            "message_id": m2,
            "event_id": e1.id,  # Different event_id
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=300)).timestamp()),
            "hits": [{"chunk_id": chunk.id, "document_id": doc.id}],
        },
        settings.n8n_webhook_secret,
    )
    payload = {
        "message_id": m2,
        "event_id": e2.id,
        "workflow_execution_id": "exec-ev-2",
        "lease_token": t2,
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "retrieval_receipt": receipt_for_e1,
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    res = client.post(
        f"/api/v1/internal/conversations/{c2}/ai-callback",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res.status_code == 422


def test_future_issued_and_malformed_receipts_rejected(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    settings = get_settings()
    _, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-fut-1")

    now = datetime.now(timezone.utc)
    future_receipt = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": c1,
            "message_id": m1,
            "event_id": e1.id,
            "iat": int((now + timedelta(seconds=300)).timestamp()),
            "exp": int((now + timedelta(seconds=600)).timestamp()),
            "hits": [{"chunk_id": chunk.id, "document_id": doc.id}],
        },
        settings.n8n_webhook_secret,
    )
    for bad_receipt in [future_receipt, "not-a-two-part-receipt", "abc.def.ghi", "!!!.???"]:
        payload = {
            "message_id": m1,
            "event_id": e1.id,
            "workflow_execution_id": "exec-fut-1",
            "lease_token": t1,
            "processing_status": "COMPLETED",
            "assistant_reply": "ok",
            "retrieval_receipt": bad_receipt,
            "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
        }
        res = client.post(
            f"/api/v1/internal/conversations/{c1}/ai-callback",
            content=json.dumps(payload),
            headers=_n8n_headers(payload),
        )
        assert res.status_code == 422


def test_oversized_receipt_excessive_hits_and_excessive_citations_rejected(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    settings = get_settings()
    _, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-bnd-1")

    # 1. Oversized receipt (> 16384 chars) -> rejected by Pydantic
    p_oversized = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-bnd-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "retrieval_receipt": "a" * 16385,
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{c1}/ai-callback",
            content=json.dumps(p_oversized),
            headers=_n8n_headers(p_oversized),
        ).status_code
        == 422
    )

    # 2. Excessive receipt hits (> 20)
    now = datetime.now(timezone.utc)
    many_hits = [{"chunk_id": f"c-{i}", "document_id": doc.id} for i in range(21)]
    r_many_hits = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": c1,
            "message_id": m1,
            "event_id": e1.id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=300)).timestamp()),
            "hits": many_hits,
        },
        settings.n8n_webhook_secret,
    )
    p_many_hits = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-bnd-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "retrieval_receipt": r_many_hits,
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{c1}/ai-callback",
            content=json.dumps(p_many_hits),
            headers=_n8n_headers(p_many_hits),
        ).status_code
        == 422
    )

    # 3. Excessive citation count (> 20)
    p_many_refs = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-bnd-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "retrieval_receipt": "valid.sig",
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id} for _ in range(21)],
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{c1}/ai-callback",
            content=json.dumps(p_many_refs),
            headers=_n8n_headers(p_many_refs),
        ).status_code
        == 422
    )


def test_citation_validation_failure_leaves_no_partial_db_changes(
    client: TestClient, db_session: Session
) -> None:
    _seed_department_and_category(
        db_session,
        dept_code="IT_PARTIAL",
        cat_code="WIFI_PARTIAL",
        dept_confidential=False,
        cat_confidential=False,
    )
    doc, chunk = _seed_approved_chunk(db_session)
    hdr, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-atom-1")

    payload = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-atom-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "Should not be persisted",
        "needs_clarification": True,
        "clarification_questions": ["Which building?"],
        "requires_human_intervention": True,
        "recommended_category_code": "WIFI_PARTIAL",
        "recommended_department_code": "IT_PARTIAL",
        "proposed_title": "Should not be created",
        "proposed_description": "Should not be created",
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
        # Missing retrieval_receipt -> 422 before any DB writes
    }
    res = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res.status_code == 422

    db_session.expire_all()
    msg = db_session.get(AIMessage, m1)
    assert msg is not None
    assert msg.processing_status == ProcessingStatus.PROCESSING
    msgs = client.get(f"/api/v1/conversations/{c1}/messages", headers=hdr).json()
    assert len(msgs) == 1  # Only the original USER message
    assert client.get(f"/api/v1/conversations/{c1}/drafts", headers=hdr).json() == []


def test_sensitive_without_human_intervention_creates_no_draft_and_persists_sensitivity(
    client: TestClient, db_session: Session
) -> None:
    hdr, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-sens-no-esc")

    payload = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-sens-no-esc",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "Here is confidential support contact information.",
        "requires_human_intervention": False,
        "is_sensitive": True,
        "answer_status": "ANSWERED",
    }
    res = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res.status_code == 200, res.text
    assert res.json()["analysis_metadata"]["is_sensitive"] is True
    assert res.json()["analysis_metadata"]["requires_human_intervention"] is False
    assert client.get(f"/api/v1/conversations/{c1}/drafts", headers=hdr).json() == []


def test_expired_agent1_lease_rejects_persistence(
    client: TestClient, db_session: Session
) -> None:
    _, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-a1-exp")
    msg = db_session.get(AIMessage, m1)
    assert msg is not None
    msg.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()

    payload = {
        "event_id": e1.id,
        "workflow_execution_id": "exec-a1-exp",
        "lease_token": t1,
        "is_sensitive": True,
    }
    res = client.post(
        f"/api/v1/internal/conversations/{c1}/messages/{m1}/agent1-result",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res.status_code == 409


def test_confidential_category_elevates_effective_sensitivity_consistently(
    client: TestClient, db_session: Session
) -> None:
    _seed_department_and_category(
        db_session,
        dept_code="CONF_ELEV_D",
        cat_code="CONF_ELEV_C",
        dept_confidential=True,
        cat_confidential=True,
    )
    hdr, c1, m1, _, e1, t1 = _setup_claimed_message(client, db_session, exec_id="exec-elev-1")

    payload = {
        "message_id": m1,
        "event_id": e1.id,
        "workflow_execution_id": "exec-elev-1",
        "lease_token": t1,
        "processing_status": "COMPLETED",
        "assistant_reply": "Confidential draft created.",
        "requires_human_intervention": True,
        "is_sensitive": False,  # Category itself requires confidential handling
        "recommended_category_code": "CONF_ELEV_C",
        "recommended_department_code": "CONF_ELEV_D",
        "proposed_title": "Elevated Case",
        "proposed_description": "Case description",
    }
    res = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps(payload),
        headers=_n8n_headers(payload),
    )
    assert res.status_code == 200, res.text
    assert res.json()["analysis_metadata"]["is_sensitive"] is True
    drafts = client.get(f"/api/v1/conversations/{c1}/drafts", headers=hdr).json()
    assert len(drafts) == 1
    assert drafts[0]["is_sensitive"] is True


def test_legacy_citation_behavior_restricted_to_tokenless_non_chunk_refs(
    client: TestClient, db_session: Session
) -> None:
    doc, chunk = _seed_approved_chunk(db_session)
    _, c1, m1, _, _, _ = _setup_claimed_message(client, db_session, exec_id="exec-leg-1")
    msg = db_session.get(AIMessage, m1)
    assert msg is not None
    # Convert to legacy pre-migration message state
    msg.requires_claim_lease = False
    msg.lease_token = None
    msg.lease_expires_at = None
    db_session.commit()

    # 1. Legacy message with chunk_id but no receipt must still fail closed
    p_chunk_no_receipt = {
        "message_id": m1,
        "workflow_execution_id": "exec-leg-1",
        "processing_status": "COMPLETED",
        "assistant_reply": "ok",
        "source_references": [{"chunk_id": chunk.id, "document_id": doc.id}],
    }
    assert (
        client.post(
            f"/api/v1/internal/conversations/{c1}/ai-callback",
            content=json.dumps(p_chunk_no_receipt),
            headers=_n8n_headers(p_chunk_no_receipt),
        ).status_code
        == 422
    )

    # 2. Legacy message without chunk_id or receipt succeeds and strips model-supplied scores/versions
    p_legacy_ok = {
        "message_id": m1,
        "workflow_execution_id": "exec-leg-1",
        "processing_status": "COMPLETED",
        "assistant_reply": "Legacy reply",
        "source_references": [
            {
                "document_id": "legacy-doc-1",
                "title": "Legacy Policy",
                "chunk_index": 0,
                "similarity_score": 0.99,
                "version": 5,
            }
        ],
    }
    res_ok = client.post(
        f"/api/v1/internal/conversations/{c1}/ai-callback",
        content=json.dumps(p_legacy_ok),
        headers=_n8n_headers(p_legacy_ok),
    )
    assert res_ok.status_code == 200, res_ok.text
    ref = res_ok.json()["source_references"][0]
    assert ref["document_id"] == "legacy-doc-1"
    assert "similarity_score" not in ref
    assert "version" not in ref
