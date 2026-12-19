from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.knowledge.models import DocumentApprovalStatus, DocumentChunk, IngestionStatus, KnowledgeDocument


class KnowledgeRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, document_id: str) -> KnowledgeDocument | None:
        return self.db.get(KnowledgeDocument, document_id)

    def list_documents(
        self,
        approval_status: DocumentApprovalStatus | None = None,
        ingestion_status: IngestionStatus | None = None,
    ) -> list[KnowledgeDocument]:
        stmt = select(KnowledgeDocument)
        if approval_status is not None:
            stmt = stmt.where(KnowledgeDocument.approval_status == approval_status)
        if ingestion_status is not None:
            stmt = stmt.where(KnowledgeDocument.ingestion_status == ingestion_status)
        return list(self.db.scalars(stmt.order_by(KnowledgeDocument.created_at.desc())).all())

    def list_approved_documents(self) -> list[KnowledgeDocument]:
        return self.list_documents(approval_status=DocumentApprovalStatus.APPROVED)

    def save(self, doc: KnowledgeDocument) -> KnowledgeDocument:
        self.db.add(doc)
        self.db.commit()
        self.db.refresh(doc)
        return doc

    def replace_chunks(self, document_id: str, chunks: list[DocumentChunk]) -> None:
        self.db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        if chunks:
            self.db.add_all(chunks)
        self.db.commit()
