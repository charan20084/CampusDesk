from __future__ import annotations

from typing import Any
from sqlalchemy import JSON
from sqlalchemy.types import TypeDecorator

try:
    from pgvector.sqlalchemy import Vector as _PgVector  # type: ignore
except ImportError:
    _PgVector = None


class EmbeddingVector(TypeDecorator):
    """Portable vector column type.

    Uses pgvector's VECTOR(dim) on PostgreSQL when pgvector is installed,
    and falls back to JSON arrays for SQLite tests or environments without pgvector.
    """

    impl = JSON
    cache_ok = True

    def __init__(self, dimensions: int = 1536) -> None:
        super().__init__()
        self.dimensions = dimensions

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql" and _PgVector is not None:
            return dialect.type_descriptor(_PgVector(self.dimensions))
        return dialect.type_descriptor(JSON())
