from __future__ import annotations

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.modules.tickets.models import (
    AuditLog,
    Ticket,
    TicketAssignmentHistory,
    TicketMessage,
    TicketStatus,
    TicketStatusHistory,
)


class TicketRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, ticket_id: str) -> Ticket | None:
        return self.db.get(Ticket, ticket_id)

    def get_by_idempotency_key(self, idempotency_key: str) -> Ticket | None:
        stmt = select(Ticket).where(Ticket.idempotency_key == idempotency_key)
        return self.db.scalar(stmt)

    def list_for_requester(self, requester_id: str, status: TicketStatus | None = None) -> list[Ticket]:
        stmt = select(Ticket).where(Ticket.requester_id == requester_id)
        if status is not None:
            stmt = stmt.where(Ticket.status == status)
        return list(self.db.scalars(stmt.order_by(Ticket.created_at.desc())).all())

    def list_for_staff(
        self,
        staff_user_id: str,
        department_id: str,
        can_handle_sensitive: bool,
        status: TicketStatus | None = None,
    ) -> list[Ticket]:
        dept_condition = Ticket.department_id == department_id
        if not can_handle_sensitive:
            dept_condition = and_(dept_condition, Ticket.is_sensitive == False)  # noqa: E712

        stmt = select(Ticket).where(
            or_(
                Ticket.assigned_staff_id == staff_user_id,
                dept_condition,
            )
        )
        if status is not None:
            stmt = stmt.where(Ticket.status == status)
        return list(self.db.scalars(stmt.order_by(Ticket.created_at.desc())).all())

    def list_all(
        self,
        status: TicketStatus | None = None,
        department_id: str | None = None,
    ) -> list[Ticket]:
        stmt = select(Ticket)
        if status is not None:
            stmt = stmt.where(Ticket.status == status)
        if department_id is not None:
            stmt = stmt.where(Ticket.department_id == department_id)
        return list(self.db.scalars(stmt.order_by(Ticket.created_at.desc())).all())

    def create(self, ticket: Ticket) -> Ticket:
        self.db.add(ticket)
        self.db.commit()
        self.db.refresh(ticket)
        return ticket

    def save(self, ticket: Ticket) -> Ticket:
        self.db.add(ticket)
        self.db.commit()
        self.db.refresh(ticket)
        return ticket

    def atomic_claim(self, ticket_id: str, staff_user_id: str, expected_version: int) -> bool:
        """Atomically claim an OPEN unassigned ticket. Returns True only if this call succeeded."""
        stmt = (
            update(Ticket)
            .where(
                Ticket.id == ticket_id,
                Ticket.status == TicketStatus.OPEN,
                Ticket.assigned_staff_id.is_(None),
                Ticket.version == expected_version,
            )
            .values(
                assigned_staff_id=staff_user_id,
                status=TicketStatus.ASSIGNED,
                version=expected_version + 1,
            )
        )
        result = self.db.execute(stmt)
        self.db.commit()
        return (result.rowcount or 0) == 1

    def add_message(self, message: TicketMessage) -> TicketMessage:
        self.db.add(message)
        self.db.commit()
        self.db.refresh(message)
        return message

    def list_messages(self, ticket_id: str, include_internal: bool) -> list[TicketMessage]:
        stmt = select(TicketMessage).where(TicketMessage.ticket_id == ticket_id)
        if not include_internal:
            stmt = stmt.where(TicketMessage.is_internal_note == False)  # noqa: E712
        return list(self.db.scalars(stmt.order_by(TicketMessage.created_at.asc())).all())

    def add_status_history(self, record: TicketStatusHistory) -> TicketStatusHistory:
        self.db.add(record)
        self.db.commit()
        return record

    def list_status_history(self, ticket_id: str) -> list[TicketStatusHistory]:
        stmt = (
            select(TicketStatusHistory)
            .where(TicketStatusHistory.ticket_id == ticket_id)
            .order_by(TicketStatusHistory.created_at.asc())
        )
        return list(self.db.scalars(stmt).all())

    def add_assignment_history(self, record: TicketAssignmentHistory) -> TicketAssignmentHistory:
        self.db.add(record)
        self.db.commit()
        return record

    def list_assignment_history(self, ticket_id: str) -> list[TicketAssignmentHistory]:
        stmt = (
            select(TicketAssignmentHistory)
            .where(TicketAssignmentHistory.ticket_id == ticket_id)
            .order_by(TicketAssignmentHistory.created_at.asc())
        )
        return list(self.db.scalars(stmt).all())

    def add_audit_log(self, log: AuditLog) -> AuditLog:
        self.db.add(log)
        self.db.commit()
        return log
