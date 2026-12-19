# CampusDesk — Backend API Contract & n8n Integration Audit

**Audit Scope**: Read-only inspection of `C:\Users\M.Charan\Desktop\CampusHelpDesk` (no source files, schemas, models, or configurations modified).  
**OpenAPI Inventory**: **42** registered URL paths, **50** total HTTP operations.

---

## 1. Executive Summary

The CampusDesk FastAPI backend is a well-structured **modular monolith** with clean separation across `router.py` → `service.py` → `repository.py` → `models.py` and `schemas.py`. Core authentication, RBAC, atomic ticket claiming, confidential grievance isolation, asynchronous `202 Accepted` AI queuing, and signed n8n internal callbacks are **already implemented**.

However, before building the **Agent 1 (Request Understanding)** and **Agent 2 (Knowledge & Context Analysis)** workflows in n8n, several **critical integration gaps** must be addressed in FastAPI:
1. **No RAG retrieval endpoint** (`pgvector` similarity search over `DocumentChunk`) for Agent 2.
2. **No n8n-accessible category/department taxonomy endpoint** (`GET /api/v1/categories` requires a user JWT, not `X-Service-Token`).
3. **No multi-turn conversation context** passed in the `ai-message` webhook or exposed via an internal endpoint for Agent 1.
4. **Synchronous `httpx.Client` dispatch with no retry/outbox** when n8n is temporarily unreachable (`AIMessage` remains stuck in `PENDING`).
5. **No recipient contact resolution** (`email`) for n8n's `notification-dispatch` workflow.

---

## 2. Current Backend Architecture

### Layering & Request Flow
1. **Entrypoint** ([app/main.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/main.py)): `create_app()` validates production secrets (`Settings.validate_production_secrets()`), registers `AppException` handlers ([app/core/exceptions.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/exceptions.py)), mounts `GET /health`, and includes `api_router` ([app/api/router.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/api/router.py)) under `/api/v1`.
2. **Routers (`router.py`)**: Parse HTTP inputs, enforce `get_current_user`, `require_roles(...)`, `rate_limit(...)`, or `verify_n8n_request` ([app/core/dependencies.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/dependencies.py)), and delegate to Services.
3. **Services (`service.py`)**: Own business rules, RBAC ownership checks, state transitions, and outbound n8n dispatch via `WorkflowDispatcher` ([app/core/n8n_client.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/n8n_client.py)).
4. **Repositories (`repository.py`)**: Encapsulate SQLAlchemy 2.x queries, atomic conditional `UPDATE`s (`TicketRepository.atomic_claim`, `RefreshTokenRepository.rotate_token`), and transactions.
5. **Models & Schemas (`models.py`, `schemas.py`)**: SQLAlchemy entities in PostgreSQL 17 + `pgvector` ([app/core/types.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/types.py)) and Pydantic v2 DTOs.

---

## 3. Complete API Endpoint Inventory (50 Operations across 42 Paths)

### Health (2)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | App liveness check | No | Public | — | — | `{"status":"ok","service":"CampusDesk"}` | None | Used by n8n health check |
| `GET` | `/api/v1/health/database` | DB connectivity check | No | Public | — | — | `{"status":"ok","database":"connected"}` (or 503) | `SELECT 1` | Optional monitoring |

### Authentication & Users (9)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/auth/register` | Public student/faculty signup | No (rate-limited) | `STUDENT` or `FACULTY` only | `RegisterRequest` | — | `UserResponse` (201) | `User` | None |
| `POST` | `/api/v1/auth/login` | Issue JWT + refresh token | No (rate-limited) | Active users | `LoginRequest` | — | `TokenResponse` | `User`, `RefreshToken` | None |
| `POST` | `/api/v1/auth/refresh` | Atomic refresh rotation | No (rate-limited) | Valid active token | `RefreshTokenRequest` | — | `TokenResponse` | `RefreshToken`, `User` | None |
| `POST` | `/api/v1/auth/logout` | Revoke refresh token | No | Token holder | `RefreshTokenRequest` | — | 204 No Content | `RefreshToken` | None |
| `GET` | `/api/v1/users/me` | Current user profile | JWT | Any active user | — | — | `UserResponse` | `User` | None |
| `POST` | `/api/v1/users` | Admin creates any role user | JWT | `ADMIN` | `AdminCreateUserRequest` | — | `UserResponse` (201) | `User` | None |
| `GET` | `/api/v1/users` | List users | JWT | `ADMIN` | — | `role`, `is_active` | `list[UserResponse]` | `User` | None |
| `GET` | `/api/v1/users/{user_id}` | Get user by ID | JWT | `ADMIN` | — | — | `UserResponse` | `User` | None |
| `PATCH` | `/api/v1/users/{user_id}/status` | Activate/deactivate user | JWT | `ADMIN` (not self) | `UserStatusUpdateRequest` | — | `UserResponse` | `User`, `RefreshToken` | None |

### Departments & Staff (8)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/departments` | Create department | JWT | `ADMIN` | `DepartmentCreateRequest` | — | `DepartmentResponse` (201) | `Department` | None |
| `GET` | `/api/v1/departments` | List departments | JWT | Any active user | — | `active_only` | `list[DepartmentResponse]` | `Department` | Frontend/user only |
| `POST` | `/api/v1/categories` | Create ticket category | JWT | `ADMIN` | `CategoryCreateRequest` | — | `CategoryResponse` (201) | `TicketCategory` | None |
| `GET` | `/api/v1/categories` | List categories | JWT | Any active user | — | `department_id` | `list[CategoryResponse]` | `TicketCategory` | Gap: n8n needs internal version |
| `POST` | `/api/v1/staff/assignments` | Assign staff to department | JWT | `ADMIN` | `StaffAssignmentRequest` | — | `StaffProfileResponse` | `StaffProfile`, `User`, `Department` | None |
| `GET` | `/api/v1/departments/{department_id}/staff` | List department staff | JWT | `ADMIN` or `STAFF` (own dept) | — | — | `list[StaffProfileResponse]` | `StaffProfile` | None |
| `PATCH` | `/api/v1/staff/me/availability` | Update own availability | JWT | `STAFF` | `StaffAvailabilityUpdateRequest` | — | `StaffProfileResponse` | `StaffProfile` | None |
| `GET` | `/api/v1/internal/departments/{department_id}/eligible-staff` | Eligible staff IDs | n8n Service Token | Internal n8n | — | `is_sensitive` | `list[str]` | `StaffProfile`, `User` | **Yes** (routing/alerts) |

### Knowledge & RAG (6)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/knowledge/documents` | Register document (`DRAFT`) | JWT | `ADMIN` | `DocumentCreateRequest` | — | `DocumentResponse` (201) | `KnowledgeDocument` | None |
| `POST` | `/api/v1/knowledge/documents/{document_id}/approve` | Approve & trigger `knowledge-ingest` | JWT | `ADMIN` | — | — | `DocumentResponse` | `KnowledgeDocument` | **Triggers n8n** |
| `POST` | `/api/v1/knowledge/documents/{document_id}/archive` | Archive document | JWT | `ADMIN` | — | — | `DocumentResponse` | `KnowledgeDocument` | Future: de-index webhook |
| `GET` | `/api/v1/knowledge/documents` | List documents | JWT | `ADMIN`, `STAFF` | — | `approval_status`, `ingestion_status` | `list[DocumentResponse]` | `KnowledgeDocument` | None |
| `GET` | `/api/v1/internal/knowledge/approved-documents` | List approved docs | n8n Service Token | Internal n8n | — | — | `list[DocumentResponse]` | `KnowledgeDocument` | **Yes** (RAG sync) |
| `PATCH` | `/api/v1/internal/knowledge/documents/{document_id}/ingestion-status` | Store chunks & ingestion status | n8n Token + HMAC + TS | Internal n8n | `IngestionStatusCallback` | — | `DocumentResponse` | `KnowledgeDocument`, `DocumentChunk` | **Yes** (ingestion callback) |

### AI Conversations (8)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/conversations` | Create AI chat session | JWT | Any active user | `ConversationCreateRequest` | — | `ConversationResponse` (201) | `AIConversation` | None |
| `GET` | `/api/v1/conversations` | List user's conversations | JWT | Owner (`user_id`) | — | — | `list[ConversationResponse]` | `AIConversation` | None |
| `GET` | `/api/v1/conversations/{conversation_id}/messages` | List chat messages | JWT | Owner (`user_id`) | — | — | `list[AIMessageResponse]` | `AIMessage` | None |
| `POST` | `/api/v1/conversations/{conversation_id}/messages` | Save msg & queue n8n `ai-message` | JWT | Owner (`user_id`) | `SendMessageRequest` | — | `MessageQueuedResponse` (202) | `AIMessage` | **Triggers n8n** |
| `GET` | `/api/v1/conversations/{conversation_id}/drafts` | List ticket drafts | JWT | Owner (`user_id`) | — | — | `list[TicketDraftResponse]` | `TicketDraft` | None |
| `POST` | `/api/v1/conversations/{conversation_id}/drafts/{draft_id}/confirm` | Confirm draft → create ticket | JWT | Owner (`user_id`) | `ConfirmTicketDraftRequest` | — | `TicketDraftResponse` | `TicketDraft`, `AIConversation`, `Ticket` | Triggers `notification-dispatch` |
| `POST` | `/api/v1/conversations/{conversation_id}/drafts/{draft_id}/dismiss` | Dismiss ticket draft | JWT | Owner (`user_id`) | — | — | `TicketDraftResponse` | `TicketDraft` | None |
| `POST` | `/api/v1/internal/conversations/{conversation_id}/ai-callback` | Receive Agent 1/2 result | n8n Token + HMAC + TS | Internal n8n | `AICallbackRequest` | — | `AIMessageResponse` | `AIMessage`, `TicketDraft` | **Yes** (AI result callback) |

### Tickets (11)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/tickets` | Idempotent ticket creation | JWT | Active user (`ADMIN` for on-behalf) | `TicketCreateRequest` | — | `TicketResponse` (201) | `Ticket`, `TicketStatusHistory`, `AuditLog`, `Notification` | Triggers `notification-dispatch` |
| `GET` | `/api/v1/tickets` | List scoped tickets | JWT | Role-scoped | — | `ticket_status` | `list[TicketResponse]` | `Ticket` | None |
| `GET` | `/api/v1/tickets/{ticket_id}` | Get ticket details | JWT | Role & sensitivity scoped | — | — | `TicketResponse` | `Ticket` | None |
| `POST` | `/api/v1/tickets/{ticket_id}/claim` | Atomic `OPEN`→`ASSIGNED` claim | JWT | `STAFF` (own dept + sensitivity) | — | — | `TicketResponse` | `Ticket`, `TicketAssignmentHistory`, `TicketStatusHistory`, `AuditLog`, `Notification` | Triggers `notification-dispatch` |
| `POST` | `/api/v1/tickets/{ticket_id}/unclaim` | Return `ASSIGNED`→`OPEN` | JWT | Assigned `STAFF` or `ADMIN` | `TicketUnclaimRequest` | — | `TicketResponse` | `Ticket`, `TicketAssignmentHistory`, `TicketStatusHistory` | None |
| `PATCH` | `/api/v1/tickets/{ticket_id}/status` | Transition lifecycle state | JWT | Assigned `STAFF` or `ADMIN` | `TicketStatusUpdateRequest` | — | `TicketResponse` | `Ticket`, `TicketStatusHistory`, `AuditLog`, `Notification` | Triggers `notification-dispatch` |
| `POST` | `/api/v1/tickets/{ticket_id}/reopen` | Reopen `RESOLVED`/`CLOSED` | JWT | Requester, `STAFF`, or `ADMIN` | `TicketReopenRequest` | — | `TicketResponse` | `Ticket`, `TicketStatusHistory`, `TicketAssignmentHistory`, `AuditLog`, `Notification` | Triggers `notification-dispatch` |
| `GET` | `/api/v1/tickets/{ticket_id}/messages` | List ticket thread | JWT | Visibility-scoped (internal notes hidden from requester) | — | — | `list[TicketMessageResponse]` | `TicketMessage` | None |
| `POST` | `/api/v1/tickets/{ticket_id}/messages` | Post ticket reply/note | JWT | Visibility-scoped (`STAFF`/`ADMIN` for internal) | `TicketMessageCreateRequest` | — | `TicketMessageResponse` (201) | `TicketMessage`, `Notification` | Triggers `notification-dispatch` |
| `GET` | `/api/v1/tickets/{ticket_id}/history/status` | Status audit history | JWT | Visibility-scoped | — | — | `list[TicketStatusHistoryResponse]` | `TicketStatusHistory` | None |
| `GET` | `/api/v1/tickets/{ticket_id}/history/assignments` | Assignment history | JWT | Visibility-scoped | — | — | `list[TicketAssignmentHistoryResponse]` | `TicketAssignmentHistory` | None |

### Notifications (3)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/notifications` | List user's notifications | JWT | Recipient (`user_id`) | — | `unread_only` | `list[NotificationResponse]` | `Notification` | None |
| `PATCH` | `/api/v1/notifications/{notification_id}/read` | Mark notification read | JWT | Recipient (`user_id`) | — | — | `NotificationResponse` | `Notification` | None |
| `PATCH` | `/api/v1/internal/notifications/{notification_id}/delivery-status` | Update delivery status | n8n Token + HMAC + TS | Internal n8n | `DeliveryStatusUpdateRequest` | — | `NotificationResponse` | `Notification` | **Yes** (delivery callback) |

### Reporting & Analytics (3)
| Method | Endpoint | Purpose | Auth | Authorization | Request Body | Query Params | Response | DB Models Affected | n8n Relevance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/reports/overview` | System-wide ticket KPIs | JWT | `ADMIN` | — | — | `OverviewReportResponse` | `Ticket`, `Department` (read) | None |
| `GET` | `/api/v1/reports/departments/{department_id}` | Department ticket summary | JWT | `ADMIN` or `STAFF` (own dept) | — | — | `DepartmentTicketSummary` | `Ticket`, `Department` (read) | None |
| `GET` | `/api/v1/internal/reports/daily-unresolved` | Daily digest (redacts sensitive titles) | n8n Service Token | Internal n8n | — | — | `DailyUnresolvedReportResponse` | `Ticket` (read) | **Yes** (scheduled cron) |

---

## 4. AI Conversation & Request Processing Audit

- **Already Implemented**:
  - Conversation creation (`AIConversation`), ownership enforcement (`ConversationService.get_conversation_for_user`), and message history (`list_messages`).
  - Asynchronous `202 Accepted` queuing (`queue_user_message`), tracking `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, `workflow_execution_id`, and `parent_message_id`.
  - Idempotent callback handling (`handle_n8n_callback`) preventing duplicate assistant replies or duplicate `TicketDraft`s on n8n retries.
  - Mandatory user confirmation gate (`TicketDraft` with `PENDING_CONFIRMATION` → `CONFIRMED` / `DISMISSED`).
- **Partially Implemented**:
  - **Clarification handling**: `AICallbackRequest` has `missing_information: list[str] | None`, stored in `AIMessage.analysis_metadata`, but there is no explicit `needs_clarification` flag or `clarification_questions` schema field.
  - **Multi-turn context**: `queue_user_message` only sends the single latest `content` to n8n (`{"conversation_id", "message_id", "user_id", "user_role", "content"}`); prior turns are not included.
- **Not Implemented**:
  - Retry/requeue for `AIMessage` when `N8nWebhookDispatcher.dispatch` fails (messages remain `PENDING`).
  - Conversation-level `NEEDS_CLARIFICATION` state or automatic title generation.

---

## 5. Ticket Lifecycle Audit

- **Already Implemented** ([app/modules/tickets/service.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/modules/tickets/service.py)):
  - Idempotent creation (`idempotency_key`), `requester_id` vs `created_by`, Admin on-behalf creation, backend category-to-department validation (`DepartmentService.validate_category_and_department`).
  - Atomic claiming (`TicketRepository.atomic_claim` with `status == OPEN`, `assigned_staff_id IS NULL`, `version == expected_version`).
  - Full state machine (`OPEN → ASSIGNED → IN_PROGRESS → WAITING_FOR_REQUESTER → RESOLVED → CLOSED` + `reopen_ticket`).
  - Separate `TicketMessage` thread (`is_internal_note` hidden from requesters), `TicketStatusHistory`, `TicketAssignmentHistory`, `AuditLog`, and confidential grievance isolation (`is_sensitive` / `can_handle_sensitive`).
- **Not Implemented**:
  - Staff-to-staff or cross-department **ticket reassignment** endpoint (`PATCH /tickets/{id}/reassign`).
  - **Stale ticket reminder query** (`older_than_hours` parameter) for n8n scheduled reminders.

---

## 6. n8n Integration Audit

- **Outbound (FastAPI → n8n)**: `N8nWebhookDispatcher.dispatch` ([app/core/n8n_client.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/n8n_client.py)) signs `<timestamp>.<raw_body>` with `X-CampusDesk-Timestamp` and `X-CampusDesk-Signature` (`HMAC-SHA256`) and sends `POST` with `settings.n8n_timeout_seconds` (`10.0s`).
  - Dispatches 3 paths: `ai-message`, `knowledge-ingest`, `notification-dispatch`.
- **Inbound (n8n → FastAPI)**: `verify_n8n_request` ([app/core/dependencies.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/dependencies.py)) verifies `X-Service-Token` (`hmac.compare_digest`), and on mutating methods (`POST`/`PUT`/`PATCH`/`DELETE`) enforces `X-CampusDesk-Timestamp` (300s TTL) + `X-CampusDesk-Signature`.
- **Gaps**:
  1. `dispatch()` is synchronous blocking I/O inside FastAPI request handlers and has **no retry or dead-letter/outbox** on failure.
  2. No `X-CampusDesk-Nonce` replay protection within the 300s TTL window for non-idempotent internal `PATCH` endpoints.
  3. `notification-dispatch` sends `recipient_user_id`s without email addresses, and no internal user-contact lookup endpoint exists.

---

## 7. Agent 1 (Request Understanding & Validation) API Mapping

| Agent 1 Responsibility | Current Backend Support | Status |
| :--- | :--- | :--- |
| Receive user message | `ConversationService.queue_user_message` → `ai-message` webhook | **Already implemented** (single message only) |
| Read prior conversation turns | `GET /conversations/{id}/messages` requires user JWT | **Not implemented for n8n** (needs internal context endpoint or payload history) |
| Identify intent & extract fields | Stored in `AIMessage.analysis_metadata` via `AICallbackRequest` | **Already implemented** |
| Determine if clarification is needed | `AICallbackRequest.missing_information` | **Partially implemented** (no `needs_clarification` / `clarification_questions` fields) |

---

## 8. Agent 2 (Knowledge & Context Analysis) API Mapping

| Agent 2 Responsibility | Current Backend Support | Status |
| :--- | :--- | :--- |
| Retrieve relevant knowledge (RAG) | `DocumentChunk.embedding` (`EmbeddingVector(1536)`) exists in DB | **Not implemented** (no similarity search query in `KnowledgeRepository` or internal search endpoint) |
| Generate evidence-grounded response | `AICallbackRequest.assistant_reply` + `source_references` | **Already implemented** |
| Recommend category & department | `AICallbackRequest.recommended_category_code`, `recommended_department_code` + `DepartmentService.resolve_by_codes` | **Partially implemented** (n8n has no internal endpoint to fetch valid category/dept codes!) |
| Determine human intervention & sensitivity | `AICallbackRequest.requires_human_intervention`, `is_sensitive` → creates `TicketDraft` | **Already implemented** |

---

## 9. Missing Capabilities Summary
1. **`POST /api/v1/internal/knowledge/search`** (pgvector cosine similarity search over `DocumentChunk` joined to `KnowledgeDocument` where `approval_status == 'APPROVED'`).
2. **`GET /api/v1/internal/conversations/{conversation_id}/context`** (or including last $N$ messages in the `ai-message` webhook payload).
3. **`GET /api/v1/internal/departments/taxonomy`** (active departments and categories for Agent 2 prompt grounding).
4. **`GET /api/v1/internal/tickets/stale`** (unresolved tickets older than `N` hours for n8n reminder workflows).
5. **`GET /api/v1/internal/users/contacts`** (or including `email` in `notification-dispatch` payload for non-confidential/confidential email routing).
6. **Clarification fields** (`needs_clarification: bool`, `clarification_questions: list[str]`) on `AICallbackRequest`.

---

## 10. Architectural Risks
1. **Stuck `PENDING` AI Messages**: If n8n is down when `queue_user_message` calls `dispatch()`, `dispatch()` returns `False` and `AIMessage` stays `PENDING` forever with no retry.
2. **Duplicate Business Logic Risk in n8n**: If n8n filters `DocumentChunk` approval status itself or hardcodes category-to-department mappings, it will drift from PostgreSQL; FastAPI must expose filtered RAG search and taxonomy APIs.
3. **Synchronous Blocking Webhook Call**: `httpx.Client` inside `N8nWebhookDispatcher.dispatch` blocks the FastAPI worker thread for up to `10s` if n8n's webhook node is slow to respond.
4. **300s Replay Window on Internal `PATCH` Endpoints**: `PATCH /internal/knowledge/documents/{id}/ingestion-status` and `PATCH /internal/notifications/{id}/delivery-status` are not idempotent against out-of-order replays within the 300s timestamp window.
5. **Sensitive Grievance Notification Leakage**: `notification-dispatch` sends `title` and `message` (already redacted by `NotificationService` when `is_sensitive=True`), but n8n workflows must also check `is_confidential` before formatting emails/Slack alerts.

---

## 11. Recommended API / Workflow Interaction Design
- **FastAPI owns**: Auth, RBAC, DB writes, pgvector similarity queries, category/dept validation, `TicketDraft` confirmation, atomic ticket claiming, and sensitive grievance redaction.
- **n8n owns**:
  1. `ai-message` webhook → immediately returns `200 OK` (ack) → calls `GET /internal/conversations/{id}/context` + `GET /internal/departments/taxonomy` → runs Agent 1 → runs `POST /internal/knowledge/search` → runs Agent 2 → calls `POST /internal/conversations/{id}/ai-callback` (signed).
  2. `knowledge-ingest` webhook → fetches doc → chunks & embeds → calls `PATCH /internal/knowledge/documents/{id}/ingestion-status` (signed).
  3. `notification-dispatch` webhook → sends email/alerts (respecting `is_confidential`) → calls `PATCH /internal/notifications/{id}/delivery-status` (signed).
  4. Scheduled crons → `GET /internal/reports/daily-unresolved` and `GET /internal/tickets/stale`.

---

## 12. Implementation Roadmap
1. **Milestone 1 (Internal AI Support APIs)**: Add `POST /internal/knowledge/search` (pgvector), `GET /internal/departments/taxonomy`, `GET /internal/conversations/{id}/context`, and clarification fields on `AICallbackRequest`.
2. **Milestone 2 (Reliability & Reminder APIs)**: Add `GET /internal/tickets/stale`, include `email` (or internal contact lookup) for `notification-dispatch`, and add a retry/status endpoint for failed `PENDING` AI messages.
3. **Milestone 3 (n8n Workflows)**: Build `knowledge-ingest`, `ai-message` (Agent 1 + Agent 2), `notification-dispatch`, and daily report/reminder workflows in n8n.

---

## 13. Open Architectural Decisions
1. **Embedding Model & Dimension**: `DocumentChunk.embedding` is currently `EmbeddingVector(1536)` (matching OpenAI `text-embedding-3-small`). Confirm whether we will use 1536-dim embeddings or Gemini `text-embedding-004` (768-dim — which would require an Alembic migration).
2. **Where Embeddings Are Generated for Queries**: Should n8n generate the query embedding and pass `embedding: list[float]` to `POST /internal/knowledge/search`, or should FastAPI call the embedding API? *(Passing the vector from n8n keeps LLM/embedding SDKs out of FastAPI and makes Serverpod migration cleaner.)*
3. **Async FastAPI Dispatch**: Should `N8nWebhookDispatcher` use FastAPI `BackgroundTasks` (or short 2s ack timeout) so `POST /conversations/{id}/messages` returns `202 Accepted` immediately without waiting up to 10s?
