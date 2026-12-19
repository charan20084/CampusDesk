from __future__ import annotations

import secrets
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.modules.auth.models import User, UserRole
from app.modules.auth.repository import UserRepository
from app.modules.departments.service import DepartmentService
from app.modules.notifications.service import NotificationService
from app.modules.tickets.models import (
    AuditLog,
    SensitivityLevel,
    Ticket,
    TicketAssignmentHistory,
    TicketMessage,
    TicketStatus,
    TicketStatusHistory,
)
from app.modules.tickets.repository import TicketRepository
from app.modules.tickets.schemas import TicketCreateRequest, TicketMessageCreateRequest

_ALLOWED_TRANSITIONS: dict[TicketStatus, set[TicketStatus]] = {
    TicketStatus.OPEN: {TicketStatus.ASSIGNED},
    TicketStatus.ASSIGNED: {
        TicketStatus.IN_PROGRESS,
        TicketStatus.WAITING_FOR_REQUESTER,
        TicketStatus.RESOLVED,
        TicketStatus.OPEN,
    },
    TicketStatus.IN_PROGRESS: {TicketStatus.WAITING_FOR_REQUESTER, TicketStatus.RESOLVED},
    TicketStatus.WAITING_FOR_REQUESTER: {TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED},
    TicketStatus.RESOLVED: {TicketStatus.CLOSED, TicketStatus.OPEN, TicketStatus.ASSIGNED},
    TicketStatus.CLOSED: {TicketStatus.OPEN},
}


class TicketService:
    """Authoritative ticket lifecycle, visibility, atomic claiming, and audit logic."""

    def __init__(self, db: Session, dispatcher: WorkflowDispatcher | None = None) -> None:
        self.db = db
        self.repo = TicketRepository(db)
        self.users = UserRepository(db)
        self.departments = DepartmentService(db)
        self.dispatcher = dispatcher or N8nWebhookDispatcher()
        self.notifications = NotificationService(db, dispatcher=self.dispatcher)

    def create_ticket(self, data: TicketCreateRequest, actor: User) -> Ticket:
        if data.idempotency_key:
            existing = self.repo.get_by_idempotency_key(data.idempotency_key)
            if existing:
                return existing

        # Preserve requester_id vs created_by; only Admin may create on behalf of another user
        if data.requester_id and data.requester_id != actor.id:
            if actor.role != UserRole.ADMIN:
                raise ForbiddenError("Only administrators can create tickets on behalf of other users")
            requester = self.users.get_by_id(data.requester_id)
            if not requester:
                raise NotFoundError("Target requester user not found")
            requester_id = requester.id
        else:
            requester_id = actor.id

        category, department = self.departments.validate_category_and_department(
            category_id=data.category_id,
            department_id=data.department_id,
        )

        is_sensitive = data.is_sensitive or category.requires_confidential_handling
        sensitivity_level = SensitivityLevel.CONFIDENTIAL if is_sensitive else SensitivityLevel.STANDARD

        ticket = Ticket(
            ticket_number=self._generate_ticket_number(),
            title=data.title.strip(),
            description=data.description.strip(),
            status=TicketStatus.OPEN,
            priority=data.priority,
            category_id=category.id,
            department_id=department.id,
            requester_id=requester_id,
            created_by=actor.id,
            source_conversation_id=data.source_conversation_id,
            is_sensitive=is_sensitive,
            sensitivity_level=sensitivity_level,
            idempotency_key=data.idempotency_key,
        )
        ticket = self.repo.create(ticket)

        self.repo.add_status_history(
            TicketStatusHistory(
                ticket_id=ticket.id,
                from_status=None,
                to_status=TicketStatus.OPEN.value,
                changed_by=actor.id,
                reason="Ticket created",
            )
        )
        self.repo.add_audit_log(
            AuditLog(
                entity_type="TICKET",
                entity_id=ticket.id,
                action="CREATED",
                actor_id=actor.id,
                details_json={
                    "requester_id": requester_id,
                    "department_id": department.id,
                    "is_sensitive": is_sensitive,
                },
            )
        )

        self.notifications.notify_ticket_created(
            ticket_id=ticket.id,
            ticket_number=ticket.ticket_number,
            department_id=ticket.department_id,
            is_sensitive=ticket.is_sensitive,
        )
        return ticket

    def list_tickets(self, actor: User, status: TicketStatus | None = None) -> list[Ticket]:
        if actor.role in (UserRole.STUDENT, UserRole.FACULTY):
            return self.repo.list_for_requester(actor.id, status=status)
        if actor.role == UserRole.STAFF:
            profile = self.departments.get_staff_profile(actor.id)
            return self.repo.list_for_staff(
                staff_user_id=actor.id,
                department_id=profile.department_id,
                can_handle_sensitive=profile.can_handle_sensitive,
                status=status,
            )
        return self.repo.list_all(status=status)

    def get_ticket(self, ticket_id: str, actor: User) -> Ticket:
        ticket = self.repo.get_by_id(ticket_id)
        if not ticket:
            raise NotFoundError("Ticket not found")
        self._assert_can_view(ticket, actor)
        return ticket

    def claim_ticket(self, ticket_id: str, staff_user: User) -> Ticket:
        if staff_user.role != UserRole.STAFF:
            raise ForbiddenError("Only department staff can claim tickets")

        ticket = self.repo.get_by_id(ticket_id)
        if not ticket:
            raise NotFoundError("Ticket not found")

        profile = self.departments.get_staff_profile(staff_user.id)
        if profile.department_id != ticket.department_id:
            raise ForbiddenError("You can only claim tickets in your assigned department")
        if ticket.is_sensitive and not profile.can_handle_sensitive:
            raise ForbiddenError("You are not cleared to handle confidential tickets")

        if ticket.status != TicketStatus.OPEN or ticket.assigned_staff_id is not None:
            raise ConflictError("Ticket is already claimed or not in OPEN status")

        claimed = self.repo.atomic_claim(ticket.id, staff_user.id, expected_version=ticket.version)
        if not claimed:
            raise ConflictError("Ticket was claimed by another staff member concurrently")

        self.db.expire_all()
        updated = self.repo.get_by_id(ticket.id)
        assert updated is not None

        self.repo.add_assignment_history(
            TicketAssignmentHistory(
                ticket_id=updated.id,
                previous_staff_id=None,
                new_staff_id=staff_user.id,
                assigned_by=staff_user.id,
                action="CLAIMED",
            )
        )
        self.repo.add_status_history(
            TicketStatusHistory(
                ticket_id=updated.id,
                from_status=TicketStatus.OPEN.value,
                to_status=TicketStatus.ASSIGNED.value,
                changed_by=staff_user.id,
                reason="Claimed by staff member",
            )
        )
        self.repo.add_audit_log(
            AuditLog(
                entity_type="TICKET",
                entity_id=updated.id,
                action="CLAIMED",
                actor_id=staff_user.id,
            )
        )
        self.notifications.notify_ticket_event(
            recipient_user_ids=[updated.requester_id],
            ticket_id=updated.id,
            event_type="ticket.assigned",
            title=f"Ticket Assigned ({updated.ticket_number})",
            message=f"Your ticket {updated.ticket_number} has been claimed by a staff member.",
            is_confidential=updated.is_sensitive,
        )
        return updated

    def unclaim_ticket(self, ticket_id: str, actor: User, reason: str) -> Ticket:
        ticket = self.get_ticket(ticket_id, actor)
        if actor.role == UserRole.STAFF and ticket.assigned_staff_id != actor.id:
            raise ForbiddenError("You can only unclaim tickets assigned to you")
        if actor.role not in (UserRole.STAFF, UserRole.ADMIN):
            raise ForbiddenError("Only assigned staff or admins can unclaim tickets")
        if ticket.status not in (TicketStatus.ASSIGNED, TicketStatus.IN_PROGRESS):
            raise ValidationError("Only ASSIGNED or IN_PROGRESS tickets can be unclaimed")

        prev_staff = ticket.assigned_staff_id
        prev_status = ticket.status
        ticket.assigned_staff_id = None
        ticket.status = TicketStatus.OPEN
        ticket.version += 1
        ticket = self.repo.save(ticket)

        self.repo.add_assignment_history(
            TicketAssignmentHistory(
                ticket_id=ticket.id,
                previous_staff_id=prev_staff,
                new_staff_id=None,
                assigned_by=actor.id,
                action="UNCLAIMED",
            )
        )
        self.repo.add_status_history(
            TicketStatusHistory(
                ticket_id=ticket.id,
                from_status=prev_status.value,
                to_status=TicketStatus.OPEN.value,
                changed_by=actor.id,
                reason=reason,
            )
        )
        return ticket

    def update_status(
        self,
        ticket_id: str,
        new_status: TicketStatus,
        actor: User,
        reason: str | None = None,
    ) -> Ticket:
        if actor.role not in (UserRole.STAFF, UserRole.ADMIN):
            raise ForbiddenError("Only staff or administrators can update ticket lifecycle status")

        ticket = self.get_ticket(ticket_id, actor)
        if actor.role == UserRole.STAFF and ticket.assigned_staff_id != actor.id:
            raise ForbiddenError("Staff must claim a ticket before changing its status")

        if new_status == ticket.status:
            return ticket

        allowed = _ALLOWED_TRANSITIONS.get(ticket.status, set())
        if new_status not in allowed:
            raise ValidationError(
                f"Invalid status transition from {ticket.status.value} to {new_status.value}"
            )

        prev_status = ticket.status
        ticket.status = new_status
        ticket.version += 1
        now = datetime.now(timezone.utc)
        if new_status == TicketStatus.RESOLVED:
            ticket.resolved_at = now
        elif new_status == TicketStatus.CLOSED:
            ticket.closed_at = now
        ticket = self.repo.save(ticket)

        self.repo.add_status_history(
            TicketStatusHistory(
                ticket_id=ticket.id,
                from_status=prev_status.value,
                to_status=new_status.value,
                changed_by=actor.id,
                reason=reason,
            )
        )
        self.repo.add_audit_log(
            AuditLog(
                entity_type="TICKET",
                entity_id=ticket.id,
                action="STATUS_CHANGED",
                actor_id=actor.id,
                details_json={"from": prev_status.value, "to": new_status.value, "reason": reason},
            )
        )
        self.notifications.notify_ticket_event(
            recipient_user_ids=[ticket.requester_id],
            ticket_id=ticket.id,
            event_type="ticket.status_changed",
            title=f"Ticket Updated ({ticket.ticket_number})",
            message=f"Ticket {ticket.ticket_number} status changed to {new_status.value}.",
            is_confidential=ticket.is_sensitive,
        )
        return ticket

    def reopen_ticket(self, ticket_id: str, actor: User, reason: str) -> Ticket:
        ticket = self.get_ticket(ticket_id, actor)
        if actor.role in (UserRole.STUDENT, UserRole.FACULTY) and ticket.requester_id != actor.id:
            raise ForbiddenError("You can only reopen your own tickets")

        if ticket.status not in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
            raise ValidationError("Only RESOLVED or CLOSED tickets can be reopened")

        prev_status = ticket.status
        if prev_status == TicketStatus.RESOLVED and ticket.assigned_staff_id is not None:
            target_status = TicketStatus.ASSIGNED
        else:
            target_status = TicketStatus.OPEN
            if ticket.assigned_staff_id is not None:
                self.repo.add_assignment_history(
                    TicketAssignmentHistory(
                        ticket_id=ticket.id,
                        previous_staff_id=ticket.assigned_staff_id,
                        new_staff_id=None,
                        assigned_by=actor.id,
                        action="UNASSIGNED_ON_REOPEN",
                    )
                )
                ticket.assigned_staff_id = None

        ticket.status = target_status
        ticket.resolved_at = None
        ticket.closed_at = None
        ticket.version += 1
        ticket = self.repo.save(ticket)

        self.repo.add_status_history(
            TicketStatusHistory(
                ticket_id=ticket.id,
                from_status=prev_status.value,
                to_status=target_status.value,
                changed_by=actor.id,
                reason=reason,
            )
        )
        self.repo.add_audit_log(
            AuditLog(
                entity_type="TICKET",
                entity_id=ticket.id,
                action="REOPENED",
                actor_id=actor.id,
                details_json={"from": prev_status.value, "to": target_status.value, "reason": reason},
            )
        )
        if ticket.assigned_staff_id:
            self.notifications.notify_ticket_event(
                recipient_user_ids=[ticket.assigned_staff_id],
                ticket_id=ticket.id,
                event_type="ticket.reopened",
                title=f"Ticket Reopened ({ticket.ticket_number})",
                message=f"Ticket {ticket.ticket_number} was reopened: {reason}",
                is_confidential=ticket.is_sensitive,
            )
        return ticket

    def add_message(self, ticket_id: str, actor: User, data: TicketMessageCreateRequest) -> TicketMessage:
        ticket = self.get_ticket(ticket_id, actor)
        if data.is_internal_note and actor.role not in (UserRole.STAFF, UserRole.ADMIN):
            raise ForbiddenError("Only staff or administrators can post internal notes")

        msg = TicketMessage(
            ticket_id=ticket.id,
            sender_id=actor.id,
            sender_role=actor.role.value,
            body=data.body.strip(),
            is_internal_note=data.is_internal_note,
        )
        msg = self.repo.add_message(msg)

        # Notify counterparty on non-internal messages
        if not data.is_internal_note:
            recipients: list[str] = []
            if actor.id == ticket.requester_id and ticket.assigned_staff_id:
                recipients.append(ticket.assigned_staff_id)
            elif actor.id != ticket.requester_id:
                recipients.append(ticket.requester_id)
            if recipients:
                self.notifications.notify_ticket_event(
                    recipient_user_ids=recipients,
                    ticket_id=ticket.id,
                    event_type="ticket.message_added",
                    title=f"New Reply on {ticket.ticket_number}",
                    message=f"A new message was posted on ticket {ticket.ticket_number}.",
                    is_confidential=ticket.is_sensitive,
                )
        return msg

    def list_messages(self, ticket_id: str, actor: User) -> list[TicketMessage]:
        ticket = self.get_ticket(ticket_id, actor)
        include_internal = actor.role in (UserRole.STAFF, UserRole.ADMIN)
        return self.repo.list_messages(ticket.id, include_internal=include_internal)

    def get_status_history(self, ticket_id: str, actor: User) -> list[TicketStatusHistory]:
        ticket = self.get_ticket(ticket_id, actor)
        return self.repo.list_status_history(ticket.id)

    def get_assignment_history(self, ticket_id: str, actor: User) -> list[TicketAssignmentHistory]:
        ticket = self.get_ticket(ticket_id, actor)
        return self.repo.list_assignment_history(ticket.id)

    def _assert_can_view(self, ticket: Ticket, actor: User) -> None:
        if actor.role == UserRole.ADMIN:
            return
        if actor.role in (UserRole.STUDENT, UserRole.FACULTY):
            if ticket.requester_id != actor.id:
                raise ForbiddenError("You can only view your own tickets")
            return
        if actor.role == UserRole.STAFF:
            if ticket.assigned_staff_id == actor.id:
                return
            profile = self.departments.get_staff_profile(actor.id)
            if profile.department_id != ticket.department_id:
                raise ForbiddenError("Ticket belongs to another department")
            if ticket.is_sensitive and not profile.can_handle_sensitive:
                raise ForbiddenError("You are not cleared to view confidential tickets")
            return
        raise ForbiddenError("Access denied")

    @staticmethod
    def _generate_ticket_number() -> str:
        year = datetime.now(timezone.utc).year
        suffix = secrets.token_hex(3).upper()
        return f"CD-{year}-{suffix}"
