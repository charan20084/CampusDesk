from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.modules.tickets.models import SensitivityLevel, TicketPriority, TicketStatus


class TicketCreateRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=200)
    description: str = Field(..., min_length=5, max_length=10000)
    category_id: str
    department_id: str | None = None
    priority: TicketPriority = TicketPriority.MEDIUM
    requester_id: str | None = None
    is_sensitive: bool = False
    source_conversation_id: str | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_number: str
    title: str
    description: str
    status: TicketStatus
    priority: TicketPriority
    category_id: str
    department_id: str
    requester_id: str
    created_by: str
    assigned_staff_id: str | None
    source_conversation_id: str | None
    is_sensitive: bool
    sensitivity_level: SensitivityLevel
    version: int
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None


class TicketStatusUpdateRequest(BaseModel):
    status: TicketStatus
    reason: str | None = Field(default=None, max_length=500)


class TicketReopenRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class TicketUnclaimRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class TicketMessageCreateRequest(BaseModel):
    body: str = Field(..., min_length=1, max_length=5000)
    is_internal_note: bool = False


class TicketMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    sender_id: str
    sender_role: str
    body: str
    is_internal_note: bool
    created_at: datetime


class TicketStatusHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    from_status: str | None
    to_status: str
    changed_by: str
    reason: str | None
    created_at: datetime


class TicketAssignmentHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    previous_staff_id: str | None
    new_staff_id: str | None
    assigned_by: str
    action: str
    created_at: datetime
