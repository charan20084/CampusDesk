from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel


class StatusCount(BaseModel):
    status: str
    count: int


class DepartmentTicketSummary(BaseModel):
    department_id: str
    department_code: str
    department_name: str
    total_tickets: int
    unresolved_tickets: int


class OverviewReportResponse(BaseModel):
    total_tickets: int
    unresolved_tickets: int
    resolved_tickets: int
    closed_tickets: int
    by_status: list[StatusCount]
    by_department: list[DepartmentTicketSummary]


class DailyUnresolvedItem(BaseModel):
    ticket_id: str
    ticket_number: str
    title: str
    status: str
    priority: str
    department_id: str
    is_sensitive: bool
    created_at: datetime


class DailyUnresolvedReportResponse(BaseModel):
    generated_at: datetime
    total_unresolved: int
    items: list[DailyUnresolvedItem]
