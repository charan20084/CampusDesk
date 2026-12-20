from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_roles, verify_n8n_request
from app.core.embeddings import EmbeddingProvider, GeminiEmbeddingProvider
from app.modules.auth.models import User, UserRole
from app.modules.knowledge.models import DocumentApprovalStatus, IngestionStatus
from app.modules.knowledge.schemas import (
    DocumentCreateRequest,
    DocumentResponse,
    IngestionStatusCallback,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
)
from app.modules.knowledge.service import KnowledgeService

router = APIRouter(tags=["Knowledge & RAG"])


def get_embedding_provider() -> EmbeddingProvider:
    return GeminiEmbeddingProvider()


@router.post("/knowledge/documents", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
def register_document(
    payload: DocumentCreateRequest,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return KnowledgeService(db).register_document(payload, uploader_id=admin.id)


@router.post("/knowledge/documents/{document_id}/approve", response_model=DocumentResponse)
def approve_document(
    document_id: str,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return KnowledgeService(db).approve_and_trigger_ingestion(document_id, admin_id=admin.id)


@router.post("/knowledge/documents/{document_id}/archive", response_model=DocumentResponse)
def archive_document(
    document_id: str,
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return KnowledgeService(db).archive_document(document_id)


@router.get("/knowledge/documents", response_model=list[DocumentResponse])
def list_documents(
    approval_status: DocumentApprovalStatus | None = None,
    ingestion_status: IngestionStatus | None = None,
    _user: User = Depends(require_roles(UserRole.ADMIN, UserRole.STAFF)),
    db: Session = Depends(get_db),
) -> list:
    return KnowledgeService(db).list_documents(
        approval_status=approval_status,
        ingestion_status=ingestion_status,
    )


@router.get(
    "/internal/knowledge/approved-documents",
    response_model=list[DocumentResponse],
    dependencies=[Depends(verify_n8n_request)],
)
def list_approved_documents_for_n8n(db: Session = Depends(get_db)) -> list:
    return KnowledgeService(db).list_approved_sources()


@router.patch(
    "/internal/knowledge/documents/{document_id}/ingestion-status",
    response_model=DocumentResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def update_ingestion_status(
    document_id: str,
    payload: IngestionStatusCallback,
    db: Session = Depends(get_db),
    embedding_provider: EmbeddingProvider = Depends(get_embedding_provider),
) -> object:
    return KnowledgeService(db, embedding_provider=embedding_provider).update_ingestion_status(
        document_id, payload
    )


@router.post(
    "/internal/knowledge/search",
    response_model=KnowledgeSearchResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def search_knowledge(
    payload: KnowledgeSearchRequest,
    db: Session = Depends(get_db),
    embedding_provider: EmbeddingProvider = Depends(get_embedding_provider),
) -> KnowledgeSearchResponse:
    return KnowledgeService(db, embedding_provider=embedding_provider).search_knowledge(
        query=payload.query,
        top_k=payload.top_k,
        min_similarity=payload.min_similarity,
        conversation_id=payload.conversation_id,
        message_id=payload.message_id,
        event_id=payload.event_id,
    )
