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
    content: str = Field(..., min_length=1)
    metadata: dict | None = None
    embedding: list[float] | None = None


class IngestionStatusCallback(BaseModel):
    ingestion_status: IngestionStatus
    error_message: str | None = None
    chunks: list[ChunkIngestItem] | None = None
