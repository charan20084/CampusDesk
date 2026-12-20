from __future__ import annotations

from datetime import datetime, timezone
import hmac
import logging
import uuid
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppException, ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.core.security import verify_retrieval_receipt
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
    Agent1ResultPersistRequest,
    Agent1ResultPersistResponse,
    AICallbackRequest,
    ConfirmTicketDraftRequest,
    ContextMessageItem,
    ContextRequester,
    ConversationContextResponse,
    MessageClaimResponse,
    MessageQueuedResponse,
    MessageRenewResponse,
    PendingClarificationContext,
    TicketDraftResponse,
)
from app.modules.auth.models import User
from app.modules.auth.repository import UserRepository
from app.modules.departments.service import DepartmentService
from app.modules.knowledge.models import DocumentApprovalStatus

_SAFE_CONFIDENTIAL_FALLBACK_REPLY = (
    "Your request involves sensitive matters and requires confidential handling. "
    "Please contact the designated confidential grievance office or campus administrator directly for assistance."
)


logger = logging.getLogger(__name__)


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
        if conv.status in (ConversationStatus.ARCHIVED, ConversationStatus.ESCALATED_TO_TICKET):
            raise ValidationError(f"Cannot send messages to a {conv.status.value} conversation")

        resume_from_clarification = conv.status == ConversationStatus.AWAITING_CLARIFICATION

        settings = get_settings()
        event_id = str(uuid.uuid4())
        user_msg = AIMessage(
            conversation_id=conv.id,
            sender_type=MessageSenderType.USER,
            content=content.strip(),
            processing_status=ProcessingStatus.PENDING,
            requires_claim_lease=True,
        )
        outbox_event = OutboxEvent(
            id=event_id,
            event_type="ai.message.queued",
            aggregate_type="AI_MESSAGE",
            aggregate_id="",
            payload={
                "event_id": event_id,
                "idempotency_key": event_id,
                "conversation_id": conv.id,
                "user_id": user.id,
                "user_role": user.role.value,
                "content": user_msg.content,
            },
            status=OutboxStatus.PENDING,
            max_attempts=settings.outbox_max_attempts,
        )
        user_msg = self.repo.create_message_with_outbox(
            user_msg,
            outbox_event,
            resume_from_clarification=resume_from_clarification,
        )
        logger.info(
            "outbox.event_created event_id=%s event_type=%s aggregate_id=%s conversation_id=%s",
            event_id,
            outbox_event.event_type,
            user_msg.id,
            conv.id,
        )

        return MessageQueuedResponse(
            conversation_id=conv.id,
            message_id=user_msg.id,
            processing_status=user_msg.processing_status,
        )

    def get_conversation_context(self, conversation_id: str, limit: int = 20) -> ConversationContextResponse:
        conv = self.repo.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")

        requester = UserRepository(self.db).get_by_id(conv.user_id)
        if not requester:
            raise NotFoundError("Conversation requester not found")

        first_msg = self.repo.get_first_user_message(conv.id)
        recent_messages = self.repo.list_messages(conv.id, limit=limit)
        drafts = self.repo.list_drafts(conv.id)
        latest_draft = TicketDraftResponse.model_validate(drafts[0]) if drafts else None

        clarification_attempt_count = self.repo.count_clarification_attempts(conv.id)
        clarification = PendingClarificationContext(
            is_awaiting_clarification=False,
            clarification_attempt_count=clarification_attempt_count,
        )
        if conv.status == ConversationStatus.AWAITING_CLARIFICATION:
            latest_assistant = next(
                (m for m in reversed(recent_messages) if m.sender_type == MessageSenderType.ASSISTANT),
                None,
            )
            meta = (latest_assistant.analysis_metadata or {}) if latest_assistant else {}
            clarification = PendingClarificationContext(
                is_awaiting_clarification=True,
                clarification_attempt_count=clarification_attempt_count,
                clarification_questions=list(meta.get("clarification_questions") or []),
                missing_information=list(meta.get("missing_information") or []),
            )

        return ConversationContextResponse(
            conversation_id=conv.id,
            status=conv.status,
            requester=ContextRequester(user_id=requester.id, role=requester.role.value),
            original_user_request=first_msg.content if first_msg else None,
            messages=[ContextMessageItem.model_validate(m) for m in recent_messages],
            pending_clarification=clarification,
            ticket_draft=latest_draft,
        )

    def claim_message_for_processing(
        self,
        conversation_id: str,
        message_id: str,
        event_id: str,
        workflow_execution_id: str,
    ) -> MessageClaimResponse:
        settings = get_settings()
        claimed = self.repo.claim_message_for_processing(
            conversation_id=conversation_id,
            message_id=message_id,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_seconds=settings.ai_message_lease_seconds,
        )
        assert claimed.lease_token is not None
        assert claimed.lease_expires_at is not None
        assert claimed.workflow_execution_id is not None
        return MessageClaimResponse(
            message_id=claimed.id,
            conversation_id=claimed.conversation_id,
            workflow_execution_id=claimed.workflow_execution_id,
            lease_token=claimed.lease_token,
            lease_expires_at=claimed.lease_expires_at,
            processing_status=claimed.processing_status,
        )

    def renew_message_lease(
        self,
        conversation_id: str,
        message_id: str,
        event_id: str,
        workflow_execution_id: str,
        lease_token: str,
    ) -> MessageRenewResponse:
        settings = get_settings()
        renewed = self.repo.renew_message_lease(
            conversation_id=conversation_id,
            message_id=message_id,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_token=lease_token,
            lease_seconds=settings.ai_message_lease_seconds,
            max_lease_renewals=settings.ai_message_max_lease_renewals,
        )
        assert renewed.lease_expires_at is not None
        assert renewed.workflow_execution_id is not None
        return MessageRenewResponse(
            message_id=renewed.id,
            conversation_id=renewed.conversation_id,
            workflow_execution_id=renewed.workflow_execution_id,
            lease_expires_at=renewed.lease_expires_at,
            lease_renewed_count=renewed.lease_renewed_count,
            processing_status=renewed.processing_status,
        )

    def persist_agent1_result(
        self,
        *,
        conversation_id: str,
        message_id: str,
        payload: Agent1ResultPersistRequest,
    ) -> Agent1ResultPersistResponse:
        _, persisted_is_sensitive, already_persisted = self.repo.persist_agent1_result(
            conversation_id=conversation_id,
            message_id=message_id,
            event_id=payload.event_id,
            workflow_execution_id=payload.workflow_execution_id,
            lease_token=payload.lease_token,
            is_sensitive=payload.is_sensitive,
            primary_request_type=payload.primary_request_type,
            intent=payload.intent,
            intent_confidence=payload.intent_confidence,
            multiple_requests_detected=payload.multiple_requests_detected,
            needs_clarification=payload.needs_clarification,
        )
        return Agent1ResultPersistResponse(
            message_id=message_id,
            conversation_id=conversation_id,
            event_id=payload.event_id,
            workflow_execution_id=payload.workflow_execution_id,
            persisted_is_sensitive=persisted_is_sensitive,
            already_persisted=already_persisted,
        )

    def handle_n8n_callback(self, conversation_id: str, callback: AICallbackRequest) -> AIMessage:
        conv = self.repo.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")
        if conv.status in (ConversationStatus.ARCHIVED, ConversationStatus.ESCALATED_TO_TICKET):
            raise ValidationError(f"Cannot process AI callback for a {conv.status.value} conversation")

        user_msg = self.repo.get_message(callback.message_id)
        if not user_msg or user_msg.conversation_id != conv.id:
            raise NotFoundError("Correlation message_id not found in this conversation")
        if user_msg.sender_type != MessageSenderType.USER:
            raise ValidationError("AI callback message_id must reference a USER message")

        if callback.processing_status == ProcessingStatus.PENDING:
            raise ValidationError("AI callback cannot transition a message back to PENDING")

        now = datetime.now(timezone.utc)
        require_lease = bool(user_msg.requires_claim_lease)

        if require_lease:
            if not callback.event_id or not callback.lease_token:
                raise AppException(
                    "event_id and lease_token are required for lease-protected callbacks",
                    status_code=422,
                    code="LEASE_FIELDS_REQUIRED",
                )
            event = self.db.get(OutboxEvent, callback.event_id)
            if not event:
                raise NotFoundError("OutboxEvent not found")
            if event.aggregate_type != "AI_MESSAGE" or event.aggregate_id != user_msg.id:
                raise ValidationError("OutboxEvent does not match the target AIMessage")
            if user_msg.current_outbox_event_id != callback.event_id:
                raise AppException(
                    "OutboxEvent is stale for this AIMessage",
                    status_code=409,
                    code="STALE_OUTBOX_EVENT",
                )

            if user_msg.processing_status == ProcessingStatus.COMPLETED:
                if callback.processing_status != ProcessingStatus.COMPLETED:
                    raise ConflictError("Cannot transition a COMPLETED message to a non-COMPLETED status")
                self._assert_lease_matches_for_idempotent_replay(user_msg, callback)
                existing_reply = self.repo.get_assistant_reply_for_parent(user_msg.id)
                return existing_reply or user_msg

            if user_msg.processing_status == ProcessingStatus.FAILED:
                if callback.processing_status == ProcessingStatus.FAILED:
                    self._assert_lease_matches_for_idempotent_replay(user_msg, callback)
                    return user_msg
                raise ConflictError("Cannot transition a FAILED message without a new user message")

            self._assert_active_lease_for_callback(user_msg, callback, now=now)
        else:
            # Legacy compatibility path for pre-migration messages (requires_claim_lease=False)
            if callback.lease_token is not None or user_msg.lease_token is not None:
                raise AppException(
                    "Lease token is not valid for legacy message",
                    status_code=409,
                    code="INVALID_LEASE_TOKEN",
                )
            if user_msg.processing_status == ProcessingStatus.COMPLETED:
                if callback.processing_status != ProcessingStatus.COMPLETED:
                    raise ConflictError("Cannot transition a COMPLETED message to a non-COMPLETED status")
                existing_reply = self.repo.get_assistant_reply_for_parent(user_msg.id)
                return existing_reply or user_msg

            if user_msg.processing_status == ProcessingStatus.FAILED:
                if (
                    callback.processing_status == ProcessingStatus.FAILED
                    and user_msg.workflow_execution_id == callback.workflow_execution_id
                ):
                    return user_msg
                raise ConflictError("Cannot transition a FAILED message without a new user message")

        if callback.processing_status == ProcessingStatus.FAILED:
            claimed = self.repo.mark_message_failed_if_active(
                user_msg.id,
                workflow_execution_id=callback.workflow_execution_id,
                error_message=callback.error_message or "AI workflow execution failed",
                require_lease=require_lease,
                event_id=callback.event_id,
                lease_token=callback.lease_token,
            )
            if claimed:
                self.db.expire(user_msg)
                return self.repo.get_message(user_msg.id) or user_msg
            refreshed = self.repo.get_message(user_msg.id)
            if (
                refreshed
                and refreshed.processing_status == ProcessingStatus.FAILED
                and refreshed.workflow_execution_id == callback.workflow_execution_id
                and (
                    not require_lease
                    or (
                        refreshed.current_outbox_event_id == callback.event_id
                        and refreshed.lease_token is not None
                        and callback.lease_token is not None
                        and hmac.compare_digest(refreshed.lease_token, callback.lease_token)
                    )
                )
            ):
                return refreshed
            if require_lease and refreshed:
                self._raise_fencing_conflict(refreshed, callback, now=now)
            raise ConflictError("Message was finalized concurrently")

        if callback.processing_status == ProcessingStatus.PROCESSING:
            if require_lease:
                return user_msg
            user_msg.workflow_execution_id = callback.workflow_execution_id
            self.repo.mark_message_processing_if_pending(user_msg.id)
            return self.repo.get_message(user_msg.id) or user_msg

        # COMPLETED callback: prepare assistant message & optional draft, then commit atomically
        source_refs = self._validate_and_enrich_citations(
            user_msg=user_msg,
            callback=callback,
            require_lease=require_lease,
            now=now,
        )

        persisted_agent1_is_sensitive = bool(
            (user_msg.analysis_metadata or {}).get("agent1_result", {}).get("is_sensitive", False)
        )
        effective_is_sensitive = persisted_agent1_is_sensitive or bool(callback.is_sensitive)

        effective_reply = callback.assistant_reply or ""
        effective_requires_human_intervention = (
            False if callback.needs_clarification else callback.requires_human_intervention
        )
        effective_answer_status = callback.answer_status
        confidential_routing_error: str | None = None

        draft: TicketDraft | None = None
        if not callback.needs_clarification and callback.requires_human_intervention:
            if effective_is_sensitive:
                category, department, routing_error = self._resolve_confidential_escalation(
                    callback.recommended_category_code,
                    callback.recommended_department_code,
                )
                if routing_error is not None or category is None or department is None:
                    draft = None
                    effective_requires_human_intervention = False
                    effective_answer_status = "CONFIDENTIAL_ROUTE_UNAVAILABLE"
                    confidential_routing_error = routing_error or "INVALID_OR_INACTIVE_CONFIDENTIAL_ROUTE"
                    effective_reply = _SAFE_CONFIDENTIAL_FALLBACK_REPLY
                else:
                    draft = TicketDraft(
                        conversation_id=conv.id,
                        source_message_id=user_msg.id,
                        user_id=conv.user_id,
                        proposed_title=(callback.proposed_title or user_msg.content[:120]).strip(),
                        proposed_description=(callback.proposed_description or user_msg.content).strip(),
                        recommended_category_id=category.id,
                        recommended_department_id=department.id,
                        is_sensitive=True,
                        status=TicketDraftStatus.PENDING_CONFIRMATION,
                    )
            else:
                category, department = self.departments.resolve_by_codes(
                    callback.recommended_category_code,
                    callback.recommended_department_code,
                )
                if category and category.requires_confidential_handling:
                    effective_is_sensitive = True
                    _, _, routing_error = self._resolve_confidential_escalation(
                        category.code,
                        department.code if department else callback.recommended_department_code,
                    )
                    if routing_error is not None:
                        draft = None
                        effective_requires_human_intervention = False
                        effective_answer_status = "CONFIDENTIAL_ROUTE_UNAVAILABLE"
                        confidential_routing_error = routing_error
                        effective_reply = _SAFE_CONFIDENTIAL_FALLBACK_REPLY
                    else:
                        draft = TicketDraft(
                            conversation_id=conv.id,
                            source_message_id=user_msg.id,
                            user_id=conv.user_id,
                            proposed_title=(callback.proposed_title or user_msg.content[:120]).strip(),
                            proposed_description=(callback.proposed_description or user_msg.content).strip(),
                            recommended_category_id=category.id if category else None,
                            recommended_department_id=department.id if department else None,
                            is_sensitive=True,
                            status=TicketDraftStatus.PENDING_CONFIRMATION,
                        )
                else:
                    draft = TicketDraft(
                        conversation_id=conv.id,
                        source_message_id=user_msg.id,
                        user_id=conv.user_id,
                        proposed_title=(callback.proposed_title or user_msg.content[:120]).strip(),
                        proposed_description=(callback.proposed_description or user_msg.content).strip(),
                        recommended_category_id=category.id if category else None,
                        recommended_department_id=department.id if department else None,
                        is_sensitive=False,
                        status=TicketDraftStatus.PENDING_CONFIRMATION,
                    )

        analysis_meta: dict[str, object] = {
            "intent": callback.intent,
            "primary_request_type": callback.primary_request_type,
            "intent_confidence": callback.intent_confidence,
            "extracted_fields": callback.extracted_fields,
            "multiple_requests_detected": callback.multiple_requests_detected,
            "needs_clarification": callback.needs_clarification,
            "clarification_questions": callback.clarification_questions or [],
            "requires_human_intervention": effective_requires_human_intervention,
            "is_sensitive": effective_is_sensitive,
            "agent1_is_sensitive": persisted_agent1_is_sensitive,
            "recommended_category_code": callback.recommended_category_code,
            "recommended_department_code": callback.recommended_department_code,
            "missing_information": callback.missing_information or [],
        }
        if effective_answer_status is not None:
            analysis_meta["answer_status"] = effective_answer_status
        if callback.can_answer is not None:
            analysis_meta["can_answer"] = callback.can_answer
        if callback.evidence_sufficiency is not None:
            analysis_meta["evidence_sufficiency"] = callback.evidence_sufficiency
        if callback.evidence_confidence is not None:
            analysis_meta["evidence_confidence"] = callback.evidence_confidence
        if callback.evidence_conflict_detected:
            analysis_meta["evidence_conflict_detected"] = True
        if callback.conflicting_document_ids:
            analysis_meta["conflicting_document_ids"] = callback.conflicting_document_ids
        if callback.proposed_priority is not None:
            analysis_meta["proposed_priority"] = callback.proposed_priority
        if confidential_routing_error is not None:
            analysis_meta["confidential_routing_error"] = confidential_routing_error

        assistant_msg = AIMessage(
            conversation_id=conv.id,
            sender_type=MessageSenderType.ASSISTANT,
            content=effective_reply,
            processing_status=ProcessingStatus.COMPLETED,
            workflow_execution_id=callback.workflow_execution_id,
            parent_message_id=user_msg.id,
            source_references=source_refs,
            analysis_metadata=analysis_meta,
        )

        target_conv_status = (
            ConversationStatus.AWAITING_CLARIFICATION
            if callback.needs_clarification
            else ConversationStatus.ACTIVE
        )

        won, saved_assistant = self.repo.finalize_completed_callback(
            conversation_id=conv.id,
            user_message_id=user_msg.id,
            workflow_execution_id=callback.workflow_execution_id,
            assistant_msg=assistant_msg,
            target_conversation_status=target_conv_status,
            draft=draft,
            require_lease=require_lease,
            event_id=callback.event_id,
            lease_token=callback.lease_token,
        )
        if won and saved_assistant is not None:
            return saved_assistant

        # Another concurrent callback finalized this message first -> return idempotently only if same execution
        refreshed = self.repo.get_message(user_msg.id)
        if refreshed and refreshed.processing_status == ProcessingStatus.COMPLETED:
            if require_lease:
                self._assert_lease_matches_for_idempotent_replay(refreshed, callback)
            existing_reply = self.repo.get_assistant_reply_for_parent(user_msg.id)
            return existing_reply or refreshed
        if require_lease and refreshed:
            self._raise_fencing_conflict(refreshed, callback, now=now)
        raise ConflictError("Message was finalized concurrently with a non-COMPLETED status")

    def _validate_and_enrich_citations(
        self,
        *,
        user_msg: AIMessage,
        callback: AICallbackRequest,
        require_lease: bool,
        now: datetime,
    ) -> list[dict] | None:
        if not callback.source_references:
            return None
        if not require_lease:
            # Legacy pre-migration messages (requires_claim_lease=False) without receipt/chunk_id
            # keep compatibility, but any receipt or chunk_id still enforces full provenance.
            if callback.retrieval_receipt is None and all(
                ref.chunk_id is None for ref in callback.source_references
            ):
                return [
                    {
                        "document_id": ref.document_id,
                        "title": ref.title,
                        "chunk_index": ref.chunk_index,
                        "excerpt": ref.excerpt,
                    }
                    for ref in callback.source_references
                ]

        if not callback.retrieval_receipt:
            raise AppException(
                "retrieval_receipt is required when source_references are provided",
                status_code=422,
                code="RETRIEVAL_RECEIPT_REQUIRED",
            )

        settings = get_settings()
        try:
            receipt = verify_retrieval_receipt(
                callback.retrieval_receipt,
                settings.n8n_webhook_secret,
                now=now,
            )
        except ValueError as exc:
            raise AppException(
                str(exc),
                status_code=422,
                code="INVALID_RETRIEVAL_RECEIPT",
            ) from exc

        if receipt.get("message_id") != user_msg.id or receipt.get("event_id") != callback.event_id:
            raise AppException(
                "Retrieval receipt does not match target message or event",
                status_code=422,
                code="RETRIEVAL_RECEIPT_MISMATCH",
            )
        receipt_conv_id = receipt.get("conversation_id")
        if receipt_conv_id is not None and receipt_conv_id != user_msg.conversation_id:
            raise AppException(
                "Retrieval receipt does not match target conversation",
                status_code=422,
                code="RETRIEVAL_RECEIPT_MISMATCH",
            )

        receipt_hits: dict[tuple[str, str], dict] = {}
        for item in receipt.get("hits") or []:
            if isinstance(item, dict) and item.get("chunk_id") and item.get("document_id"):
                receipt_hits[(str(item["chunk_id"]), str(item["document_id"]))] = item

        chunk_ids: list[str] = []
        for ref in callback.source_references:
            if not ref.chunk_id:
                raise AppException(
                    "chunk_id is required for verified citations",
                    status_code=422,
                    code="UNVERIFIED_CITATION",
                )
            chunk_ids.append(ref.chunk_id)

        db_chunks = self.repo.get_chunks_with_documents(chunk_ids)
        enriched: list[dict] = []
        for ref in callback.source_references:
            assert ref.chunk_id is not None
            hit = receipt_hits.get((ref.chunk_id, ref.document_id))
            if hit is None:
                raise AppException(
                    "Cited chunk/document was not present in the retrieval receipt",
                    status_code=422,
                    code="UNVERIFIED_CITATION",
                )
            chunk_doc = db_chunks.get(ref.chunk_id)
            if chunk_doc is None:
                raise AppException(
                    "Cited chunk does not exist",
                    status_code=422,
                    code="UNAPPROVED_OR_MISSING_CITATION",
                )
            chunk, doc = chunk_doc
            if chunk.document_id != ref.document_id:
                raise AppException(
                    "Cited chunk does not belong to the specified document",
                    status_code=422,
                    code="CHUNK_DOCUMENT_MISMATCH",
                )
            if doc.approval_status != DocumentApprovalStatus.APPROVED:
                raise AppException(
                    "Cited document is not approved",
                    status_code=422,
                    code="UNAPPROVED_OR_MISSING_CITATION",
                )
            clean_excerpt: str | None = None
            if ref.excerpt is not None and ref.excerpt.strip():
                norm_excerpt = " ".join(ref.excerpt.split())
                norm_content = " ".join(chunk.content.split())
                if norm_excerpt not in norm_content:
                    raise AppException(
                        "Cited excerpt does not match chunk content",
                        status_code=422,
                        code="FABRICATED_EXCERPT",
                    )
                clean_excerpt = ref.excerpt.strip()

            enriched.append(
                {
                    "chunk_id": chunk.id,
                    "document_id": doc.id,
                    "title": hit.get("document_title", doc.title),
                    "chunk_index": hit.get("chunk_index", chunk.chunk_index),
                    "source_uri": hit.get("source_uri", doc.source_uri),
                    "version": hit.get("version", doc.version),
                    "similarity_score": hit.get("similarity_score"),
                    "excerpt": clean_excerpt,
                }
            )
        return enriched

    def _resolve_confidential_escalation(
        self,
        category_code: str | None,
        department_code: str | None,
    ) -> tuple[object | None, object | None, str | None]:
        if not category_code or not category_code.strip():
            return None, None, "MISSING_CONFIDENTIAL_CATEGORY"

        category = self.departments.categories.get_by_code(category_code.strip().upper())
        if not category or not category.is_active:
            return None, None, "INACTIVE_OR_MISSING_CONFIDENTIAL_CATEGORY"
        if not category.requires_confidential_handling:
            return None, None, "NON_CONFIDENTIAL_CATEGORY"

        department = self.departments.departments.get_by_id(category.department_id)
        if not department or not department.is_active:
            return None, None, "INACTIVE_OR_MISSING_CONFIDENTIAL_DEPARTMENT"
        if not department.is_confidential_handler:
            return None, None, "NON_CONFIDENTIAL_DEPARTMENT"

        if department_code and department_code.strip():
            requested_dept = self.departments.departments.get_by_code(department_code.strip().upper())
            if not requested_dept or requested_dept.id != department.id:
                return None, None, "CONFIDENTIAL_CATEGORY_DEPARTMENT_MISMATCH"

        return category, department, None

    @staticmethod
    def _assert_lease_matches_for_idempotent_replay(
        msg: AIMessage, callback: AICallbackRequest
    ) -> None:
        if msg.current_outbox_event_id != callback.event_id:
            raise AppException(
                "OutboxEvent is stale for this AIMessage",
                status_code=409,
                code="STALE_OUTBOX_EVENT",
            )
        if msg.workflow_execution_id != callback.workflow_execution_id:
            raise AppException(
                "Workflow execution ID does not match completed lease",
                status_code=409,
                code="EXECUTION_MISMATCH",
            )
        if (
            msg.lease_token is None
            or callback.lease_token is None
            or not hmac.compare_digest(msg.lease_token, callback.lease_token)
        ):
            raise AppException(
                "Invalid lease token for idempotent replay",
                status_code=409,
                code="INVALID_LEASE_TOKEN",
            )

    def _assert_active_lease_for_callback(
        self, msg: AIMessage, callback: AICallbackRequest, *, now: datetime
    ) -> None:
        if msg.processing_status != ProcessingStatus.PROCESSING or msg.lease_token is None:
            raise AppException(
                "AIMessage is not actively claimed",
                status_code=409,
                code="MESSAGE_NOT_CLAIMED",
            )
        if msg.workflow_execution_id != callback.workflow_execution_id:
            raise AppException(
                "Workflow execution ID does not match active lease",
                status_code=409,
                code="EXECUTION_MISMATCH",
            )
        if callback.lease_token is None or not hmac.compare_digest(
            msg.lease_token, callback.lease_token
        ):
            raise AppException(
                "Invalid lease token",
                status_code=409,
                code="INVALID_LEASE_TOKEN",
            )
        if (
            msg.lease_expires_at is None
            or self.repo._as_utc(msg.lease_expires_at) <= now
        ):
            raise AppException(
                "AIMessage lease has expired",
                status_code=409,
                code="LEASE_EXPIRED",
            )

    def _raise_fencing_conflict(
        self, msg: AIMessage, callback: AICallbackRequest, *, now: datetime
    ) -> None:
        if msg.processing_status == ProcessingStatus.FAILED:
            raise AppException("AIMessage has already failed", status_code=409, code="ALREADY_FAILED")
        if msg.current_outbox_event_id != callback.event_id:
            raise AppException("OutboxEvent is stale for this AIMessage", status_code=409, code="STALE_OUTBOX_EVENT")
        self._assert_active_lease_for_callback(msg, callback, now=now)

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

        self.repo.confirm_draft_and_escalate(
            draft_id=draft.id,
            ticket_id=ticket.id,
            conversation_id=conv.id,
        )
        return self.repo.get_draft(draft.id) or draft
