from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_roles
from app.modules.auth.models import User, UserRole
from app.modules.tickets.models import TicketStatus
from app.modules.tickets.schemas import (
    TicketAssignmentHistoryResponse,
    TicketCreateRequest,
    TicketMessageCreateRequest,
    TicketMessageResponse,
    TicketReopenRequest,
    TicketResponse,
    TicketStatusHistoryResponse,
    TicketStatusUpdateRequest,
    TicketUnclaimRequest,
)
from app.modules.tickets.service import TicketService

router = APIRouter(tags=["Tickets"])


@router.post("/tickets", response_model=TicketResponse, status_code=status.HTTP_201_CREATED)
def create_ticket(
    payload: TicketCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).create_ticket(payload, actor=current_user)


@router.get("/tickets", response_model=list[TicketResponse])
def list_tickets(
    ticket_status: TicketStatus | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return TicketService(db).list_tickets(current_user, status=ticket_status)


@router.get("/tickets/{ticket_id}", response_model=TicketResponse)
def get_ticket(
    ticket_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).get_ticket(ticket_id, current_user)


@router.post("/tickets/{ticket_id}/claim", response_model=TicketResponse)
def claim_ticket(
    ticket_id: str,
    staff_user: User = Depends(require_roles(UserRole.STAFF)),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).claim_ticket(ticket_id, staff_user)


@router.post("/tickets/{ticket_id}/unclaim", response_model=TicketResponse)
def unclaim_ticket(
    ticket_id: str,
    payload: TicketUnclaimRequest,
    actor: User = Depends(require_roles(UserRole.STAFF, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).unclaim_ticket(ticket_id, actor, reason=payload.reason)


@router.patch("/tickets/{ticket_id}/status", response_model=TicketResponse)
def update_ticket_status(
    ticket_id: str,
    payload: TicketStatusUpdateRequest,
    actor: User = Depends(require_roles(UserRole.STAFF, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).update_status(ticket_id, payload.status, actor, reason=payload.reason)


@router.post("/tickets/{ticket_id}/reopen", response_model=TicketResponse)
def reopen_ticket(
    ticket_id: str,
    payload: TicketReopenRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).reopen_ticket(ticket_id, current_user, reason=payload.reason)


@router.get("/tickets/{ticket_id}/messages", response_model=list[TicketMessageResponse])
def list_ticket_messages(
    ticket_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return TicketService(db).list_messages(ticket_id, current_user)


@router.post(
    "/tickets/{ticket_id}/messages",
    response_model=TicketMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_ticket_message(
    ticket_id: str,
    payload: TicketMessageCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return TicketService(db).add_message(ticket_id, current_user, payload)


@router.get("/tickets/{ticket_id}/history/status", response_model=list[TicketStatusHistoryResponse])
def get_ticket_status_history(
    ticket_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return TicketService(db).get_status_history(ticket_id, current_user)


@router.get("/tickets/{ticket_id}/history/assignments", response_model=list[TicketAssignmentHistoryResponse])
def get_ticket_assignment_history(
    ticket_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return TicketService(db).get_assignment_history(ticket_id, current_user)
