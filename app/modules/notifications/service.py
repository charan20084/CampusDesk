from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.core.exceptions import ForbiddenError, NotFoundError
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.modules.departments.service import DepartmentService
from app.modules.notifications.models import Notification, NotificationChannel, NotificationStatus
from app.modules.notifications.repository import NotificationRepository


class NotificationService:
    """In-app notification persistence and sanitized n8n outbound dispatch."""

    def __init__(self, db: Session, dispatcher: WorkflowDispatcher | None = None) -> None:
        self.db = db
        self.repo = NotificationRepository(db)
        self.departments = DepartmentService(db)
        self.dispatcher = dispatcher or N8nWebhookDispatcher()

    def notify_ticket_created(
        self,
        ticket_id: str,
        ticket_number: str,
        department_id: str,
        is_sensitive: bool,
    ) -> list[Notification]:
        recipient_ids = self.departments.get_eligible_staff_user_ids(
            department_id=department_id,
            is_sensitive=is_sensitive,
        )
        if not recipient_ids:
            return []

        if is_sensitive:
            title = f"Confidential Ticket Escalation ({ticket_number})"
            message = "A confidential grievance ticket requires restricted review in CampusDesk."
            event_type = "ticket.sensitive_created"
        else:
            title = f"New Department Ticket ({ticket_number})"
            message = f"Ticket {ticket_number} has entered your department queue."
            event_type = "ticket.created"

        return self._create_and_dispatch(
            recipient_user_ids=recipient_ids,
            ticket_id=ticket_id,
            event_type=event_type,
            title=title,
            message=message,
            is_confidential=is_sensitive,
        )

    def notify_ticket_event(
        self,
        recipient_user_ids: list[str],
        ticket_id: str,
        event_type: str,
        title: str,
        message: str,
        is_confidential: bool = False,
    ) -> list[Notification]:
        unique_ids = list(dict.fromkeys(recipient_user_ids))
        if not unique_ids:
            return []
        safe_message = (
            "There is an update on a confidential ticket in CampusDesk."
            if is_confidential
            else message
        )
        return self._create_and_dispatch(
            recipient_user_ids=unique_ids,
            ticket_id=ticket_id,
            event_type=event_type,
            title=title,
            message=safe_message,
            is_confidential=is_confidential,
        )

    def _create_and_dispatch(
        self,
        recipient_user_ids: list[str],
        ticket_id: str,
        event_type: str,
        title: str,
        message: str,
        is_confidential: bool,
    ) -> list[Notification]:
        records = [
            Notification(
                recipient_user_id=uid,
                ticket_id=ticket_id,
                event_type=event_type,
                title=title,
                message=message,
                channel=NotificationChannel.IN_APP,
                status=NotificationStatus.PENDING,
                is_confidential=is_confidential,
            )
            for uid in recipient_user_ids
        ]
        created = self.repo.create_many(records)

        self.dispatcher.dispatch(
            "notification-dispatch",
            {
                "event_type": event_type,
                "ticket_id": ticket_id,
                "is_confidential": is_confidential,
                "title": title,
                "message": message,
                "notifications": [
                    {"notification_id": n.id, "recipient_user_id": n.recipient_user_id}
                    for n in created
                ],
            },
        )
        return created

    def list_my_notifications(self, user_id: str, unread_only: bool = False) -> list[Notification]:
        return self.repo.list_for_user(user_id, unread_only=unread_only)

    def mark_as_read(self, notification_id: str, user_id: str) -> Notification:
        notification = self.repo.get_by_id(notification_id)
        if not notification:
            raise NotFoundError("Notification not found")
        if notification.recipient_user_id != user_id:
            raise ForbiddenError("Cannot modify another user's notification")
        notification.status = NotificationStatus.READ
        if notification.read_at is None:
            notification.read_at = datetime.now(timezone.utc)
        return self.repo.save(notification)

    def update_delivery_status(self, notification_id: str, status: NotificationStatus) -> Notification:
        notification = self.repo.get_by_id(notification_id)
        if not notification:
            raise NotFoundError("Notification not found")
        notification.status = status
        return self.repo.save(notification)
