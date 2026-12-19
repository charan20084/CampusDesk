from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError, ValidationError
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.modules.knowledge.models import (
    DocumentApprovalStatus,
    DocumentChunk,
    IngestionStatus,
    KnowledgeDocument,
)
from app.modules.knowledge.repository import KnowledgeRepository
from app.modules.knowledge.schemas import DocumentCreateRequest, IngestionStatusCallback


class KnowledgeService:
    """Official college document registry, approval workflow, and RAG ingestion coordination."""

    def __init__(self, db: Session, dispatcher: WorkflowDispatcher | None = None) -> None:
        self.db = db
        self.repo = KnowledgeRepository(db)
        self.dispatcher = dispatcher or N8nWebhookDispatcher()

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

        if callback.chunks is not None:
            chunk_models = [
                DocumentChunk(
                    document_id=doc.id,
                    chunk_index=item.chunk_index,
                    content=item.content,
                    metadata_json=item.metadata,
                    embedding=item.embedding,
                )
                for item in callback.chunks
            ]
            self.repo.replace_chunks(doc.id, chunk_models)

        doc.ingestion_status = callback.ingestion_status
        doc.ingestion_error = callback.error_message
        return self.repo.save(doc)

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
