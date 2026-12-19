from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user, verify_n8n_request
from app.modules.auth.models import User
from app.modules.notifications.schemas import DeliveryStatusUpdateRequest, NotificationResponse
from app.modules.notifications.service import NotificationService

router = APIRouter(tags=["Notifications"])


@router.get("/notifications", response_model=list[NotificationResponse])
def list_my_notifications(
    unread_only: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return NotificationService(db).list_my_notifications(current_user.id, unread_only=unread_only)


@router.patch("/notifications/{notification_id}/read", response_model=NotificationResponse)
def mark_notification_read(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return NotificationService(db).mark_as_read(notification_id, current_user.id)


@router.patch(
    "/internal/notifications/{notification_id}/delivery-status",
    response_model=NotificationResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def update_delivery_status(
    notification_id: str,
    payload: DeliveryStatusUpdateRequest,
    db: Session = Depends(get_db),
) -> object:
    return NotificationService(db).update_delivery_status(notification_id, payload.status)
