# CampusDesk — Initial Entity Relationship Design (ERD)

## 1. Entity Overview

```text
User (PK: id)
 ├── 1:N ── RefreshToken (FK: user_id)
 ├── 1:1 ── StaffProfile (FK: user_id [unique], department_id)
 ├── 1:N ── AIConversation (FK: user_id)
 │            ├── 1:N ── AIMessage (FK: conversation_id)
 │            └── 1:N ── TicketDraft (FK: conversation_id, source_message_id [unique], user_id, recommended_category_id, recommended_department_id)
 ├── 1:N ── KnowledgeDocument (FK: uploaded_by, approved_by)
 ├── 1:N ── Ticket [as requester_id]
 ├── 1:N ── Ticket [as created_by]
 ├── 1:N ── Ticket [as assigned_staff_id]
 └── 1:N ── Notification (FK: recipient_user_id)

Department (PK: id)
 ├── 1:N ── TicketCategory (FK: department_id)
 ├── 1:N ── StaffProfile (FK: department_id)
 └── 1:N ── Ticket (FK: department_id)

Ticket (PK: id)
 ├── N:1 ── TicketCategory (FK: category_id)
 ├── 0..1 ─ AIConversation (FK: source_conversation_id)
 ├── 1:N ── TicketMessage (FK: ticket_id, sender_id)
 ├── 1:N ── TicketStatusHistory (FK: ticket_id, changed_by)
 ├── 1:N ── TicketAssignmentHistory (FK: ticket_id, assigned_by)
 └── 1:N ── AuditLog (entity_type='TICKET', entity_id, FK: actor_id)
```

## 2. Key Entities, Keys & Constraints

| Entity | Primary Key | Key Foreign Keys & Uniques | Core Purpose & Constraints |
| :--- | :--- | :--- | :--- |
| `User` | `id` (UUID) | `email` (UNIQUE), `university_id` (UNIQUE, nullable) | Identity & RBAC (`STUDENT`, `FACULTY`, `STAFF`, `ADMIN`), `is_active` flag. |
| `RefreshToken` | `id` (UUID) | `user_id` → `users.id`, `token_hash` (UNIQUE) | Revocable session refresh tokens. |
| `Department` | `id` (UUID) | `code` (UNIQUE) | College support departments + `is_confidential_handler` flag. |
| `TicketCategory` | `id` (UUID) | `code` (UNIQUE), `department_id` → `departments.id` | Maps categories to owning departments + `requires_confidential_handling`. |
| `StaffProfile` | `id` (UUID) | `user_id` → `users.id` (UNIQUE), `department_id` → `departments.id` | Separates account identity from department membership, availability, and `can_handle_sensitive` clearance. |
| `AIConversation` | `id` (UUID) | `user_id` → `users.id` | Separate AI chat session (`ACTIVE`, `ESCALATED_TO_TICKET`, `ARCHIVED`). |
| `AIMessage` | `id` (UUID) | `conversation_id` → `ai_conversations.id` | Tracks async AI states (`PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`), `workflow_execution_id`, `parent_message_id`, and `source_references`. |
| `TicketDraft` | `id` (UUID) | `conversation_id`, `source_message_id` (UNIQUE), `user_id`, `recommended_category_id`, `recommended_department_id` | Mandatory user-confirmation gate before creating a ticket from AI escalation. |
| `KnowledgeDocument` | `id` (UUID) | `uploaded_by` → `users.id`, `approved_by` → `users.id` | Official RAG document registry (`DRAFT`, `APPROVED`, `ARCHIVED`) and ingestion status (`NOT_STARTED`, `PENDING`, `INDEXED`, `FAILED`). |
| `Ticket` | `id` (UUID) | `ticket_number` (UNIQUE), `idempotency_key` (UNIQUE), `category_id`, `department_id`, `requester_id`, `created_by`, `assigned_staff_id`, `source_conversation_id` | Lifecycle (`OPEN` → `ASSIGNED` → `IN_PROGRESS` → `WAITING_FOR_REQUESTER` → `RESOLVED` → `CLOSED`), optimistic lock `version` for atomic claiming, `is_sensitive` + `sensitivity_level`. |
| `TicketMessage` | `id` (UUID) | `ticket_id` → `tickets.id`, `sender_id` → `users.id` | Separate communication thread per ticket; `is_internal_note` restricts visibility to Staff/Admin. |
| `TicketStatusHistory` | `id` (UUID) | `ticket_id` → `tickets.id`, `changed_by` → `users.id` | Immutable audit trail of status transitions. |
| `TicketAssignmentHistory` | `id` (UUID) | `ticket_id` → `tickets.id`, `assigned_by` → `users.id` | Immutable log of claims, unclaims, and reassignments. |
| `AuditLog` | `id` (UUID) | `actor_id` → `users.id`, indexed `(entity_type, entity_id)` | Cross-cutting security and compliance audit records. |
| `Notification` | `id` (UUID) | `recipient_user_id` → `users.id`, `ticket_id` (indexed) | Decoupled notification records (`IN_APP`, `EMAIL`, `WEBHOOK`) with `is_confidential` redaction flag. |
