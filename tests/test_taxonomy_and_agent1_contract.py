from __future__ import annotations

import json
import math
import time

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import sign_n8n_payload
from app.modules.ai_conversations.schemas import AICallbackRequest
from app.modules.auth.models import User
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


def test_internal_taxonomy_auth_and_active_filtering(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    settings = get_settings()
    admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")

    # Auth checks: missing token or Admin JWT -> 401
    assert client.get("/api/v1/internal/departments/taxonomy").status_code == 401
    assert client.get("/api/v1/internal/departments/taxonomy", headers=admin_hdr).status_code == 401

    # Seed active and inactive departments/categories
    d_it = Department(code="IT", name="IT Support", description="Campus IT", is_confidential_handler=False, is_active=True)
    d_grv = Department(code="GRIEVANCE", name="Grievance Cell", description="Confidential", is_confidential_handler=True, is_active=True)
    d_old = Department(code="LEGACY", name="Legacy Dept", description="Retired", is_confidential_handler=False, is_active=False)
    db_session.add_all([d_it, d_grv, d_old])
    db_session.flush()

    c_wifi = TicketCategory(code="WIFI", name="Wi-Fi", department_id=d_it.id, default_priority="HIGH", is_active=True)
    c_vpn = TicketCategory(code="VPN", name="VPN", department_id=d_it.id, default_priority="LOW", is_active=True)
    c_old_cat = TicketCategory(code="OLD_IT", name="Old IT", department_id=d_it.id, is_active=False)
    c_harass = TicketCategory(
        code="HARASSMENT",
        name="Harassment",
        department_id=d_grv.id,
        default_priority="URGENT",
        requires_confidential_handling=True,
        is_active=True,
    )
    # Active category under an INACTIVE parent department -> must NOT leak
    c_orphan = TicketCategory(code="ORPHAN", name="Orphan Cat", department_id=d_old.id, is_active=True)
    db_session.add_all([c_wifi, c_vpn, c_old_cat, c_harass, c_orphan])
    db_session.commit()

    resp = client.get(
        "/api/v1/internal/departments/taxonomy",
        headers={"X-Service-Token": settings.n8n_service_token},
    )
    assert resp.status_code == 200
    data = resp.json()

    # Backend-controlled primary request types present
    rt_codes = [rt["code"] for rt in data["primary_request_types"]]
    assert rt_codes == [
        "INFORMATIONAL_QUERY",
        "SERVICE_REQUEST",
        "COMPLAINT",
        "SENSITIVE_GRIEVANCE",
        "UNCLEAR",
    ]

    # Deterministic ordering & active-only filtering
    dept_codes = [d["code"] for d in data["departments"]]
    assert dept_codes == ["GRIEVANCE", "IT"]

    it_dept = data["departments"][1]
    assert it_dept["description"] == "Campus IT"
    assert it_dept["is_confidential_handler"] is False
    assert "created_at" not in it_dept
    assert [c["code"] for c in it_dept["categories"]] == ["VPN", "WIFI"]
    assert it_dept["categories"][1]["default_priority"] == "HIGH"

    grv_dept = data["departments"][0]
    assert grv_dept["is_confidential_handler"] is True
    assert grv_dept["categories"][0]["requires_confidential_handling"] is True


def test_agent1_callback_validation_and_persistence(client: TestClient, db_session: Session) -> None:
    settings = get_settings()
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "agent1_stu@campus.edu",
            "full_name": "Agent1 Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    stu_hdr = auth_header(client, "agent1_stu@campus.edu", "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Agent 1 Test"}, headers=stu_hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Wi-Fi in Block C room 202 is down"},
        headers=stu_hdr,
    ).json()["message_id"]

    # Reject invalid confidence, invalid primary_request_type, and disallowed extracted_fields
    bad_callbacks = [
        {"message_id": msg_id, "workflow_execution_id": "e1", "processing_status": "COMPLETED", "intent_confidence": 1.5},
        {"message_id": msg_id, "workflow_execution_id": "e2", "processing_status": "COMPLETED", "intent_confidence": -0.1},
        {"message_id": msg_id, "workflow_execution_id": "e3", "processing_status": "COMPLETED", "primary_request_type": "HACK_ADMIN"},
        {"message_id": msg_id, "workflow_execution_id": "e4", "processing_status": "COMPLETED", "extracted_fields": {"role": "ADMIN"}},
        {"message_id": msg_id, "workflow_execution_id": "e5", "processing_status": "COMPLETED", "extracted_fields": {"chain_of_thought": "secret"}},
        {"message_id": msg_id, "workflow_execution_id": "e6", "processing_status": "COMPLETED", "extracted_fields": {"note": "x" * 301}},
    ]
    for bad in bad_callbacks:
        r = client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(bad),
            headers=_n8n_headers(bad),
        )
        assert r.status_code == 422, f"Expected 422 for {bad}, got {r.status_code}"

    # Valid Agent 1 callback persists semantic intent, primary_request_type, confidence, and extracted_fields
    lease = _claim_for_callback(client, db_session, conv_id, msg_id, "e-good-1")
    good = {
        "message_id": msg_id,
        **lease,
        "processing_status": "COMPLETED",
        "assistant_reply": "I understand you are reporting a Wi-Fi outage in Block C Room 202.",
        "intent": "NETWORK_OUTAGE",
        "primary_request_type": "COMPLAINT",
        "intent_confidence": 0.92,
        "extracted_fields": {"building": "Block C", "room": "202", "tags": ["wifi", "outage"]},
    }
    res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(good),
        headers=_n8n_headers(good),
    )
    assert res.status_code == 200
    meta = res.json()["analysis_metadata"]
    assert meta["intent"] == "NETWORK_OUTAGE"
    assert meta["primary_request_type"] == "COMPLAINT"
    assert meta["intent_confidence"] == 0.92
    assert meta["extracted_fields"] == {"building": "Block C", "room": "202", "tags": ["wifi", "outage"]}

    # Verify persisted in context endpoint too
    ctx = client.get(
        f"/api/v1/internal/conversations/{conv_id}/context",
        headers={"X-Service-Token": settings.n8n_service_token},
    )
    assert ctx.status_code == 200
    assert ctx.json()["messages"][1]["analysis_metadata"]["primary_request_type"] == "COMPLAINT"

    # Public message endpoint must not expose internal metadata or workflow_execution_id
    public_msgs = client.get(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=stu_hdr,
    )
    assert public_msgs.status_code == 200
    items = public_msgs.json()
    assert len(items) == 2
    for item in items:
        assert "analysis_metadata" not in item
        assert "workflow_execution_id" not in item


def test_extracted_fields_security_and_bounds(client: TestClient, db_session: Session) -> None:
    settings = get_settings()
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "extracted_sec@campus.edu",
            "full_name": "Security Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    stu_hdr = auth_header(client, "extracted_sec@campus.edu", "Password123!")

    conv_res = client.post(
        "/api/v1/conversations",
        json={"title": "Security validation"},
        headers=stu_hdr,
    )
    assert conv_res.status_code == 201
    conv_id = conv_res.json()["id"]

    msg_res = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "Please check hostel wifi."},
        headers=stu_hdr,
    )
    assert msg_res.status_code == 202
    user_msg_id = msg_res.json()["message_id"]

    # Alternative reasoning / secret / auth key variations must be rejected
    for idx, bad_key in enumerate(
        [
            "cot",
            "chain-of-thought",
            "thought_process",
            "internal_reasoning",
            "raw_prompt",
            "api_key",
            "secret",
            "jwt",
            "access_token",
        ]
    ):
        bad_payload = {
            "message_id": user_msg_id,
            "workflow_execution_id": f"e-bad-key-{idx}",
            "processing_status": "COMPLETED",
            "assistant_reply": "Checking.",
            "extracted_fields": {bad_key: "leak"},
        }
        res = client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(bad_payload),
            headers=_n8n_headers(bad_payload),
        )
        assert res.status_code == 422, f"Expected 422 for key {bad_key}"

    # Non-finite floats must be rejected (both via raw JSON and Pydantic schema)
    for bad_float in [math.nan, math.inf, -math.inf]:
        with pytest.raises(ValidationError):
            AICallbackRequest(
                message_id=user_msg_id,
                workflow_execution_id="e-nan",
                processing_status="COMPLETED",
                assistant_reply="Checking.",
                extracted_fields={"score": bad_float},
            )
    raw_nan = json.dumps(
        {
            "message_id": user_msg_id,
            "workflow_execution_id": "e-raw-nan",
            "processing_status": "COMPLETED",
            "assistant_reply": "Checking.",
            "extracted_fields": {"score": "__NAN__"},
        }
    ).replace('"__NAN__"', "NaN").encode("utf-8")
    ts = str(int(time.time()))
    nan_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=raw_nan,
        headers={
            "X-Service-Token": settings.n8n_service_token,
            "X-CampusDesk-Timestamp": ts,
            "X-CampusDesk-Signature": sign_n8n_payload(
                raw_nan, settings.n8n_webhook_secret, timestamp=ts
            ),
            "Content-Type": "application/json",
        },
    )
    assert nan_res.status_code == 422

    # Payload exceeding 4096 compact JSON bytes must be rejected (15 keys * 290 chars > 4096)
    oversized_fields = {f"field_{i}": "x" * 290 for i in range(15)}
    oversized_payload = {
        "message_id": user_msg_id,
        "workflow_execution_id": "e-oversized",
        "processing_status": "COMPLETED",
        "assistant_reply": "Checking.",
        "extracted_fields": oversized_fields,
    }
    oversized_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(oversized_payload),
        headers=_n8n_headers(oversized_payload),
    )
    assert oversized_res.status_code == 422

    # Existing field limits remain enforced (>15 keys, >300 str, >10 list items, >100 list item, nested dict)
    for idx, invalid_fields in enumerate(
        [
            {f"k{i}": "v" for i in range(16)},
            {"note": "a" * 301},
            {"tags": [f"t{i}" for i in range(11)]},
            {"tags": ["a" * 101]},
            {"nested": {"inner": "bad"}},
        ]
    ):
        limit_payload = {
            "message_id": user_msg_id,
            "workflow_execution_id": f"e-limit-{idx}",
            "processing_status": "COMPLETED",
            "assistant_reply": "Checking.",
            "extracted_fields": invalid_fields,
        }
        res = client.post(
            f"/api/v1/internal/conversations/{conv_id}/ai-callback",
            content=json.dumps(limit_payload),
            headers=_n8n_headers(limit_payload),
        )
        assert res.status_code == 422

    # Legitimate business keys remain accepted
    lease = _claim_for_callback(client, db_session, conv_id, user_msg_id, "e-valid-1")
    valid_payload = {
        "message_id": user_msg_id,
        **lease,
        "processing_status": "COMPLETED",
        "assistant_reply": "Recorded your hostel Wi-Fi details.",
        "extracted_fields": {
            "contact_number": "9876543210",
            "author_name": "Student User",
            "building": "Hostel B",
            "room": "304",
            "department": "IT",
            "hostel_block": "B",
        },
    }
    valid_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(valid_payload),
        headers=_n8n_headers(valid_payload),
    )
    assert valid_res.status_code == 200
    assert valid_res.json()["analysis_metadata"]["extracted_fields"]["contact_number"] == "9876543210"
    assert valid_res.json()["analysis_metadata"]["multiple_requests_detected"] is False
    assert "workflow_execution_id" in valid_res.json()


def test_multiple_requests_detected_persistence_and_validation(
    client: TestClient, db_session: Session
) -> None:
    settings = get_settings()
    client.post(
        "/api/v1/auth/register",
        json={
            "email": "multi_req@campus.edu",
            "full_name": "Multi Request Student",
            "password": "Password123!",
            "role": "STUDENT",
        },
    )
    stu_hdr = auth_header(client, "multi_req@campus.edu", "Password123!")

    conv_id = client.post(
        "/api/v1/conversations",
        json={"title": "Multi-request test"},
        headers=stu_hdr,
    ).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "My hostel Wi-Fi is down and I also need a bonafide certificate."},
        headers=stu_hdr,
    ).json()["message_id"]

    bad_payload = {
        "message_id": msg_id,
        "workflow_execution_id": "e-multi-bad",
        "processing_status": "COMPLETED",
        "assistant_reply": "Clarifying.",
        "multiple_requests_detected": "not-a-bool",
    }
    bad_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(bad_payload),
        headers=_n8n_headers(bad_payload),
    )
    assert bad_res.status_code == 422

    lease = _claim_for_callback(client, db_session, conv_id, msg_id, "e-multi-good")
    good_payload = {
        "message_id": msg_id,
        **lease,
        "processing_status": "COMPLETED",
        "assistant_reply": "I noticed two separate requests. Please confirm which one you want to handle first.",
        "primary_request_type": "UNCLEAR",
        "intent": "MULTIPLE_REQUESTS",
        "intent_confidence": 0.61,
        "multiple_requests_detected": True,
        "needs_clarification": True,
        "clarification_questions": [
            "Would you like to address the hostel Wi-Fi issue or the bonafide certificate request first?"
        ],
        "missing_information": ["primary_request_selection"],
    }
    good_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/ai-callback",
        content=json.dumps(good_payload),
        headers=_n8n_headers(good_payload),
    )
    assert good_res.status_code == 200
    assert good_res.json()["analysis_metadata"]["multiple_requests_detected"] is True

    ctx = client.get(
        f"/api/v1/internal/conversations/{conv_id}/context",
        headers={"X-Service-Token": settings.n8n_service_token},
    )
    assert ctx.status_code == 200
    assert ctx.json()["messages"][1]["analysis_metadata"]["multiple_requests_detected"] is True

    pub = client.get(
        f"/api/v1/conversations/{conv_id}/messages",
        headers=stu_hdr,
    )
    assert pub.status_code == 200
    assert "analysis_metadata" not in pub.json()[1]
