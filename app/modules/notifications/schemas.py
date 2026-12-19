from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict

from app.modules.notifications.models import NotificationChannel, NotificationStatus


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    recipient_user_id: str
    ticket_id: str | None
    event_type: str
    title: str
    message: str
    channel: NotificationChannel
    status: NotificationStatus
    is_confidential: bool
    created_at: datetime
    read_at: datetime | None


class DeliveryStatusUpdateRequest(BaseModel):
    status: NotificationStatus
