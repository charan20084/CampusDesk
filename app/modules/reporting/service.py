from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.core.exceptions import ForbiddenError
from app.modules.auth.models import User, UserRole
from app.modules.departments.service import DepartmentService
from app.modules.reporting.repository import ReportingRepository, UNRESOLVED_STATUSES
from app.modules.reporting.schemas import (
    DailyUnresolvedItem,
    DailyUnresolvedReportResponse,
    DepartmentTicketSummary,
    OverviewReportResponse,
    StatusCount,
)
from app.modules.tickets.models import TicketStatus


class ReportingService:
    """Read-only reporting and daily unresolved digest generation."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = ReportingRepository(db)
        self.departments = DepartmentService(db)

    def get_overview_report(self) -> OverviewReportResponse:
        counts = self.repo.count_by_status()
        total = sum(counts.values())
        unresolved = sum(counts.get(s.value, 0) for s in UNRESOLVED_STATUSES)
        resolved = counts.get(TicketStatus.RESOLVED.value, 0)
        closed = counts.get(TicketStatus.CLOSED.value, 0)

        by_status = [StatusCount(status=k, count=v) for k, v in sorted(counts.items())]
        by_department = [
            DepartmentTicketSummary(
                department_id=d_id,
                department_code=d_code,
                department_name=d_name,
                total_tickets=d_total,
                unresolved_tickets=d_unresolved,
            )
            for d_id, d_code, d_name, d_total, d_unresolved in self.repo.count_by_department()
        ]
        return OverviewReportResponse(
            total_tickets=total,
            unresolved_tickets=unresolved,
            resolved_tickets=resolved,
            closed_tickets=closed,
            by_status=by_status,
            by_department=by_department,
        )

    def get_department_report(self, department_id: str, actor: User) -> DepartmentTicketSummary:
        dept = self.departments.get_department(department_id)
        if actor.role == UserRole.STAFF:
            profile = self.departments.get_staff_profile(actor.id)
            if profile.department_id != department_id:
                raise ForbiddenError("Staff can only view reports for their own department")
        elif actor.role != UserRole.ADMIN:
            raise ForbiddenError("Insufficient permissions")

        counts = self.repo.count_by_status(department_id=department_id)
        total = sum(counts.values())
        unresolved = sum(counts.get(s.value, 0) for s in UNRESOLVED_STATUSES)
        return DepartmentTicketSummary(
            department_id=dept.id,
            department_code=dept.code,
            department_name=dept.name,
            total_tickets=total,
            unresolved_tickets=unresolved,
        )

    def get_daily_unresolved_report(self) -> DailyUnresolvedReportResponse:
        tickets = self.repo.list_unresolved_tickets()
        items = [
            DailyUnresolvedItem(
                ticket_id=t.id,
                ticket_number=t.ticket_number,
                title="[Confidential Grievance]" if t.is_sensitive else t.title,
                status=t.status.value,
                priority=t.priority.value,
                department_id=t.department_id,
                is_sensitive=t.is_sensitive,
                created_at=t.created_at,
            )
            for t in tickets
        ]
        return DailyUnresolvedReportResponse(
            generated_at=datetime.now(timezone.utc),
            total_unresolved=len(items),
            items=items,
        )
