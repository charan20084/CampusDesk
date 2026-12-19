from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.modules.ai_conversations.models import (
    AIConversation,
    AIMessage,
    ConversationStatus,
    MessageSenderType,
    ProcessingStatus,
    TicketDraft,
    TicketDraftStatus,
)
from app.modules.ai_conversations.repository import ConversationRepository
from app.modules.ai_conversations.schemas import (
    AICallbackRequest,
    ConfirmTicketDraftRequest,
    MessageQueuedResponse,
)
from app.modules.auth.models import User
from app.modules.departments.service import DepartmentService


class ConversationService:
    """AI conversation persistence, async n8n queuing, idempotent callbacks, and ticket confirmation."""

    def __init__(self, db: Session, dispatcher: WorkflowDispatcher | None = None) -> None:
        self.db = db
        self.repo = ConversationRepository(db)
        self.departments = DepartmentService(db)
        self.dispatcher = dispatcher or N8nWebhookDispatcher()

    def create_conversation(self, user_id: str, title: str | None = None) -> AIConversation:
        conv = AIConversation(user_id=user_id, title=title)
        return self.repo.save_conversation(conv)

    def list_conversations(self, user_id: str) -> list[AIConversation]:
        return self.repo.list_user_conversations(user_id)

    def get_conversation_for_user(self, conversation_id: str, user_id: str) -> AIConversation:
        conv = self.repo.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")
        if conv.user_id != user_id:
            raise ForbiddenError("You can only access your own AI conversations")
        return conv

    def list_messages(self, conversation_id: str, user_id: str) -> list[AIMessage]:
        self.get_conversation_for_user(conversation_id, user_id)
        return self.repo.list_messages(conversation_id)

    def queue_user_message(
        self,
        conversation_id: str,
        user: User,
        content: str,
    ) -> MessageQueuedResponse:
        conv = self.get_conversation_for_user(conversation_id, user.id)
        if conv.status == ConversationStatus.ARCHIVED:
            raise ValidationError("Cannot send messages to an archived conversation")

        user_msg = AIMessage(
            conversation_id=conv.id,
            sender_type=MessageSenderType.USER,
            content=content.strip(),
            processing_status=ProcessingStatus.PENDING,
        )
        user_msg = self.repo.save_message(user_msg)

        dispatched = self.dispatcher.dispatch(
            "ai-message",
            {
                "conversation_id": conv.id,
                "message_id": user_msg.id,
                "user_id": user.id,
                "user_role": user.role.value,
                "content": user_msg.content,
            },
        )
        if dispatched:
            user_msg.processing_status = ProcessingStatus.PROCESSING
            user_msg = self.repo.save_message(user_msg)

        return MessageQueuedResponse(
            conversation_id=conv.id,
            message_id=user_msg.id,
            processing_status=user_msg.processing_status,
        )

    def handle_n8n_callback(self, conversation_id: str, callback: AICallbackRequest) -> AIMessage:
        conv = self.repo.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")

        user_msg = self.repo.get_message(callback.message_id)
        if not user_msg or user_msg.conversation_id != conv.id:
            raise NotFoundError("Correlation message_id not found in this conversation")

        # Idempotency guard: safely ignore duplicate/retried callbacks once finalized
        if user_msg.processing_status == ProcessingStatus.COMPLETED:
            existing_reply = self.repo.get_assistant_reply_for_parent(user_msg.id)
            return existing_reply or user_msg
        if (
            user_msg.processing_status == ProcessingStatus.FAILED
            and user_msg.workflow_execution_id == callback.workflow_execution_id
        ):
            return user_msg

        user_msg.workflow_execution_id = callback.workflow_execution_id

        if callback.processing_status == ProcessingStatus.FAILED:
            user_msg.processing_status = ProcessingStatus.FAILED
            user_msg.error_message = callback.error_message or "AI workflow execution failed"
            return self.repo.save_message(user_msg)

        if callback.processing_status == ProcessingStatus.PROCESSING:
            user_msg.processing_status = ProcessingStatus.PROCESSING
            return self.repo.save_message(user_msg)

        # COMPLETED callback
        user_msg.processing_status = ProcessingStatus.COMPLETED
        user_msg.error_message = None
        self.repo.save_message(user_msg)

        assistant_msg = self.repo.get_assistant_reply_for_parent(user_msg.id)
        if not assistant_msg:
            source_refs = (
                [ref.model_dump() for ref in callback.source_references]
                if callback.source_references
                else None
            )
            assistant_msg = AIMessage(
                conversation_id=conv.id,
                sender_type=MessageSenderType.ASSISTANT,
                content=callback.assistant_reply or "",
                processing_status=ProcessingStatus.COMPLETED,
                workflow_execution_id=callback.workflow_execution_id,
                parent_message_id=user_msg.id,
                source_references=source_refs,
                analysis_metadata={
                    "intent": callback.intent,
                    "requires_human_intervention": callback.requires_human_intervention,
                    "is_sensitive": callback.is_sensitive,
                    "recommended_category_code": callback.recommended_category_code,
                    "recommended_department_code": callback.recommended_department_code,
                    "missing_information": callback.missing_information or [],
                },
            )
            assistant_msg = self.repo.save_message(assistant_msg)

        # Create a TicketDraft only when human intervention is required (never auto-create a ticket)
        if callback.requires_human_intervention and not self.repo.get_draft_by_source_message(user_msg.id):
            category, department = self.departments.resolve_by_codes(
                callback.recommended_category_code,
                callback.recommended_department_code,
            )
            draft = TicketDraft(
                conversation_id=conv.id,
                source_message_id=user_msg.id,
                user_id=conv.user_id,
                proposed_title=(callback.proposed_title or user_msg.content[:120]).strip(),
                proposed_description=(callback.proposed_description or user_msg.content).strip(),
                recommended_category_id=category.id if category else None,
                recommended_department_id=department.id if department else None,
                is_sensitive=callback.is_sensitive or (category.requires_confidential_handling if category else False),
                status=TicketDraftStatus.PENDING_CONFIRMATION,
            )
            self.repo.save_draft(draft)

        return assistant_msg

    def list_drafts(self, conversation_id: str, user_id: str) -> list[TicketDraft]:
        self.get_conversation_for_user(conversation_id, user_id)
        return self.repo.list_drafts(conversation_id)

    def dismiss_draft(self, conversation_id: str, draft_id: str, user_id: str) -> TicketDraft:
        self.get_conversation_for_user(conversation_id, user_id)
        draft = self.repo.get_draft(draft_id)
        if not draft or draft.conversation_id != conversation_id:
            raise NotFoundError("Ticket draft not found")
        if draft.status != TicketDraftStatus.PENDING_CONFIRMATION:
            raise ConflictError(f"Ticket draft is already {draft.status.value}")
        draft.status = TicketDraftStatus.DISMISSED
        return self.repo.save_draft(draft)

    def confirm_draft_and_create_ticket(
        self,
        conversation_id: str,
        draft_id: str,
        user: User,
        overrides: ConfirmTicketDraftRequest,
    ) -> TicketDraft:
        from app.modules.tickets.schemas import TicketCreateRequest
        from app.modules.tickets.service import TicketService

        conv = self.get_conversation_for_user(conversation_id, user.id)
        draft = self.repo.get_draft(draft_id)
        if not draft or draft.conversation_id != conversation_id:
            raise NotFoundError("Ticket draft not found")
        if draft.status == TicketDraftStatus.CONFIRMED:
            return draft
        if draft.status == TicketDraftStatus.DISMISSED:
            raise ConflictError("Dismissed ticket draft cannot be confirmed")

        category_id = overrides.category_id or draft.recommended_category_id
        if not category_id:
            raise ValidationError("A valid category_id is required to confirm ticket creation")

        ticket_req = TicketCreateRequest(
            title=overrides.title or draft.proposed_title,
            description=overrides.description or draft.proposed_description,
            category_id=category_id,
            priority=overrides.priority or "MEDIUM",
            is_sensitive=draft.is_sensitive,
            source_conversation_id=conv.id,
            idempotency_key=f"draft:{draft.id}",
        )
        ticket = TicketService(self.db, dispatcher=self.dispatcher).create_ticket(
            data=ticket_req,
            actor=user,
        )

        draft.status = TicketDraftStatus.CONFIRMED
        draft.confirmed_ticket_id = ticket.id
        conv.status = ConversationStatus.ESCALATED_TO_TICKET
        self.repo.save_conversation(conv)
        return self.repo.save_draft(draft)
