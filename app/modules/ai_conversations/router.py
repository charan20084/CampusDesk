from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user, verify_n8n_request
from app.modules.ai_conversations.schemas import (
    Agent1ResultPersistRequest,
    Agent1ResultPersistResponse,
    AICallbackRequest,
    AIMessageResponse,
    ConfirmTicketDraftRequest,
    ConversationContextResponse,
    ConversationCreateRequest,
    ConversationResponse,
    MessageClaimRequest,
    MessageClaimResponse,
    MessageQueuedResponse,
    MessageRenewRequest,
    MessageRenewResponse,
    PublicAIMessageResponse,
    SendMessageRequest,
    TicketDraftResponse,
)
from app.modules.ai_conversations.service import ConversationService
from app.modules.auth.models import User

router = APIRouter(tags=["AI Conversations"])


@router.post("/conversations", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return ConversationService(db).create_conversation(current_user.id, title=payload.title)


@router.get("/conversations", response_model=list[ConversationResponse])
def list_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return ConversationService(db).list_conversations(current_user.id)


@router.get("/conversations/{conversation_id}/messages", response_model=list[PublicAIMessageResponse])
def list_messages(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return ConversationService(db).list_messages(conversation_id, current_user.id)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageQueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def send_message(
    conversation_id: str,
    payload: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageQueuedResponse:
    return ConversationService(db).queue_user_message(conversation_id, current_user, payload.content)


@router.get("/conversations/{conversation_id}/drafts", response_model=list[TicketDraftResponse])
def list_ticket_drafts(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return ConversationService(db).list_drafts(conversation_id, current_user.id)


@router.post(
    "/conversations/{conversation_id}/drafts/{draft_id}/confirm",
    response_model=TicketDraftResponse,
)
def confirm_ticket_draft(
    conversation_id: str,
    draft_id: str,
    payload: ConfirmTicketDraftRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return ConversationService(db).confirm_draft_and_create_ticket(
        conversation_id, draft_id, current_user, payload
    )


@router.post(
    "/conversations/{conversation_id}/drafts/{draft_id}/dismiss",
    response_model=TicketDraftResponse,
)
def dismiss_ticket_draft(
    conversation_id: str,
    draft_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> object:
    return ConversationService(db).dismiss_draft(conversation_id, draft_id, current_user.id)


@router.get(
    "/internal/conversations/{conversation_id}/context",
    response_model=ConversationContextResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def get_conversation_context(
    conversation_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> ConversationContextResponse:
    return ConversationService(db).get_conversation_context(conversation_id, limit=limit)


@router.post(
    "/internal/conversations/{conversation_id}/messages/{message_id}/claim",
    response_model=MessageClaimResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def claim_message_for_n8n(
    conversation_id: str,
    message_id: str,
    payload: MessageClaimRequest,
    db: Session = Depends(get_db),
) -> MessageClaimResponse:
    return ConversationService(db).claim_message_for_processing(
        conversation_id=conversation_id,
        message_id=message_id,
        event_id=payload.event_id,
        workflow_execution_id=payload.workflow_execution_id,
    )


@router.post(
    "/internal/conversations/{conversation_id}/messages/{message_id}/renew",
    response_model=MessageRenewResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def renew_message_lease_for_n8n(
    conversation_id: str,
    message_id: str,
    payload: MessageRenewRequest,
    db: Session = Depends(get_db),
) -> MessageRenewResponse:
    return ConversationService(db).renew_message_lease(
        conversation_id=conversation_id,
        message_id=message_id,
        event_id=payload.event_id,
        workflow_execution_id=payload.workflow_execution_id,
        lease_token=payload.lease_token,
    )


@router.post(
    "/internal/conversations/{conversation_id}/messages/{message_id}/agent1-result",
    response_model=Agent1ResultPersistResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def persist_agent1_result_for_n8n(
    conversation_id: str,
    message_id: str,
    payload: Agent1ResultPersistRequest,
    db: Session = Depends(get_db),
) -> Agent1ResultPersistResponse:
    return ConversationService(db).persist_agent1_result(
        conversation_id=conversation_id,
        message_id=message_id,
        payload=payload,
    )


@router.post(
    "/internal/conversations/{conversation_id}/ai-callback",
    response_model=AIMessageResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def n8n_ai_callback(
    conversation_id: str,
    payload: AICallbackRequest,
    db: Session = Depends(get_db),
) -> object:
    return ConversationService(db).handle_n8n_callback(conversation_id, payload)
