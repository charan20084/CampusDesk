"""Switch DocumentChunk.embedding to 768-dim Gemini vectors and add HNSW index.

Revision ID: 20261219_0004
Revises: 20261219_0003
Create Date: 2026-12-19
"""
from __future__ import annotations

from alembic import op

revision = "20261219_0004"
down_revision = "20261219_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # Preserve all document & chunk rows/IDs/metadata; invalidate incompatible
        # pre-Gemini embeddings and mark affected documents for re-embedding.
        op.execute(
            """
            UPDATE knowledge_documents
            SET ingestion_status = 'PENDING',
                ingestion_error = 'Re-embedding required after migration to 768-dim Gemini embeddings'
            WHERE id IN (
                SELECT DISTINCT document_id FROM document_chunks WHERE embedding IS NOT NULL
            )
            """
        )
        op.execute("UPDATE document_chunks SET embedding = NULL WHERE embedding IS NOT NULL")
        op.execute("ALTER TABLE document_chunks ALTER COLUMN embedding TYPE vector(768)")
        op.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw
            ON document_chunks USING hnsw (embedding vector_cosine_ops)
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw")
        op.execute("UPDATE document_chunks SET embedding = NULL WHERE embedding IS NOT NULL")
        op.execute("ALTER TABLE document_chunks ALTER COLUMN embedding TYPE vector(1536)")
