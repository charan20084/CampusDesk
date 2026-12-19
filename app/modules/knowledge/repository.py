from __future__ import annotations

import math
from datetime import datetime, timezone
from sqlalchemy import Float, delete, select, text, update
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError

from app.modules.knowledge.models import (
    DocumentApprovalStatus,
    DocumentChunk,
    IngestionStatus,
    KnowledgeDocument,
)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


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

    def list_chunks(self, document_id: str) -> list[DocumentChunk]:
        stmt = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc())
        )
        return list(self.db.scalars(stmt).all())

    def finalize_ingestion(
        self,
        document_id: str,
        expected_updated_at: datetime,
        chunks: list[DocumentChunk] | None,
        ingestion_status: IngestionStatus,
        error_message: str | None,
    ) -> KnowledgeDocument:
        """Atomically update document status and replace chunks in a single transaction."""
        now = datetime.now(timezone.utc)
        try:
            res = self.db.execute(
                update(KnowledgeDocument)
                .where(
                    KnowledgeDocument.id == document_id,
                    KnowledgeDocument.approval_status == DocumentApprovalStatus.APPROVED,
                    KnowledgeDocument.updated_at == expected_updated_at,
                )
                .values(
                    ingestion_status=ingestion_status,
                    ingestion_error=error_message,
                    updated_at=now,
                )
            )
            if (res.rowcount or 0) != 1:
                self.db.rollback()
                raise ConflictError("Knowledge document was modified concurrently during ingestion")

            if chunks is not None:
                self.db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
                if chunks:
                    self.db.add_all(chunks)

            self.db.commit()
            doc = self.get_by_id(document_id)
            assert doc is not None
            return doc
        except Exception:
            self.db.rollback()
            raise

    def search_similar_chunks(
        self,
        query_embedding: list[float],
        top_k: int,
        min_similarity: float | None = None,
    ) -> list[tuple[DocumentChunk, KnowledgeDocument, float]]:
        """Retrieve top_k chunks from APPROVED documents ordered by cosine similarity."""
        dialect_name = self.db.bind.dialect.name if self.db.bind is not None else ""

        if dialect_name == "postgresql":
            vec_literal = "[" + ",".join(str(float(x)) for x in query_embedding) + "]"
            distance_expr = DocumentChunk.embedding.op("<=>", return_type=Float)(
                text("CAST(:qvec AS vector)").bindparams(qvec=vec_literal)
            )
            stmt = (
                select(DocumentChunk, KnowledgeDocument, distance_expr.label("distance"))
                .join(KnowledgeDocument, KnowledgeDocument.id == DocumentChunk.document_id)
                .where(
                    KnowledgeDocument.approval_status == DocumentApprovalStatus.APPROVED,
                    DocumentChunk.embedding.is_not(None),
                )
            )
            if min_similarity is not None:
                stmt = stmt.where(distance_expr <= (1.0 - min_similarity))
            stmt = stmt.order_by(distance_expr.asc()).limit(top_k)
            rows = self.db.execute(stmt).all()
            return [
                (chunk, doc, max(0.0, min(1.0, 1.0 - float(distance))))
                for chunk, doc, distance in rows
            ]

        # SQLite fallback for unit tests
        stmt = (
            select(DocumentChunk, KnowledgeDocument)
            .join(KnowledgeDocument, KnowledgeDocument.id == DocumentChunk.document_id)
            .where(
                KnowledgeDocument.approval_status == DocumentApprovalStatus.APPROVED,
                DocumentChunk.embedding.is_not(None),
            )
        )
        scored: list[tuple[DocumentChunk, KnowledgeDocument, float]] = []
        for chunk, doc in self.db.execute(stmt).all():
            if chunk.embedding is None:
                continue
            sim = _cosine_similarity(query_embedding, list(chunk.embedding))
            if min_similarity is not None and sim < min_similarity:
                continue
            scored.append((chunk, doc, sim))

        scored.sort(key=lambda item: item[2], reverse=True)
        return scored[:top_k]
