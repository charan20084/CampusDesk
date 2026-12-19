from __future__ import annotations

import json
import time
from fastapi.testclient import TestClient

from app.core.config import get_settings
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


def test_auth_roles_and_inactive_user(client: TestClient, admin_user: User) -> None:
    # Public registration succeeds for STUDENT
    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": "student1@campus.edu",
            "university_id": "STU001",
            "full_name": "Student One",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    assert r.status_code == 201, r.text
    student_id = r.json()["id"]

    # Public registration blocks ADMIN/STAFF
    r_forbidden = client.post(
        "/api/v1/auth/register",
        json={
            "email": "hacker@campus.edu",
            "full_name": "Hacker",
            "password": "Password123!",
            "role": "ADMIN",
        },
    )
    assert r_forbidden.status_code == 403

    # Admin can deactivate user and block login
    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
    r_deact = client.patch(
        f"/api/v1/users/{student_id}/status",
        json={"is_active": False},
        headers=admin_hdr,
    )
    assert r_deact.status_code == 200
    assert r_deact.json()["is_active"] is False

    r_login = client.post(
        "/api/v1/auth/login",
        json={"email": "student1@campus.edu", "password": "Password123!"},
    )
    assert r_login.status_code == 403


def test_ai_async_202_idempotent_callback_and_ticket_confirmation(
    client: TestClient, admin_user: User, db_session: Session
) -> None:
    from app.core.outbox.models import OutboxEvent, OutboxStatus
    from app.modules.ai_conversations.models import AIMessage

    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")

    # Setup department & category
    dept = client.post(
        "/api/v1/departments",
        json={"code": "IT", "name": "IT Support"},
        headers=admin_hdr,
    ).json()
    cat = client.post(
        "/api/v1/categories",
        json={"code": "WIFI", "name": "Wi-Fi Issue", "department_id": dept["id"]},
        headers=admin_hdr,
    ).json()

    # Register student and start AI conversation
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "stu_ai@campus.edu",
            "full_name": "AI Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    stu_hdr = auth_header(client, "stu_ai@campus.edu", "Password123!")
    conv = client.post("/api/v1/conversations", json={"title": "Wi-Fi down"}, headers=stu_hdr).json()

    # Send message -> 202 Accepted
    q_resp = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        json={"content": "Hostel Wi-Fi is down in Block B"},
        headers=stu_hdr,
    )
    assert q_resp.status_code == 202, q_resp.text
    msg_id = q_resp.json()["message_id"]
    assert q_resp.json()["processing_status"] in ("PENDING", "PROCESSING")

    # No ticket exists yet before callback & confirmation
    assert client.get("/api/v1/tickets", headers=stu_hdr).json() == []

    # Simulate outbox dispatch + claim before callback
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    ev = db_session.get(OutboxEvent, msg.current_outbox_event_id)
    assert ev is not None
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()
    claim_req = {"event_id": ev.id, "workflow_execution_id": "exec-101"}
    claim_res = client.post(
        f"/api/v1/internal/conversations/{conv['id']}/messages/{msg_id}/claim",
        content=json.dumps(claim_req),
        headers=_n8n_headers(claim_req),
    )
    assert claim_res.status_code == 200
    lease_token = claim_res.json()["lease_token"]

    # n8n callback delivers AI analysis + human intervention recommendation
    cb_payload = {
        "message_id": msg_id,
        "event_id": ev.id,
        "workflow_execution_id": "exec-101",
        "lease_token": lease_token,
        "processing_status": "COMPLETED",
        "assistant_reply": "This requires IT Support intervention. Would you like to create a ticket?",
        "source_references": [{"document_id": "doc-1", "title": "IT Policy", "chunk_index": 0}],
        "intent": "NETWORK_OUTAGE",
        "requires_human_intervention": True,
        "is_sensitive": False,
        "recommended_category_code": "WIFI",
        "recommended_department_code": "IT",
        "proposed_title": "Hostel Block B Wi-Fi Outage",
        "proposed_description": "Wi-Fi has been unreachable in Block B.",
    }
    raw_cb = json.dumps(cb_payload)
    cb1 = client.post(
        f"/api/v1/internal/conversations/{conv['id']}/ai-callback",
        content=raw_cb,
        headers=_n8n_headers(cb_payload),
    )
    assert cb1.status_code == 200, cb1.text

    # Duplicate callback retry must be idempotent
    cb2 = client.post(
        f"/api/v1/internal/conversations/{conv['id']}/ai-callback",
        content=raw_cb,
        headers=_n8n_headers(cb_payload),
    )
    assert cb2.status_code == 200
    messages = client.get(f"/api/v1/conversations/{conv['id']}/messages", headers=stu_hdr).json()
    assert len(messages) == 2  # 1 user + 1 assistant, no duplicates

    drafts = client.get(f"/api/v1/conversations/{conv['id']}/drafts", headers=stu_hdr).json()
    assert len(drafts) == 1
    draft_id = drafts[0]["id"]
    assert drafts[0]["status"] == "PENDING_CONFIRMATION"

    # Still no ticket until user explicitly confirms
    assert client.get("/api/v1/tickets", headers=stu_hdr).json() == []

    # User confirms draft -> ticket created
    conf = client.post(
        f"/api/v1/conversations/{conv['id']}/drafts/{draft_id}/confirm",
        json={"priority": "HIGH"},
        headers=stu_hdr,
    )
    assert conf.status_code == 200, conf.text
    assert conf.json()["status"] == "CONFIRMED"
    assert conf.json()["confirmed_ticket_id"] is not None

    tickets = client.get("/api/v1/tickets", headers=stu_hdr).json()
    assert len(tickets) == 1
    assert tickets[0]["source_conversation_id"] == conv["id"]
    assert tickets[0]["category_id"] == cat["id"]


def test_atomic_claim_visibility_sensitive_grievance_and_reporting(
    client: TestClient, admin_user: User
) -> None:
    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")

    # Setup department, normal category, sensitive category
    dept = client.post("/api/v1/departments", json={"code": "HOSTEL", "name": "Hostel"}, headers=admin_hdr).json()
    normal_cat = client.post(
        "/api/v1/categories",
        json={"code": "MAINT", "name": "Maintenance", "department_id": dept["id"]},
        headers=admin_hdr,
    ).json()
    sensitive_cat = client.post(
        "/api/v1/categories",
        json={
            "code": "HARASS",
            "name": "Harassment",
            "department_id": dept["id"],
            "requires_confidential_handling": True,
        },
        headers=admin_hdr,
    ).json()

    # Create 2 staff users (staff1 normal, staff2 sensitive-cleared) + 1 student
    staff1 = client.post(
        "/api/v1/users",
        json={"email": "staff1@campus.edu", "full_name": "Staff 1", "password": "Password123!", "role": "STAFF"},
        headers=admin_hdr,
    ).json()
    staff2 = client.post(
        "/api/v1/users",
        json={"email": "staff2@campus.edu", "full_name": "Staff 2", "password": "Password123!", "role": "STAFF"},
        headers=admin_hdr,
    ).json()
    student = client.post(
        "/api/v1/auth/register",
        json={"email": "stu_t@campus.edu", "full_name": "Student T", "password": "Password123!", "role": "STUDENT"},
    ).json()

    client.post(
        "/api/v1/staff/assignments",
        json={"user_id": staff1["id"], "department_id": dept["id"], "can_handle_sensitive": False},
        headers=admin_hdr,
    )
    client.post(
        "/api/v1/staff/assignments",
        json={"user_id": staff2["id"], "department_id": dept["id"], "can_handle_sensitive": True},
        headers=admin_hdr,
    )

    stu_hdr = auth_header(client, "stu_t@campus.edu", "Password123!")
    s1_hdr = auth_header(client, "staff1@campus.edu", "Password123!")
    s2_hdr = auth_header(client, "staff2@campus.edu", "Password123!")

    # Admin creates ticket on behalf of student (idempotent)
    t1 = client.post(
        "/api/v1/tickets",
        json={
            "title": "Broken Fan",
            "description": "Ceiling fan in room 101 is not working",
            "category_id": normal_cat["id"],
            "requester_id": student["id"],
            "idempotency_key": "idem-fan-1",
        },
        headers=admin_hdr,
    ).json()
    t1_dup = client.post(
        "/api/v1/tickets",
        json={
            "title": "Broken Fan",
            "description": "Ceiling fan in room 101 is not working",
            "category_id": normal_cat["id"],
            "requester_id": student["id"],
            "idempotency_key": "idem-fan-1",
        },
        headers=admin_hdr,
    ).json()
    assert t1["id"] == t1_dup["id"]
    assert t1["requester_id"] == student["id"]
    assert t1["created_by"] == admin_user.id

    # Atomic claim: staff1 claims, staff2 gets 409 Conflict
    c1 = client.post(f"/api/v1/tickets/{t1['id']}/claim", headers=s1_hdr)
    assert c1.status_code == 200
    assert c1.json()["status"] == "ASSIGNED"
    c2 = client.post(f"/api/v1/tickets/{t1['id']}/claim", headers=s2_hdr)
    assert c2.status_code == 409

    # Internal note hidden from student
    client.post(
        f"/api/v1/tickets/{t1['id']}/messages",
        json={"body": "Internal staff note", "is_internal_note": True},
        headers=s1_hdr,
    )
    client.post(
        f"/api/v1/tickets/{t1['id']}/messages",
        json={"body": "Technician dispatched", "is_internal_note": False},
        headers=s1_hdr,
    )
    stu_msgs = client.get(f"/api/v1/tickets/{t1['id']}/messages", headers=stu_hdr).json()
    assert len(stu_msgs) == 1
    assert stu_msgs[0]["body"] == "Technician dispatched"

    # Sensitive grievance hidden from staff1, visible to staff2
    t_sens = client.post(
        "/api/v1/tickets",
        json={
            "title": "Confidential Harassment Report",
            "description": "Private details here",
            "category_id": sensitive_cat["id"],
        },
        headers=stu_hdr,
    ).json()
    assert t_sens["is_sensitive"] is True
    assert client.get(f"/api/v1/tickets/{t_sens['id']}", headers=s1_hdr).status_code == 403
    assert client.get(f"/api/v1/tickets/{t_sens['id']}", headers=s2_hdr).status_code == 200

    # Daily unresolved report redacts sensitive title
    settings = get_settings()
    rep = client.get(
        "/api/v1/internal/reports/daily-unresolved",
        headers={"X-Service-Token": settings.n8n_service_token},
    )
    assert rep.status_code == 200
    titles = {item["ticket_id"]: item["title"] for item in rep.json()["items"]}
    assert titles[t_sens["id"]] == "[Confidential Grievance]"


def test_knowledge_approval_and_ingestion_callback(client: TestClient, admin_user: User) -> None:
    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
    doc = client.post(
        "/api/v1/knowledge/documents",
        json={"title": "Student Handbook 2026", "document_type": "HANDBOOK", "source_uri": "s3://docs/handbook.pdf"},
        headers=admin_hdr,
    ).json()
    assert doc["approval_status"] == "DRAFT"

    approved = client.post(f"/api/v1/knowledge/documents/{doc['id']}/approve", headers=admin_hdr).json()
    assert approved["approval_status"] == "APPROVED"
    assert approved["ingestion_status"] == "PENDING"

    cb = {
        "ingestion_status": "INDEXED",
        "chunks": [{"chunk_index": 0, "content": "Library hours are 8 AM to 10 PM.", "embedding": [0.1, 0.2]}],
    }
    res = client.patch(
        f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
        content=json.dumps(cb),
        headers=_n8n_headers(cb),
    )
    assert res.status_code == 200, res.text
    assert res.json()["ingestion_status"] == "INDEXED"
