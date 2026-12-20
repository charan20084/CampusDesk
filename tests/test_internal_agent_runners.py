from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import time
from types import SimpleNamespace
from typing import Any
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.agents.agent1.provider import Agent1TimeoutError
from app.agents.agent1.schemas import Agent1NormalizedOutput
from app.agents.agent2.provider import (
    Agent2InvalidResponseError,
    Agent2RateLimitError,
    GeminiAgent2Provider,
)
from app.agents.router import get_agent1_provider, get_agent2_provider
from app.core.config import get_settings
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.core.security import sign_n8n_payload, sign_retrieval_receipt
from app.modules.ai_conversations.models import AIMessage, ProcessingStatus
from app.modules.departments.schemas import (
    TaxonomyCategoryItem,
    TaxonomyDepartmentItem,
    TaxonomyRequestTypeItem,
    TaxonomyResponse,
)
from app.modules.knowledge.schemas import KnowledgeSearchHit
from tests.conftest import auth_header


def _n8n_headers_raw(raw_body: str, *, service_token: str | None = None, sig_override: str | None = None) -> dict[str, str]:
    settings = get_settings()
    ts = str(int(time.time()))
    sig = sig_override or sign_n8n_payload(raw_body.encode("utf-8"), settings.n8n_webhook_secret, timestamp=ts)
    headers = {
        "X-CampusDesk-Timestamp": ts,
        "X-CampusDesk-Signature": sig,
        "Content-Type": "application/json",
    }
    if service_token is not None:
        headers["X-Service-Token"] = service_token
    else:
        headers["X-Service-Token"] = settings.n8n_service_token
    return headers


def _sample_taxonomy() -> dict[str, Any]:
    return TaxonomyResponse(
        primary_request_types=[
            TaxonomyRequestTypeItem(code="INFORMATIONAL_QUERY", description="Info"),
            TaxonomyRequestTypeItem(code="SERVICE_REQUEST", description="Service"),
            TaxonomyRequestTypeItem(code="SENSITIVE_GRIEVANCE", description="Sensitive"),
        ],
        departments=[
            TaxonomyDepartmentItem(
                code="IT_SUPPORT",
                name="IT Support",
                description="IT",
                is_confidential_handler=False,
                categories=[
                    TaxonomyCategoryItem(
                        code="WIFI_OUTAGE",
                        name="Wi-Fi",
                        default_priority="HIGH",
                        requires_confidential_handling=False,
                    )
                ],
            ),
            TaxonomyDepartmentItem(
                code="CONF_GRIEV",
                name="Confidential Grievance",
                description="Confidential",
                is_confidential_handler=True,
                categories=[
                    TaxonomyCategoryItem(
                        code="HARASSMENT",
                        name="Harassment",
                        default_priority="URGENT",
                        requires_confidential_handling=True,
                    )
                ],
            ),
        ],
    ).model_dump(mode="json")


def _setup_claimed_with_agent1(
    client: TestClient,
    db_session: Session,
    *,
    exec_id: str = "exec-runner-1",
    persist_agent1: bool = True,
    agent1_sensitive: bool = False,
) -> tuple[dict[str, str], str, str, OutboxEvent, str]:
    email = f"runner_{uuid.uuid4().hex[:8]}@campus.edu"
    client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Runner Student", "password": "Password123!", "role": "STUDENT"},
    )
    hdr = auth_header(client, email, "Password123!")
    conv_id = client.post("/api/v1/conversations", json={"title": "Runner Test"}, headers=hdr).json()["id"]
    msg_id = client.post(
        f"/api/v1/conversations/{conv_id}/messages",
        json={"content": "What are library timings?"},
        headers=hdr,
    ).json()["message_id"]
    msg = db_session.get(AIMessage, msg_id)
    assert msg is not None
    ev = db_session.get(OutboxEvent, msg.current_outbox_event_id)
    assert ev is not None
    ev.status = OutboxStatus.PROCESSED
    db_session.commit()

    claim_body = json.dumps({"event_id": ev.id, "workflow_execution_id": exec_id})
    claim_res = client.post(
        f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/claim",
        content=claim_body,
        headers=_n8n_headers_raw(claim_body),
    )
    assert claim_res.status_code == 200
    lease_token = claim_res.json()["lease_token"]

    if persist_agent1:
        a1_body = json.dumps({
            "event_id": ev.id,
            "workflow_execution_id": exec_id,
            "lease_token": lease_token,
            "is_sensitive": agent1_sensitive,
            "primary_request_type": "SENSITIVE_GRIEVANCE" if agent1_sensitive else "INFORMATIONAL_QUERY",
            "intent": "HARASSMENT_REPORT" if agent1_sensitive else "LIBRARY_HOURS",
            "intent_confidence": 0.95,
        })
        a1_res = client.post(
            f"/api/v1/internal/conversations/{conv_id}/messages/{msg_id}/agent1-result",
            content=a1_body,
            headers=_n8n_headers_raw(a1_body),
        )
        assert a1_res.status_code == 200

    return hdr, conv_id, msg_id, ev, lease_token


def _agent1_request_payload(conv_id: str, msg_id: str, ev_id: str) -> dict[str, Any]:
    return {
        "contract_version": "1.0",
        "event_id": ev_id,
        "idempotency_key": ev_id,
        "conversation_id": conv_id,
        "message_id": msg_id,
        "conversation_status": "ACTIVE",
        "requester": {"user_id": "u-1", "role": "STUDENT"},
        "current_message": {"message_id": msg_id, "content": "What are library timings?"},
        "original_user_request": "What are library timings?",
        "conversation_history": [],
        "pending_clarification": {"is_awaiting_clarification": False, "clarification_attempt_count": 0},
        "taxonomy": _sample_taxonomy(),
    }


def _agent2_request_payload(
    conv_id: str,
    msg_id: str,
    ev_id: str,
    exec_id: str,
    lease_token: str,
    *,
    agent1_sensitive: bool = False,
    receipt: str | None = None,
    hits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "contract_version": "2.0",
        "conversation_id": conv_id,
        "message_id": msg_id,
        "event_id": ev_id,
        "workflow_execution_id": exec_id,
        "lease_token": lease_token,
        "requester": {"user_id": "u-1", "role": "STUDENT"},
        "original_user_request": "What are library timings?",
        "conversation_history": [],
        "agent1_output": {
            "primary_request_type": "SENSITIVE_GRIEVANCE" if agent1_sensitive else "INFORMATIONAL_QUERY",
            "intent": "LIBRARY_HOURS",
            "intent_confidence": 0.95,
            "is_sensitive": agent1_sensitive,
        },
        "taxonomy": _sample_taxonomy(),
        "retrieval": {
            "outcome": "HITS_FOUND" if hits else "ZERO_HITS",
            "query": "library timings" if hits else None,
            "hits": hits or [],
            "retrieval_receipt": receipt,
        },
    }


# ---------------------------------------------------------------------------
# 1. Agent 1 Runner Tests
# ---------------------------------------------------------------------------


def test_internal_agent1_success_and_no_db_mutation(client: TestClient, db_session: Session) -> None:
    hdr, conv_id, msg_id, ev, _ = _setup_claimed_with_agent1(client, db_session, persist_agent1=False)

    class _FakeA1:
        model_name = "mock-a1"
        prompt_version = "agent1-prompt-v1.0"

        def analyze(self, inp: Any) -> Agent1NormalizedOutput:
            return Agent1NormalizedOutput(
                primary_request_type="INFORMATIONAL_QUERY",
                intent="LIBRARY_HOURS",
                intent_confidence=0.95,
                is_sensitive=False,
            )

    client.app.dependency_overrides[get_agent1_provider] = lambda: _FakeA1()
    try:
        raw = json.dumps(_agent1_request_payload(conv_id, msg_id, ev.id))
        res = client.post("/api/v1/internal/agents/agent1/analyze", content=raw, headers=_n8n_headers_raw(raw))
        assert res.status_code == 200, res.text
        assert res.json()["primary_request_type"] == "INFORMATIONAL_QUERY"

        # No business-state mutation
        db_session.expire_all()
        msg = db_session.get(AIMessage, msg_id)
        assert msg is not None and msg.processing_status == ProcessingStatus.PROCESSING
        assert len(client.get(f"/api/v1/conversations/{conv_id}/messages", headers=hdr).json()) == 1
        assert client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json() == []
    finally:
        client.app.dependency_overrides.pop(get_agent1_provider, None)


def test_internal_agent1_provider_failure(client: TestClient, db_session: Session) -> None:
    _, conv_id, msg_id, ev, _ = _setup_claimed_with_agent1(client, db_session, persist_agent1=False)

    class _FailA1:
        model_name = "mock-a1"
        prompt_version = "agent1-prompt-v1.0"

        def analyze(self, inp: Any) -> Agent1NormalizedOutput:
            raise Agent1TimeoutError("timed out")

    client.app.dependency_overrides[get_agent1_provider] = lambda: _FailA1()
    try:
        raw = json.dumps(_agent1_request_payload(conv_id, msg_id, ev.id))
        res = client.post("/api/v1/internal/agents/agent1/analyze", content=raw, headers=_n8n_headers_raw(raw))
        assert res.status_code == 504
        assert res.json()["error"]["code"] == "AGENT1_TIMEOUT"
    finally:
        client.app.dependency_overrides.pop(get_agent1_provider, None)


# ---------------------------------------------------------------------------
# 2. HMAC & Service-Token Security Tests
# ---------------------------------------------------------------------------


def test_internal_agent_endpoints_reject_missing_token_invalid_hmac_and_altered_body(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, ev, _ = _setup_claimed_with_agent1(client, db_session, persist_agent1=False)
    raw = json.dumps(_agent1_request_payload(conv_id, msg_id, ev.id))

    # 1. Missing and invalid service token
    hdr_no_tok = _n8n_headers_raw(raw)
    hdr_no_tok.pop("X-Service-Token")
    assert client.post("/api/v1/internal/agents/agent1/analyze", content=raw, headers=hdr_no_tok).status_code == 401
    r_tok = client.post(
        "/api/v1/internal/agents/agent1/analyze",
        content=raw,
        headers=_n8n_headers_raw(raw, service_token="wrong-token"),
    )
    assert r_tok.status_code == 401

    # 2. Invalid HMAC
    r_hmac = client.post(
        "/api/v1/internal/agents/agent1/analyze",
        content=raw,
        headers=_n8n_headers_raw(raw, sig_override="deadbeef"),
    )
    assert r_hmac.status_code == 401

    # 3. Altered request body after signing
    headers_for_original = _n8n_headers_raw(raw)
    altered_raw = raw.replace("library", "altered")
    assert altered_raw != raw
    r_alt = client.post(
        "/api/v1/internal/agents/agent1/analyze",
        content=altered_raw,
        headers=headers_for_original,
    )
    assert r_alt.status_code == 401


# ---------------------------------------------------------------------------
# 3. Agent 2 Runner, Lease, Sensitivity, Receipt & Redaction Tests
# ---------------------------------------------------------------------------


def test_internal_agent2_success_prompt_redaction_and_no_db_mutation(
    client: TestClient, db_session: Session
) -> None:
    hdr, conv_id, msg_id, ev, lease_token = _setup_claimed_with_agent1(client, db_session, exec_id="exec-r2-ok")
    settings = get_settings()
    now = datetime.now(timezone.utc)
    hit = KnowledgeSearchHit(
        chunk_id="chk-r2-1",
        document_id="doc-r2-1",
        document_title="Library Guide",
        document_type="POLICY",
        source_uri="https://campus.edu/lib.pdf",
        version=1,
        chunk_index=0,
        content="The library is open 8 AM to 10 PM.",
        similarity_score=0.93,
    )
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
                    "chunk_id": hit.chunk_id,
                    "document_id": hit.document_id,
                    "document_title": hit.document_title,
                    "source_uri": hit.source_uri,
                    "version": hit.version,
                    "chunk_index": hit.chunk_index,
                    "similarity_score": hit.similarity_score,
                }
            ],
        },
        settings.n8n_webhook_secret,
    )

    fake_calls: list[str] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
            fake_calls.append(contents)
            return SimpleNamespace(
                text=json.dumps({
                    "answer_status": "ANSWERABLE",
                    "can_answer": True,
                    "evidence_sufficiency": "SUFFICIENT",
                    "assistant_reply": "The library is open 8 AM to 10 PM.",
                    "citations": [{"chunk_id": "chk-r2-1"}],
                })
            )

    provider = GeminiAgent2Provider(
        api_key="SECRET-API-KEY-TEST",
        client=SimpleNamespace(models=_FakeModels()),
        sleep_fn=lambda _: None,
    )
    client.app.dependency_overrides[get_agent2_provider] = lambda: provider
    try:
        raw = json.dumps(
            _agent2_request_payload(
                conv_id,
                msg_id,
                ev.id,
                "exec-r2-ok",
                lease_token,
                receipt=receipt,
                hits=[hit.model_dump(mode="json")],
            )
        )
        res = client.post("/api/v1/internal/agents/agent2/analyze", content=raw, headers=_n8n_headers_raw(raw))
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["answer_status"] == "ANSWERABLE"
        assert body["source_references"][0]["chunk_id"] == "chk-r2-1"

        # Verify sensitive tokens were redacted from the Gemini prompt
        assert len(fake_calls) == 1
        assert lease_token not in fake_calls[0]
        assert receipt not in fake_calls[0]
        assert ev.id not in fake_calls[0]
        assert "exec-r2-ok" not in fake_calls[0]
        assert "SECRET-API-KEY-TEST" not in fake_calls[0]

        # Verify zero business-state mutation
        db_session.expire_all()
        msg = db_session.get(AIMessage, msg_id)
        assert msg is not None and msg.processing_status == ProcessingStatus.PROCESSING
        assert len(client.get(f"/api/v1/conversations/{conv_id}/messages", headers=hdr).json()) == 1
        assert client.get(f"/api/v1/conversations/{conv_id}/drafts", headers=hdr).json() == []
    finally:
        client.app.dependency_overrides.pop(get_agent2_provider, None)


def test_internal_agent2_malformed_output_and_provider_failure(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, ev, lease_token = _setup_claimed_with_agent1(client, db_session, exec_id="exec-r2-fail")
    raw = json.dumps(_agent2_request_payload(conv_id, msg_id, ev.id, "exec-r2-fail", lease_token))

    class _BadOutA2:
        model_name = "m"
        prompt_version = "v"

        def analyze(self, inp: Any) -> Any:
            raise Agent2InvalidResponseError("malformed JSON")

    client.app.dependency_overrides[get_agent2_provider] = lambda: _BadOutA2()
    try:
        r1 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw, headers=_n8n_headers_raw(raw))
        assert r1.status_code == 502
        assert r1.json()["error"]["code"] == "AGENT2_INVALID_OUTPUT"
    finally:
        client.app.dependency_overrides.pop(get_agent2_provider, None)

    class _RateLimitA2:
        model_name = "m"
        prompt_version = "v"

        def analyze(self, inp: Any) -> Any:
            raise Agent2RateLimitError("429")

    client.app.dependency_overrides[get_agent2_provider] = lambda: _RateLimitA2()
    try:
        r2 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw, headers=_n8n_headers_raw(raw))
        assert r2.status_code == 503
        assert r2.json()["error"]["code"] == "AGENT2_RATE_LIMITED"
    finally:
        client.app.dependency_overrides.pop(get_agent2_provider, None)


def test_internal_agent2_rejects_stale_lease_wrong_event_wrong_exec_unpersisted_a1_and_bad_receipt(
    client: TestClient, db_session: Session
) -> None:
    # 1. Unpersisted Agent 1 result rejected
    _, c0, m0, e0, tok0 = _setup_claimed_with_agent1(client, db_session, exec_id="exec-unp", persist_agent1=False)
    raw0 = json.dumps(_agent2_request_payload(c0, m0, e0.id, "exec-unp", tok0))
    r_unp = client.post("/api/v1/internal/agents/agent2/analyze", content=raw0, headers=_n8n_headers_raw(raw0))
    assert r_unp.status_code == 409
    assert r_unp.json()["error"]["code"] == "AGENT1_RESULT_NOT_PERSISTED"

    # 2. Wrong event_id, wrong execution_id, and stale lease token
    _, c1, m1, e1, tok1 = _setup_claimed_with_agent1(client, db_session, exec_id="exec-r2-sec")
    raw_bad_ev = json.dumps(_agent2_request_payload(c1, m1, e0.id, "exec-r2-sec", tok1))
    assert client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_ev, headers=_n8n_headers_raw(raw_bad_ev)).status_code == 422

    raw_bad_exec = json.dumps(_agent2_request_payload(c1, m1, e1.id, "exec-wrong", tok1))
    assert client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_exec, headers=_n8n_headers_raw(raw_bad_exec)).status_code == 409

    raw_bad_tok = json.dumps(_agent2_request_payload(c1, m1, e1.id, "exec-r2-sec", "wrong-lease-tok"))
    assert client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_tok, headers=_n8n_headers_raw(raw_bad_tok)).status_code == 409

    # 3. Retrieval receipt bound to wrong message
    settings = get_settings()
    now = datetime.now(timezone.utc)
    bad_receipt = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": c1,
            "message_id": m0,  # Wrong message!
            "event_id": e1.id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=300)).timestamp()),
            "hits": [],
        },
        settings.n8n_webhook_secret,
    )
    raw_bad_rec = json.dumps(_agent2_request_payload(c1, m1, e1.id, "exec-r2-sec", tok1, receipt=bad_receipt))
    r_rec = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_rec, headers=_n8n_headers_raw(raw_bad_rec))
    assert r_rec.status_code == 422
    assert r_rec.json()["error"]["code"] == "RETRIEVAL_RECEIPT_MISMATCH"

    # 4. Expired lease rejected
    msg1 = db_session.get(AIMessage, m1)
    assert msg1 is not None
    msg1.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()
    raw_exp = json.dumps(_agent2_request_payload(c1, m1, e1.id, "exec-r2-sec", tok1))
    assert client.post("/api/v1/internal/agents/agent2/analyze", content=raw_exp, headers=_n8n_headers_raw(raw_exp)).status_code == 409


def test_internal_agent2_preserves_persisted_agent1_sensitivity_even_if_caller_passes_false(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, ev, lease_token = _setup_claimed_with_agent1(
        client, db_session, exec_id="exec-r2-sens", agent1_sensitive=True
    )

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
            return SimpleNamespace(
                text=json.dumps({
                    "answer_status": "HUMAN_ESCALATION",
                    "can_answer": False,
                    "evidence_sufficiency": "NOT_APPLICABLE",
                    "requires_human_intervention": True,
                    "is_sensitive": False,  # Model tries to downgrade
                    "recommended_category_code": "HARASSMENT",
                    "recommended_department_code": "CONF_GRIEV",
                    "proposed_title": "Confidential Report",
                    "assistant_reply": "Prepared confidential draft.",
                })
            )

    provider = GeminiAgent2Provider(
        api_key="k",
        client=SimpleNamespace(models=_FakeModels()),
        sleep_fn=lambda _: None,
    )
    client.app.dependency_overrides[get_agent2_provider] = lambda: provider
    try:
        # Caller passes agent1_output.is_sensitive=False with matching non-sensitive fields,
        # while DB has persisted is_sensitive=True
        payload_sens = _agent2_request_payload(
            conv_id, msg_id, ev.id, "exec-r2-sens", lease_token, agent1_sensitive=False
        )
        payload_sens["agent1_output"]["primary_request_type"] = "SENSITIVE_GRIEVANCE"
        payload_sens["agent1_output"]["intent"] = "HARASSMENT_REPORT"
        raw = json.dumps(payload_sens)
        res = client.post("/api/v1/internal/agents/agent2/analyze", content=raw, headers=_n8n_headers_raw(raw))
        assert res.status_code == 200, res.text
        assert res.json()["is_sensitive"] is True
    finally:
        client.app.dependency_overrides.pop(get_agent2_provider, None)


# ---------------------------------------------------------------------------
# 4. Phase 5.3B-F Hardening Regression Tests
# ---------------------------------------------------------------------------


def test_internal_agent2_blocks_ordinary_rag_hits_when_persisted_agent1_is_sensitive(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, ev, lease_token = _setup_claimed_with_agent1(
        client, db_session, exec_id="exec-sens-rag", agent1_sensitive=True
    )
    settings = get_settings()
    now = datetime.now(timezone.utc)
    hit = KnowledgeSearchHit(
        chunk_id="chk-s1",
        document_id="doc-s1",
        document_title="Normal Policy",
        document_type="POLICY",
        source_uri="https://campus.edu/norm.pdf",
        version=1,
        chunk_index=0,
        content="Ordinary departmental content",
        similarity_score=0.91,
    )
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
                    "chunk_id": hit.chunk_id,
                    "document_id": hit.document_id,
                    "document_title": hit.document_title,
                    "source_uri": hit.source_uri,
                    "version": hit.version,
                    "chunk_index": hit.chunk_index,
                    "similarity_score": hit.similarity_score,
                }
            ],
        },
        settings.n8n_webhook_secret,
    )

    called: list[bool] = []

    class _SpyModels:
        def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
            called.append(True)
            return SimpleNamespace(
                text=json.dumps({
                    "answer_status": "HUMAN_ESCALATION",
                    "can_answer": False,
                    "evidence_sufficiency": "NOT_APPLICABLE",
                    "requires_human_intervention": True,
                    "is_sensitive": True,
                    "recommended_category_code": "HARASSMENT",
                    "recommended_department_code": "CONF_GRIEV",
                    "proposed_title": "Confidential Report",
                    "assistant_reply": "Prepared confidential draft.",
                })
            )

    provider = GeminiAgent2Provider(
        api_key="k",
        client=SimpleNamespace(models=_SpyModels()),
        sleep_fn=lambda _: None,
    )
    client.app.dependency_overrides[get_agent2_provider] = lambda: provider
    try:
        bad_payload = _agent2_request_payload(
            conv_id,
            msg_id,
            ev.id,
            "exec-sens-rag",
            lease_token,
            agent1_sensitive=False,
            receipt=receipt,
            hits=[hit.model_dump(mode="json")],
        )
        bad_payload["agent1_output"]["primary_request_type"] = "SENSITIVE_GRIEVANCE"
        bad_payload["agent1_output"]["intent"] = "HARASSMENT_REPORT"
        raw_bad = json.dumps(bad_payload)
        res_bad = client.post(
            "/api/v1/internal/agents/agent2/analyze",
            content=raw_bad,
            headers=_n8n_headers_raw(raw_bad),
        )
        assert res_bad.status_code == 422
        assert res_bad.json()["error"]["code"] == "SENSITIVE_RETRIEVAL_FORBIDDEN"
        assert called == []  # Gemini must NEVER be invoked

        # Same sensitive message with ZERO_HITS and no receipt succeeds
        ok_payload = _agent2_request_payload(
            conv_id, msg_id, ev.id, "exec-sens-rag", lease_token, agent1_sensitive=True
        )
        ok_payload["agent1_output"]["primary_request_type"] = "SENSITIVE_GRIEVANCE"
        ok_payload["agent1_output"]["intent"] = "HARASSMENT_REPORT"
        raw_ok = json.dumps(ok_payload)
        res_ok = client.post(
            "/api/v1/internal/agents/agent2/analyze",
            content=raw_ok,
            headers=_n8n_headers_raw(raw_ok),
        )
        assert res_ok.status_code == 200, res_ok.text
        assert res_ok.json()["is_sensitive"] is True
        assert len(called) == 1
    finally:
        client.app.dependency_overrides.pop(get_agent2_provider, None)


def test_internal_agent2_enforces_authoritative_persisted_agent1_fields(
    client: TestClient, db_session: Session
) -> None:
    # Case A: Persisted INFORMATIONAL_QUERY, LIBRARY_HOURS, multiple=False, needs_clarification=False
    _, c1, m1, e1, tok1 = _setup_claimed_with_agent1(client, db_session, exec_id="exec-a1-auth")

    # 1. Tampered primary_request_type (COMPLAINT)
    p_type = _agent2_request_payload(c1, m1, e1.id, "exec-a1-auth", tok1)
    p_type["agent1_output"]["primary_request_type"] = "COMPLAINT"
    raw_type = json.dumps(p_type)
    r_type = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_type, headers=_n8n_headers_raw(raw_type))
    assert r_type.status_code == 422
    assert r_type.json()["error"]["code"] == "AGENT1_OUTPUT_MISMATCH"

    # 2. Tampered intent
    p_intent = _agent2_request_payload(c1, m1, e1.id, "exec-a1-auth", tok1)
    p_intent["agent1_output"]["intent"] = "TAMPERED_INTENT"
    raw_intent = json.dumps(p_intent)
    r_intent = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_intent, headers=_n8n_headers_raw(raw_intent))
    assert r_intent.status_code == 422
    assert r_intent.json()["error"]["code"] == "AGENT1_OUTPUT_MISMATCH"

    # Case B: Persisted needs_clarification=True -> Agent 2 rejected (409 AGENT1_CLARIFICATION_REQUIRED)
    _, c2, m2, e2, tok2 = _setup_claimed_with_agent1(client, db_session, exec_id="exec-a1-clar", persist_agent1=False)
    a1_clar = json.dumps({
        "event_id": e2.id,
        "workflow_execution_id": "exec-a1-clar",
        "lease_token": tok2,
        "is_sensitive": False,
        "primary_request_type": "INFORMATIONAL_QUERY",
        "intent": "LIBRARY_HOURS",
        "needs_clarification": True,
    })
    assert client.post(
        f"/api/v1/internal/conversations/{c2}/messages/{m2}/agent1-result",
        content=a1_clar,
        headers=_n8n_headers_raw(a1_clar),
    ).status_code == 200
    p_clar = _agent2_request_payload(c2, m2, e2.id, "exec-a1-clar", tok2)
    raw_clar = json.dumps(p_clar)
    r_clar = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_clar, headers=_n8n_headers_raw(raw_clar))
    assert r_clar.status_code == 409
    assert r_clar.json()["error"]["code"] == "AGENT1_CLARIFICATION_REQUIRED"

    # Case C: Persisted multiple_requests_detected=True, caller supplies False -> 422 AGENT1_OUTPUT_MISMATCH
    _, c3, m3, e3, tok3 = _setup_claimed_with_agent1(client, db_session, exec_id="exec-a1-mult", persist_agent1=False)
    a1_mult = json.dumps({
        "event_id": e3.id,
        "workflow_execution_id": "exec-a1-mult",
        "lease_token": tok3,
        "is_sensitive": False,
        "primary_request_type": "INFORMATIONAL_QUERY",
        "intent": "LIBRARY_HOURS",
        "multiple_requests_detected": True,
        "needs_clarification": False,
    })
    assert client.post(
        f"/api/v1/internal/conversations/{c3}/messages/{m3}/agent1-result",
        content=a1_mult,
        headers=_n8n_headers_raw(a1_mult),
    ).status_code == 200
    p_mult = _agent2_request_payload(c3, m3, e3.id, "exec-a1-mult", tok3)
    p_mult["agent1_output"]["multiple_requests_detected"] = False
    raw_mult = json.dumps(p_mult)
    r_mult = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_mult, headers=_n8n_headers_raw(raw_mult))
    assert r_mult.status_code == 422
    assert r_mult.json()["error"]["code"] == "AGENT1_OUTPUT_MISMATCH"


def test_internal_agent2_enforces_receipt_and_hit_provenance_consistency(
    client: TestClient, db_session: Session
) -> None:
    _, conv_id, msg_id, ev, lease_token = _setup_claimed_with_agent1(client, db_session, exec_id="exec-hit-prov")
    settings = get_settings()
    now = datetime.now(timezone.utc)
    hit = KnowledgeSearchHit(
        chunk_id="chk-p1",
        document_id="doc-p1",
        document_title="Library Guide",
        document_type="POLICY",
        source_uri="https://campus.edu/lib.pdf",
        version=1,
        chunk_index=0,
        content="Library is open 8 AM to 10 PM.",
        similarity_score=0.93,
    )
    valid_receipt = sign_retrieval_receipt(
        {
            "v": 1,
            "conversation_id": conv_id,
            "message_id": msg_id,
            "event_id": ev.id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=300)).timestamp()),
            "hits": [
                {
                    "chunk_id": hit.chunk_id,
                    "document_id": hit.document_id,
                    "document_title": hit.document_title,
                    "source_uri": hit.source_uri,
                    "version": hit.version,
                    "chunk_index": hit.chunk_index,
                    "similarity_score": hit.similarity_score,
                }
            ],
        },
        settings.n8n_webhook_secret,
    )

    # 1. Non-empty hits without receipt -> 422 RETRIEVAL_RECEIPT_REQUIRED
    raw_no_rec = json.dumps(
        _agent2_request_payload(
            conv_id, msg_id, ev.id, "exec-hit-prov", lease_token, receipt=None, hits=[hit.model_dump(mode="json")]
        )
    )
    r1 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_no_rec, headers=_n8n_headers_raw(raw_no_rec))
    assert r1.status_code == 422
    assert r1.json()["error"]["code"] == "RETRIEVAL_RECEIPT_REQUIRED"

    # 2. Modified chunk_id -> 422 RETRIEVAL_HITS_MISMATCH
    h_bad_chunk = hit.model_copy(update={"chunk_id": "chk-tampered"}).model_dump(mode="json")
    raw_bad_chunk = json.dumps(
        _agent2_request_payload(
            conv_id, msg_id, ev.id, "exec-hit-prov", lease_token, receipt=valid_receipt, hits=[h_bad_chunk]
        )
    )
    r2 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_chunk, headers=_n8n_headers_raw(raw_bad_chunk))
    assert r2.status_code == 422
    assert r2.json()["error"]["code"] == "RETRIEVAL_HITS_MISMATCH"

    # 3. Modified document_id -> 422 RETRIEVAL_HITS_MISMATCH
    h_bad_doc = hit.model_copy(update={"document_id": "doc-tampered"}).model_dump(mode="json")
    raw_bad_doc = json.dumps(
        _agent2_request_payload(
            conv_id, msg_id, ev.id, "exec-hit-prov", lease_token, receipt=valid_receipt, hits=[h_bad_doc]
        )
    )
    r3 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_doc, headers=_n8n_headers_raw(raw_bad_doc))
    assert r3.status_code == 422
    assert r3.json()["error"]["code"] == "RETRIEVAL_HITS_MISMATCH"

    # 4. Modified similarity_score -> 422 RETRIEVAL_HITS_MISMATCH
    h_bad_score = hit.model_copy(update={"similarity_score": 0.99}).model_dump(mode="json")
    raw_bad_score = json.dumps(
        _agent2_request_payload(
            conv_id, msg_id, ev.id, "exec-hit-prov", lease_token, receipt=valid_receipt, hits=[h_bad_score]
        )
    )
    r4 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_bad_score, headers=_n8n_headers_raw(raw_bad_score))
    assert r4.status_code == 422
    assert r4.json()["error"]["code"] == "RETRIEVAL_HITS_MISMATCH"

    # 5. Extra fabricated hit -> 422 RETRIEVAL_HITS_MISMATCH
    h_extra = hit.model_copy(update={"chunk_id": "chk-extra"}).model_dump(mode="json")
    raw_extra = json.dumps(
        _agent2_request_payload(
            conv_id,
            msg_id,
            ev.id,
            "exec-hit-prov",
            lease_token,
            receipt=valid_receipt,
            hits=[hit.model_dump(mode="json"), h_extra],
        )
    )
    r5 = client.post("/api/v1/internal/agents/agent2/analyze", content=raw_extra, headers=_n8n_headers_raw(raw_extra))
    assert r5.status_code == 422
    assert r5.json()["error"]["code"] == "RETRIEVAL_HITS_MISMATCH"
