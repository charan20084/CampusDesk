from __future__ import annotations

from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.embeddings import (
    EmbeddingError,
    EmbeddingProvider,
    EmbeddingTokenLimitError,
    GeminiEmbeddingProvider,
)
from app.core.exceptions import AppException, NotFoundError, ValidationError
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.core.security import sign_retrieval_receipt
from app.modules.knowledge.models import (
    DocumentApprovalStatus,
    DocumentChunk,
    IngestionStatus,
    KnowledgeDocument,
)
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.schemas import (
    DocumentCreateRequest,
    IngestionStatusCallback,
    KnowledgeSearchHit,
    KnowledgeSearchResponse,
)


_INTERNAL_METADATA_KEYS = {"embedding_model", "embedding_dimensions"}


def _sanitize_public_chunk_metadata(raw_metadata: dict | None) -> dict | None:
    if not raw_metadata:
        return None
    filtered = {k: v for k, v in raw_metadata.items() if k not in _INTERNAL_METADATA_KEYS}
    return filtered or None


class KnowledgeService:
    """Official college document registry, approval workflow, and RAG search."""

    def __init__(
        self,
        db: Session,
        dispatcher: WorkflowDispatcher | None = None,
        embedding_provider: EmbeddingProvider | None = None,
    ) -> None:
        self.db = db
        self.repo = KnowledgeRepository(db)
        self.dispatcher = dispatcher or N8nWebhookDispatcher()
        self._embedding_provider = embedding_provider

    def _get_embedding_provider(self) -> EmbeddingProvider:
        if self._embedding_provider is None:
            self._embedding_provider = GeminiEmbeddingProvider()
        return self._embedding_provider

    def register_document(self, data: DocumentCreateRequest, uploader_id: str) -> KnowledgeDocument:
        doc = KnowledgeDocument(
            title=data.title.strip(),
            document_type=data.document_type.upper().strip(),
            source_uri=data.source_uri.strip(),
            version=data.version,
            approval_status=DocumentApprovalStatus.DRAFT,
            ingestion_status=IngestionStatus.NOT_STARTED,
            uploaded_by=uploader_id,
        )
        return self.repo.save(doc)

    def approve_and_trigger_ingestion(self, document_id: str, admin_id: str) -> KnowledgeDocument:
        doc = self.get_document(document_id)
        if doc.approval_status == DocumentApprovalStatus.ARCHIVED:
            raise ValidationError("Archived documents cannot be approved")

        doc.approval_status = DocumentApprovalStatus.APPROVED
        doc.approved_by = admin_id
        doc.approved_at = datetime.now(timezone.utc)
        doc.ingestion_status = IngestionStatus.PENDING
        doc.ingestion_error = None
        doc = self.repo.save(doc)

        self.dispatcher.dispatch(
            "knowledge-ingest",
            {
                "document_id": doc.id,
                "title": doc.title,
                "document_type": doc.document_type,
                "source_uri": doc.source_uri,
                "version": doc.version,
            },
        )
        return doc

    def archive_document(self, document_id: str) -> KnowledgeDocument:
        doc = self.get_document(document_id)
        doc.approval_status = DocumentApprovalStatus.ARCHIVED
        return self.repo.save(doc)

    def update_ingestion_status(self, document_id: str, callback: IngestionStatusCallback) -> KnowledgeDocument:
        doc = self.get_document(document_id)
        if doc.approval_status != DocumentApprovalStatus.APPROVED:
            raise ValidationError("Only approved documents may be indexed into RAG")

        doc_id = doc.id
        doc_title = doc.title
        expected_updated_at = doc.updated_at
        chunk_models: list[DocumentChunk] | None = None

        if callback.chunks is not None:
            existing_by_index = {c.chunk_index: c for c in self.repo.list_chunks(doc_id)}
            # Release read transaction before making external Gemini HTTP calls
            self.db.rollback()

            resolved_embeddings: list[list[float] | None] = [item.embedding for item in callback.chunks]
            resolved_metadata: list[dict | None] = [
                dict(item.metadata) if item.metadata is not None else None for item in callback.chunks
            ]
            indices_to_embed: list[int] = []
            texts_to_embed: list[str] = []

            needs_provider = any(e is None for e in resolved_embeddings)
            provider = self._get_embedding_provider() if needs_provider else None

            for idx, item in enumerate(callback.chunks):
                if resolved_embeddings[idx] is not None:
                    continue
                assert provider is not None
                prev = existing_by_index.get(item.chunk_index)
                prev_meta = prev.metadata_json or {} if prev is not None else {}
                if (
                    prev is not None
                    and prev.content == item.content
                    and prev.embedding is not None
                    and len(prev.embedding) == provider.dimensions
                    and prev_meta.get("embedding_model") == provider.model_name
                    and prev_meta.get("embedding_dimensions") == provider.dimensions
                ):
                    resolved_embeddings[idx] = list(prev.embedding)
                    meta = dict(resolved_metadata[idx] or {})
                    meta["embedding_model"] = provider.model_name
                    meta["embedding_dimensions"] = provider.dimensions
                    resolved_metadata[idx] = meta
                else:
                    indices_to_embed.append(idx)
                    texts_to_embed.append(item.content)

            if texts_to_embed:
                assert provider is not None
                try:
                    generated = provider.embed_documents(
                        texts_to_embed,
                        title=doc_title,
                    )
                except EmbeddingTokenLimitError as exc:
                    doc = self.get_document(doc_id)
                    doc.ingestion_status = IngestionStatus.FAILED
                    doc.ingestion_error = str(exc)[:500]
                    self.repo.save(doc)
                    raise ValidationError(str(exc)) from exc
                except EmbeddingError as exc:
                    doc = self.get_document(doc_id)
                    doc.ingestion_status = IngestionStatus.FAILED
                    doc.ingestion_error = str(exc)[:500]
                    self.repo.save(doc)
                    raise AppException(str(exc), status_code=502, code="EMBEDDING_ERROR") from exc

                for pos, emb in zip(indices_to_embed, generated):
                    resolved_embeddings[pos] = emb
                    meta = dict(resolved_metadata[pos] or {})
                    meta["embedding_model"] = provider.model_name
                    meta["embedding_dimensions"] = provider.dimensions
                    resolved_metadata[pos] = meta

            chunk_models = [
                DocumentChunk(
                    document_id=doc_id,
                    chunk_index=item.chunk_index,
                    content=item.content,
                    metadata_json=resolved_metadata[idx],
                    embedding=resolved_embeddings[idx],
                )
                for idx, item in enumerate(callback.chunks)
            ]

        return self.repo.finalize_ingestion(
            document_id=doc_id,
            expected_updated_at=expected_updated_at,
            chunks=chunk_models,
            ingestion_status=callback.ingestion_status,
            error_message=callback.error_message,
        )

    def search_knowledge(
        self,
        query: str,
        top_k: int = 5,
        min_similarity: float | None = None,
        *,
        conversation_id: str | None = None,
        message_id: str | None = None,
        event_id: str | None = None,
    ) -> KnowledgeSearchResponse:
        normalized_query = query.strip()
        if len(normalized_query) < 2:
            raise ValidationError("Search query must contain at least 2 non-whitespace characters")

        if bool(message_id) != bool(event_id):
            raise ValidationError("message_id and event_id must both be provided when requesting a retrieval receipt")

        try:
            query_embedding = self._get_embedding_provider().embed_query(normalized_query)
        except EmbeddingTokenLimitError as exc:
            raise ValidationError(str(exc)) from exc
        except EmbeddingError as exc:
            raise AppException(str(exc), status_code=502, code="EMBEDDING_ERROR") from exc

        rows = self.repo.search_similar_chunks(
            query_embedding=query_embedding,
            top_k=top_k,
            min_similarity=min_similarity,
        )
        hits = [
            KnowledgeSearchHit(
                chunk_id=chunk.id,
                document_id=doc.id,
                document_title=doc.title,
                document_type=doc.document_type,
                source_uri=doc.source_uri,
                version=doc.version,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                metadata=_sanitize_public_chunk_metadata(chunk.metadata_json),
                similarity_score=round(score, 6),
            )
            for chunk, doc, score in rows
        ]
        retrieval_receipt: str | None = None
        if message_id and event_id:
            settings = get_settings()
            now = datetime.now(timezone.utc)
            ttl = max(settings.ai_message_lease_seconds, settings.n8n_signature_ttl_seconds)
            receipt_payload = {
                "v": 1,
                "conversation_id": conversation_id,
                "message_id": message_id,
                "event_id": event_id,
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(seconds=ttl)).timestamp()),
                "hits": [
                    {
                        "chunk_id": h.chunk_id,
                        "document_id": h.document_id,
                        "document_title": h.document_title,
                        "source_uri": h.source_uri,
                        "version": h.version,
                        "chunk_index": h.chunk_index,
                        "similarity_score": h.similarity_score,
                    }
                    for h in hits
                ],
            }
            retrieval_receipt = sign_retrieval_receipt(receipt_payload, settings.n8n_webhook_secret)

        return KnowledgeSearchResponse(
            query=normalized_query,
            total_hits=len(hits),
            hits=hits,
            retrieval_receipt=retrieval_receipt,
        )

    def get_document(self, document_id: str) -> KnowledgeDocument:
        doc = self.repo.get_by_id(document_id)
        if not doc:
            raise NotFoundError("Knowledge document not found")
        return doc

    def list_documents(
        self,
        approval_status: DocumentApprovalStatus | None = None,
        ingestion_status: IngestionStatus | None = None,
    ) -> list[KnowledgeDocument]:
        return self.repo.list_documents(approval_status=approval_status, ingestion_status=ingestion_status)

    def list_approved_sources(self) -> list[KnowledgeDocument]:
        return self.repo.list_approved_documents()
