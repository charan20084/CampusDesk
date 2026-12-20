from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.modules.knowledge.models import DocumentApprovalStatus, IngestionStatus


class DocumentCreateRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    document_type: str = Field(default="POLICY", max_length=60)
    source_uri: str = Field(..., min_length=1, max_length=500)
    version: int = Field(default=1, ge=1)


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    document_type: str
    source_uri: str
    version: int
    approval_status: DocumentApprovalStatus
    ingestion_status: IngestionStatus
    ingestion_error: str | None
    uploaded_by: str
    approved_by: str | None
    approved_at: datetime | None
    created_at: datetime


class ChunkIngestItem(BaseModel):
    chunk_index: int = Field(..., ge=0)
    content: str = Field(..., min_length=1, max_length=32000)
    metadata: dict | None = None
    embedding: list[float] | None = None


class IngestionStatusCallback(BaseModel):
    ingestion_status: IngestionStatus
    error_message: str | None = None
    chunks: list[ChunkIngestItem] | None = None


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    min_similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=36)
    message_id: str | None = Field(default=None, min_length=1, max_length=36)
    event_id: str | None = Field(default=None, min_length=1, max_length=36)


class KnowledgeSearchHit(BaseModel):
    chunk_id: str
    document_id: str
    document_title: str
    document_type: str
    source_uri: str
    version: int
    chunk_index: int
    content: str
    metadata: dict | None = None
    similarity_score: float


class KnowledgeSearchResponse(BaseModel):
    query: str
    total_hits: int
    hits: list[KnowledgeSearchHit]
    retrieval_receipt: str | None = None
