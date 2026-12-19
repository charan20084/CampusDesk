from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.departments.models import Department
from app.modules.tickets.models import Ticket, TicketStatus

UNRESOLVED_STATUSES = (
    TicketStatus.OPEN,
    TicketStatus.ASSIGNED,
    TicketStatus.IN_PROGRESS,
    TicketStatus.WAITING_FOR_REQUESTER,
)


class ReportingRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def count_by_status(self, department_id: str | None = None) -> dict[str, int]:
        stmt = select(Ticket.status, func.count(Ticket.id)).group_by(Ticket.status)
        if department_id:
            stmt = stmt.where(Ticket.department_id == department_id)
        rows = self.db.execute(stmt).all()
        return {status.value if hasattr(status, "value") else str(status): int(count) for status, count in rows}

    def count_by_department(self) -> list[tuple[str, str, str, int, int]]:
        departments = list(self.db.scalars(select(Department).order_by(Department.name)).all())
        results: list[tuple[str, str, str, int, int]] = []
        for dept in departments:
            total = self.db.scalar(
                select(func.count(Ticket.id)).where(Ticket.department_id == dept.id)
            ) or 0
            unresolved = self.db.scalar(
                select(func.count(Ticket.id)).where(
                    Ticket.department_id == dept.id,
                    Ticket.status.in_(UNRESOLVED_STATUSES),
                )
            ) or 0
            results.append((dept.id, dept.code, dept.name, int(total), int(unresolved)))
        return results

    def list_unresolved_tickets(self, limit: int = 200) -> list[Ticket]:
        stmt = (
            select(Ticket)
            .where(Ticket.status.in_(UNRESOLVED_STATUSES))
            .order_by(Ticket.created_at.asc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())
