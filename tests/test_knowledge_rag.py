from __future__ import annotations

import json
import math
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import engine as pg_engine
from app.core.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingError,
    EmbeddingRateLimitError,
    EmbeddingTimeoutError,
    EmbeddingTokenLimitError,
    GeminiEmbeddingProvider,
    TASK_RETRIEVAL_DOCUMENT,
    TASK_RETRIEVAL_QUERY,
    validate_embedding_vector,
)
from app.core.security import sign_n8n_payload
from app.modules.auth.models import User, UserRole
from app.modules.knowledge.models import DocumentApprovalStatus, DocumentChunk, IngestionStatus, KnowledgeDocument
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.router import get_embedding_provider
from app.modules.knowledge.service import KnowledgeService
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


def _vec768(primary: float = 1.0, secondary: float = 0.0) -> list[float]:
    v = [0.0] * 768
    v[0] = primary
    v[1] = secondary
    return v


class _FakeGeminiSDKModels:
    def __init__(
        self,
        vectors_by_call: list[list[float]] | None = None,
        exc: Exception | None = None,
        token_count: int = 10,
        count_exc: Exception | None = None,
    ) -> None:
        self.calls: list[dict] = []
        self.count_calls: list[dict] = []
        self._vectors = vectors_by_call
        self._exc = exc
        self._token_count = token_count
        self._count_exc = count_exc

    def count_tokens(self, *, model: str, contents: str) -> object:
        self.count_calls.append({"model": model, "contents": contents})
        if self._count_exc is not None:
            raise self._count_exc
        return SimpleNamespace(total_tokens=self._token_count)

    def embed_content(self, *, model: str, contents: list[str], config: object) -> object:
        self.calls.append({"model": model, "contents": contents, "config": config})
        if self._exc is not None:
            raise self._exc
        vecs = self._vectors or [_vec768(1.0, 0.0) for _ in contents]
        return SimpleNamespace(embeddings=[SimpleNamespace(values=v) for v in vecs])


class _FakeEmbeddingProvider:
    model_name = "gemini-embedding-001"
    dimensions = 768

    def __init__(self, fail_with: Exception | None = None) -> None:
        self.doc_calls: list[list[str]] = []
        self.query_calls: list[str] = []
        self.fail_with = fail_with

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def embed_document(self, text: str, title: str | None = None) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_documents(self, texts: list[str], title: str | None = None) -> list[list[float]]:
        self.doc_calls.append(list(texts))
        if self.fail_with is not None:
            raise self.fail_with
        out: list[list[float]] = []
        for t in texts:
            if "revaluation" in t.lower():
                out.append(_vec768(1.0, 0.0))
            elif "hostel" in t.lower():
                out.append(_vec768(0.0, 1.0))
            else:
                out.append(_vec768(0.5, 0.5))
        return out

    def embed_query(self, query: str) -> list[float]:
        self.query_calls.append(query)
        if self.fail_with is not None:
            raise self.fail_with
        if "revaluation" in query.lower():
            return _vec768(1.0, 0.0)
        return _vec768(0.0, 1.0)


def test_gemini_provider_task_types_dimensions_and_validation() -> None:
    # Missing API key raises EmbeddingConfigurationError
    no_key = GeminiEmbeddingProvider(api_key="")
    with pytest.raises(EmbeddingConfigurationError):
        no_key.embed_query("test query")

    fake_models = _FakeGeminiSDKModels()
    fake_client = SimpleNamespace(models=fake_models)
    provider = GeminiEmbeddingProvider(
        api_key="dummy-key",
        model="gemini-embedding-001",
        dimensions=768,
        client=fake_client,
    )

    doc_vec = provider.embed_document("Exam revaluation takes 15 days.", title="Exam Policy")
    assert len(doc_vec) == 768
    assert fake_models.calls[0]["model"] == "gemini-embedding-001"
    assert fake_models.calls[0]["config"].task_type == TASK_RETRIEVAL_DOCUMENT
    assert fake_models.calls[0]["config"].output_dimensionality == 768
    assert fake_models.calls[0]["config"].auto_truncate is None

    q_vec = provider.embed_query("revaluation procedure")
    assert len(q_vec) == 768
    assert fake_models.calls[1]["config"].task_type == TASK_RETRIEVAL_QUERY
    assert fake_models.calls[1]["config"].output_dimensionality == 768

    # Dimension & non-finite validation
    with pytest.raises(EmbeddingError, match="768-dimensional"):
        validate_embedding_vector([0.1, 0.2], expected_dimensions=768)
    bad_nan = _vec768()
    bad_nan[5] = math.nan
    with pytest.raises(EmbeddingError, match="Non-finite"):
        validate_embedding_vector(bad_nan, expected_dimensions=768)
    bad_inf = _vec768()
    bad_inf[0] = math.inf
    with pytest.raises(EmbeddingError, match="Non-finite"):
        validate_embedding_vector(bad_inf, expected_dimensions=768)


def test_gemini_provider_handles_rate_limit_and_timeout() -> None:
    from google.genai import errors as genai_errors

    rate_exc = genai_errors.APIError(code=429, response_json={"error": {"message": "rate limit"}})
    p_rate = GeminiEmbeddingProvider(
        api_key="dummy",
        client=SimpleNamespace(models=_FakeGeminiSDKModels(exc=rate_exc)),
    )
    with pytest.raises(EmbeddingRateLimitError):
        p_rate.embed_query("hello")

    p_timeout = GeminiEmbeddingProvider(
        api_key="dummy",
        client=SimpleNamespace(models=_FakeGeminiSDKModels(exc=TimeoutError("timed out"))),
    )
    with pytest.raises(EmbeddingTimeoutError):
        p_timeout.embed_query("hello")


def test_document_embedding_persistence_retry_and_failure_handling(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    fake_provider = _FakeEmbeddingProvider()
    client.app.dependency_overrides[get_embedding_provider] = lambda: fake_provider  # type: ignore[attr-defined]
    try:
        admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
        doc = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Exam Policy", "document_type": "POLICY", "source_uri": "s3://exam.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc['id']}/approve", headers=admin_hdr)

        # Ingest chunks without precomputed embeddings -> FastAPI generates 768-dim vectors
        ingest_payload = {
            "ingestion_status": "INDEXED",
            "chunks": [
                {"chunk_index": 0, "content": "Examination revaluation requires form R-1."},
                {"chunk_index": 1, "content": "Hostel curfew is 10 PM."},
            ],
        }
        r1 = client.patch(
            f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
            content=json.dumps(ingest_payload),
            headers=_n8n_headers(ingest_payload),
        )
        assert r1.status_code == 200
        assert r1.json()["ingestion_status"] == "INDEXED"
        assert len(fake_provider.doc_calls) == 1

        chunks = KnowledgeRepository(db_session).list_chunks(doc["id"])
        assert len(chunks) == 2
        assert len(chunks[0].embedding or []) == 768

        # Retry with identical chunks -> reuses existing embeddings, zero new Gemini calls
        r2 = client.patch(
            f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
            content=json.dumps(ingest_payload),
            headers=_n8n_headers(ingest_payload),
        )
        assert r2.status_code == 200
        assert len(fake_provider.doc_calls) == 1

        # Failure during embedding marks document FAILED and returns 502
        failing_provider = _FakeEmbeddingProvider(fail_with=EmbeddingRateLimitError("429"))
        client.app.dependency_overrides[get_embedding_provider] = lambda: failing_provider  # type: ignore[attr-defined]
        bad_payload = {
            "ingestion_status": "INDEXED",
            "chunks": [{"chunk_index": 0, "content": "Updated content needing new embedding"}],
        }
        r_fail = client.patch(
            f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
            content=json.dumps(bad_payload),
            headers=_n8n_headers(bad_payload),
        )
        assert r_fail.status_code == 502
        db_session.expire_all()
        failed_doc = KnowledgeRepository(db_session).get_by_id(doc["id"])
        assert failed_doc is not None
        assert failed_doc.ingestion_status == IngestionStatus.FAILED
    finally:
        client.app.dependency_overrides.pop(get_embedding_provider, None)  # type: ignore[attr-defined]


def test_internal_rag_search_filtering_ranking_auth_and_validation(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    fake_provider = _FakeEmbeddingProvider()
    client.app.dependency_overrides[get_embedding_provider] = lambda: fake_provider  # type: ignore[attr-defined]
    try:
        settings = get_settings()
        admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")

        # 1. Approved doc
        doc_approved = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Approved Exam Rules", "document_type": "POLICY", "source_uri": "s3://app.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc_approved['id']}/approve", headers=admin_hdr)
        p_app = {
            "ingestion_status": "INDEXED",
            "chunks": [
                {"chunk_index": 0, "content": "Examination revaluation procedure takes 15 days."},
                {"chunk_index": 1, "content": "Hostel mess timings are 7 AM to 9 PM."},
            ],
        }
        client.patch(
            f"/api/v1/internal/knowledge/documents/{doc_approved['id']}/ingestion-status",
            content=json.dumps(p_app),
            headers=_n8n_headers(p_app),
        )

        # 2. Draft doc (must be excluded even if chunks exist in DB)
        doc_draft = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Draft Secret Policy", "document_type": "POLICY", "source_uri": "s3://draft.pdf"},
            headers=admin_hdr,
        ).json()
        db_session.add(
            DocumentChunk(
                document_id=doc_draft["id"],
                chunk_index=0,
                content="Draft revaluation secret",
                embedding=_vec768(1.0, 0.0),
            )
        )
        db_session.commit()

        # 3. Archived doc (must be excluded)
        doc_arch = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Old Revaluation Rules", "document_type": "POLICY", "source_uri": "s3://old.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc_arch['id']}/approve", headers=admin_hdr)
        p_arch = {
            "ingestion_status": "INDEXED",
            "chunks": [{"chunk_index": 0, "content": "Old revaluation rule"}],
        }
        client.patch(
            f"/api/v1/internal/knowledge/documents/{doc_arch['id']}/ingestion-status",
            content=json.dumps(p_arch),
            headers=_n8n_headers(p_arch),
        )
        client.post(f"/api/v1/knowledge/documents/{doc_arch['id']}/archive", headers=admin_hdr)

        # Auth checks: no token or user JWT -> 401
        search_body = {"query": "What is the examination revaluation procedure?", "top_k": 5}
        assert client.post("/api/v1/internal/knowledge/search", json=search_body).status_code == 401
        assert (
            client.post("/api/v1/internal/knowledge/search", json=search_body, headers=admin_hdr).status_code
            == 401
        )

        # Valid search -> returns only APPROVED doc chunks, ranked by similarity
        resp = client.post(
            "/api/v1/internal/knowledge/search",
            content=json.dumps(search_body),
            headers=_n8n_headers(search_body),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_hits"] == 2
        assert all(hit["document_id"] == doc_approved["id"] for hit in data["hits"])
        assert data["hits"][0]["chunk_index"] == 0
        assert data["hits"][0]["similarity_score"] >= data["hits"][1]["similarity_score"]

        # Validation checks
        for bad_req in [
            {"query": "a", "top_k": 5},
            {"query": "   ", "top_k": 5},
            {"query": "valid query", "top_k": 0},
            {"query": "valid query", "top_k": 21},
        ]:
            assert (
                client.post(
                    "/api/v1/internal/knowledge/search",
                    content=json.dumps(bad_req),
                    headers=_n8n_headers(bad_req),
                ).status_code
                in (422,)
            )

        # Empty search results when no approved indexed chunks match
        client.post(f"/api/v1/knowledge/documents/{doc_approved['id']}/archive", headers=admin_hdr)
        empty_resp = client.post(
            "/api/v1/internal/knowledge/search",
            content=json.dumps(search_body),
            headers=_n8n_headers(search_body),
        )
        assert empty_resp.status_code == 200
        assert empty_resp.json()["total_hits"] == 0
        assert empty_resp.json()["hits"] == []
    finally:
        client.app.dependency_overrides.pop(get_embedding_provider, None)  # type: ignore[attr-defined]


def test_postgres_pgvector_768_schema_and_live_cosine_search() -> None:
    """Integration test against the local PostgreSQL + pgvector database (rolled back cleanly)."""
    with pg_engine.connect() as conn:
        trans = conn.begin()
        try:
            vec_type = conn.execute(
                text(
                    "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                    "WHERE attrelid='document_chunks'::regclass AND attname='embedding'"
                )
            ).scalar_one()
            assert vec_type == "vector(768)"

            hnsw = conn.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE tablename='document_chunks' AND indexname='ix_document_chunks_embedding_hnsw'"
                )
            ).scalar_one_or_none()
            assert hnsw == "ix_document_chunks_embedding_hnsw"

            with Session(bind=conn) as pg_db:
                from uuid import uuid4

                run_id = uuid4().hex[:12]
                uploader = User(
                    email=f"pg_rag_test_{run_id}@campus.edu",
                    full_name="PG RAG Tester",
                    password_hash="scrypt$test",
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                pg_db.add(uploader)
                pg_db.flush()

                doc_app = KnowledgeDocument(
                    title=f"PG Approved {run_id}",
                    document_type="POLICY",
                    source_uri=f"s3://pg_app_{run_id}.pdf",
                    version=1,
                    approval_status=DocumentApprovalStatus.APPROVED,
                    ingestion_status=IngestionStatus.INDEXED,
                    uploaded_by=uploader.id,
                )
                doc_draft = KnowledgeDocument(
                    title=f"PG Draft {run_id}",
                    document_type="POLICY",
                    source_uri=f"s3://pg_draft_{run_id}.pdf",
                    version=1,
                    approval_status=DocumentApprovalStatus.DRAFT,
                    ingestion_status=IngestionStatus.NOT_STARTED,
                    uploaded_by=uploader.id,
                )
                pg_db.add_all([doc_app, doc_draft])
                pg_db.flush()

                c1 = DocumentChunk(
                    document_id=doc_app.id,
                    chunk_index=0,
                    content="Revaluation form",
                    embedding=_vec768(1.0, 0.0),
                )
                c2 = DocumentChunk(
                    document_id=doc_app.id,
                    chunk_index=1,
                    content="Hostel rules",
                    embedding=_vec768(0.0, 1.0),
                )
                c3 = DocumentChunk(
                    document_id=doc_draft.id,
                    chunk_index=0,
                    content="Draft revaluation",
                    embedding=_vec768(1.0, 0.0),
                )
                pg_db.add_all([c1, c2, c3])
                pg_db.flush()

                owned_doc_ids = {doc_app.id, doc_draft.id}
                hits = KnowledgeRepository(pg_db).search_similar_chunks(_vec768(1.0, 0.0), top_k=100)
                owned_hits = [h for h in hits if h[1].id in owned_doc_ids]
                assert len(owned_hits) == 2
                assert [h[0].id for h in owned_hits] == [c1.id, c2.id]
                assert all(h[0].id != c3.id for h in owned_hits)
                assert owned_hits[0][2] > owned_hits[1][2]
        finally:
            trans.rollback()


def test_token_limit_protection_and_count_tokens_failures(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    from google.genai import errors as genai_errors

    # Oversized chunk (> 2048 tokens) rejected BEFORE embed_content is ever called
    fake_models_over = _FakeGeminiSDKModels(token_count=2049)
    p_over = GeminiEmbeddingProvider(
        api_key="dummy",
        max_input_tokens=2048,
        client=SimpleNamespace(models=fake_models_over),
    )
    with pytest.raises(EmbeddingTokenLimitError, match="Chunk at index 0 exceeds max input tokens"):
        p_over.embed_documents(["oversized chunk"])
    assert len(fake_models_over.calls) == 0

    # count_tokens 429 rate limit -> EmbeddingRateLimitError
    rate_exc = genai_errors.APIError(code=429, response_json={"error": {"message": "rate limit"}})
    p_rate = GeminiEmbeddingProvider(
        api_key="dummy",
        client=SimpleNamespace(models=_FakeGeminiSDKModels(count_exc=rate_exc)),
    )
    with pytest.raises(EmbeddingRateLimitError):
        p_rate.embed_query("query")

    # Ingestion endpoint returns 422 and marks doc FAILED on oversized chunk
    client.app.dependency_overrides[get_embedding_provider] = lambda: p_over  # type: ignore[attr-defined]
    try:
        admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
        doc = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Huge Doc", "document_type": "POLICY", "source_uri": "s3://huge.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc['id']}/approve", headers=admin_hdr)

        payload = {
            "ingestion_status": "INDEXED",
            "chunks": [{"chunk_index": 0, "content": "oversized text"}],
        }
        r = client.patch(
            f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
            content=json.dumps(payload),
            headers=_n8n_headers(payload),
        )
        assert r.status_code == 422
        assert "exceeds max input tokens" in r.json()["error"]["message"]
        db_session.expire_all()
        failed_doc = KnowledgeRepository(db_session).get_by_id(doc["id"])
        assert failed_doc is not None
        assert failed_doc.ingestion_status == IngestionStatus.FAILED
    finally:
        client.app.dependency_overrides.pop(get_embedding_provider, None)  # type: ignore[attr-defined]


def test_retry_reembeds_when_model_changes_and_search_respects_min_similarity(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    fake_provider = _FakeEmbeddingProvider()
    client.app.dependency_overrides[get_embedding_provider] = lambda: fake_provider  # type: ignore[attr-defined]
    try:
        admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
        doc = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Model Tracking Doc", "document_type": "POLICY", "source_uri": "s3://m.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc['id']}/approve", headers=admin_hdr)

        payload = {
            "ingestion_status": "INDEXED",
            "chunks": [
                {"chunk_index": 0, "content": "Examination revaluation takes 15 days."},
                {"chunk_index": 1, "content": "Hostel curfew is 10 PM."},
            ],
        }
        assert (
            client.patch(
                f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
                content=json.dumps(payload),
                headers=_n8n_headers(payload),
            ).status_code
            == 200
        )
        assert len(fake_provider.doc_calls) == 1

        # Simulate old model metadata on chunk 0 -> retry must re-embed chunk 0 only
        chunks = KnowledgeRepository(db_session).list_chunks(doc["id"])
        chunks[0].metadata_json = {"embedding_model": "legacy-model", "embedding_dimensions": 768}
        db_session.add(chunks[0])
        db_session.commit()

        assert (
            client.patch(
                f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
                content=json.dumps(payload),
                headers=_n8n_headers(payload),
            ).status_code
            == 200
        )
        assert len(fake_provider.doc_calls) == 2
        assert fake_provider.doc_calls[1] == ["Examination revaluation takes 15 days."]

        # min_similarity=0.8 filters out orthogonal hostel chunk (similarity 0.0)
        search_body = {"query": "revaluation", "top_k": 5, "min_similarity": 0.8}
        res = client.post(
            "/api/v1/internal/knowledge/search",
            content=json.dumps(search_body),
            headers=_n8n_headers(search_body),
        )
        assert res.status_code == 200
        assert res.json()["total_hits"] == 1
        assert res.json()["hits"][0]["chunk_index"] == 0
    finally:
        client.app.dependency_overrides.pop(get_embedding_provider, None)  # type: ignore[attr-defined]


def test_token_budget_includes_title_safety_margin_and_config_bounds() -> None:
    from pydantic import ValidationError as PydanticValidationError

    with pytest.raises(PydanticValidationError, match="gemini_max_input_tokens"):
        Settings(gemini_max_input_tokens=2049)
    with pytest.raises(PydanticValidationError, match="gemini_token_safety_margin"):
        Settings(gemini_max_input_tokens=100, gemini_token_safety_margin=100)
    with pytest.raises(EmbeddingConfigurationError, match="max_input_tokens"):
        GeminiEmbeddingProvider(api_key="dummy", max_input_tokens=3000)

    # Custom token counts per input: title=30, chunk=2000, max=2048, margin=32 -> budget=2016
    class _CountingModels(_FakeGeminiSDKModels):
        def count_tokens(self, *, model: str, contents: str) -> object:
            self.count_calls.append({"model": model, "contents": contents})
            if contents == "Exam Policy Title":
                return SimpleNamespace(total_tokens=30)
            return SimpleNamespace(total_tokens=len(contents))

    # 2000 + 30 = 2030 > 2016 -> rejected before embed_content
    models_over = _CountingModels()
    prov = GeminiEmbeddingProvider(
        api_key="dummy",
        max_input_tokens=2048,
        token_safety_margin=32,
        client=SimpleNamespace(models=models_over),
    )
    with pytest.raises(EmbeddingTokenLimitError, match="including title=30 and margin=32"):
        prov.embed_documents(["x" * 2000], title="Exam Policy Title")
    assert len(models_over.calls) == 0

    # 1986 + 30 = 2016 <= 2016 -> boundary succeeds
    res = prov.embed_documents(["x" * 1986], title="Exam Policy Title")
    assert len(res) == 1
    assert len(models_over.calls) == 1
    assert models_over.calls[0]["config"].auto_truncate is None


def test_atomic_ingestion_rollback_and_stale_concurrency_guard(
    client: TestClient, db_session: Session, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_provider = _FakeEmbeddingProvider()
    client.app.dependency_overrides[get_embedding_provider] = lambda: fake_provider  # type: ignore[attr-defined]
    try:
        admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
        doc = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Atomic Doc", "document_type": "POLICY", "source_uri": "s3://atomic.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc['id']}/approve", headers=admin_hdr)

        # Simulate DB failure on chunk insert -> document status must roll back to PENDING
        orig_add_all = db_session.add_all

        def _fail_add_all(_items: object) -> None:
            raise RuntimeError("Simulated chunk DB failure")

        monkeypatch.setattr(db_session, "add_all", _fail_add_all)
        payload = {
            "ingestion_status": "INDEXED",
            "chunks": [{"chunk_index": 0, "content": "Examination revaluation rule"}],
        }
        with pytest.raises(RuntimeError, match="Simulated chunk DB failure"):
            KnowledgeService(db_session, embedding_provider=fake_provider).update_ingestion_status(
                doc["id"],
                __import__("app.modules.knowledge.schemas", fromlist=["IngestionStatusCallback"]).IngestionStatusCallback(**payload),
            )
        monkeypatch.setattr(db_session, "add_all", orig_add_all)

        db_session.expire_all()
        reloaded = KnowledgeRepository(db_session).get_by_id(doc["id"])
        assert reloaded is not None
        assert reloaded.ingestion_status == IngestionStatus.PENDING
        assert KnowledgeRepository(db_session).list_chunks(doc["id"]) == []

        # Concurrent stale updated_at -> 409 Conflict
        from datetime import datetime, timedelta, timezone
        stale_ts = datetime.now(timezone.utc) - timedelta(minutes=10)
        from app.core.exceptions import ConflictError
        with pytest.raises(ConflictError):
            KnowledgeRepository(db_session).finalize_ingestion(
                document_id=doc["id"],
                expected_updated_at=stale_ts,
                chunks=[],
                ingestion_status=IngestionStatus.INDEXED,
                error_message=None,
            )
    finally:
        client.app.dependency_overrides.pop(get_embedding_provider, None)  # type: ignore[attr-defined]


def test_search_metadata_excludes_internal_keys_and_preserves_document_metadata(
    client: TestClient, db_session: Session, admin_user: User
) -> None:
    fake_provider = _FakeEmbeddingProvider()
    client.app.dependency_overrides[get_embedding_provider] = lambda: fake_provider  # type: ignore[attr-defined]
    try:
        admin_hdr = auth_header(client, "admin@campus.edu", "AdminPass123!")
        doc = client.post(
            "/api/v1/knowledge/documents",
            json={"title": "Metadata Doc", "document_type": "POLICY", "source_uri": "s3://meta.pdf"},
            headers=admin_hdr,
        ).json()
        client.post(f"/api/v1/knowledge/documents/{doc['id']}/approve", headers=admin_hdr)

        payload = {
            "ingestion_status": "INDEXED",
            "chunks": [
                {
                    "chunk_index": 0,
                    "content": "Examination revaluation takes 15 days.",
                    "metadata": {"page": 4, "section": "Exams"},
                }
            ],
        }
        assert (
            client.patch(
                f"/api/v1/internal/knowledge/documents/{doc['id']}/ingestion-status",
                content=json.dumps(payload),
                headers=_n8n_headers(payload),
            ).status_code
            == 200
        )

        # Internal DB retains embedding_model & embedding_dimensions
        stored = KnowledgeRepository(db_session).list_chunks(doc["id"])[0]
        assert stored.metadata_json is not None
        assert stored.metadata_json["embedding_model"] == "gemini-embedding-001"
        assert stored.metadata_json["embedding_dimensions"] == 768
        assert stored.metadata_json["page"] == 4

        # Search response strips internal keys and preserves useful document metadata
        search_body = {"query": "revaluation", "top_k": 5}
        res = client.post(
            "/api/v1/internal/knowledge/search",
            content=json.dumps(search_body),
            headers=_n8n_headers(search_body),
        )
        assert res.status_code == 200
        hit_meta = res.json()["hits"][0]["metadata"]
        assert hit_meta == {"page": 4, "section": "Exams"}
    finally:
        client.app.dependency_overrides.pop(get_embedding_provider, None)  # type: ignore[attr-defined]
