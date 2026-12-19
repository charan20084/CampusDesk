# CampusDesk — AI Message Reliability & Lease Fencing Contract

## 1. Architecture & Responsibility Split

| Component | Responsibilities |
|---|---|
| **FastAPI Backend (Source of Truth)** | Atomically persists `AIMessage` + `OutboxEvent` (`current_outbox_event_id`, `requires_claim_lease=True`); dispatches `ai.message.queued`; enforces `/claim`, `/renew`, and fenced `/ai-callback`; runs `FOR UPDATE SKIP LOCKED` stale recovery; enforces `TicketDraft` confirmation and RBAC. |
| **n8n Orchestrator** | Verifies incoming webhook HMAC on raw body, acknowledges `202 Accepted`, calls `/claim` before invoking Gemini, calls `/renew` at stage boundaries before long Agent 2/RAG work, aborts immediately if `/claim` or `/renew` returns `409`, and submits fenced `COMPLETED`/`FAILED` callbacks. |

### Delivery Guarantees (Honest Scope)
- **At-least-once outbox delivery** with **single-write atomic persistence** on FastAPI (`AIMessage`, `ASSISTANT` reply, and `TicketDraft`).
- **Not claimed**: Zero duplicate external Gemini API calls under every conceivable network partition (e.g., if an n8n worker crashes *after* calling Gemini and *before* calling `/ai-callback`, stale recovery will re-queue a replacement `OutboxEvent` so the user still receives an answer). FastAPI guarantees **no duplicate `ASSISTANT` messages or `TicketDraft`s** in the database.

---

## 2. Outbox Event & Internal Endpoints

All `/api/v1/internal/...` endpoints require `verify_n8n_request` (`X-Service-Token`, plus `X-CampusDesk-Timestamp` within `n8n_signature_ttl_seconds=300` and `X-CampusDesk-Signature` HMAC-SHA256 over `<timestamp>.<raw_body>` on `POST`).

### 2.1 Outbox Event Payload (`ai.message.queued`)
Dispatched to `${N8N_WEBHOOK_BASE_URL}/ai-message` by `OutboxDispatcher.run_once`:
```json
{
  "event_id": "<uuid>",
  "idempotency_key": "<uuid>",
  "conversation_id": "<uuid>",
  "message_id": "<uuid>",
  "user_id": "<uuid>",
  "user_role": "STUDENT",
  "content": "..."
}
```
On `2xx`, `OutboxRepository.mark_processed_with_ai_message` atomically marks `OutboxEvent=PROCESSED` and transitions unclaimed `AIMessage` (`PENDING` → `PROCESSING` with `lease_expires_at = now + ai_message_ack_lease_seconds` [default `30s`] when `requires_claim_lease=True`). On permanent HTTP failure (`400`, `401`, `403`, `404`, `422`), unsupported `event_type`, or exhausted retries (`outbox_max_attempts=5`), `OutboxRepository.mark_failed_with_ai_message` atomically marks both `OutboxEvent` and unclaimed `AIMessage` as `FAILED`.

### 2.2 Context & Taxonomy Endpoints
- `GET /api/v1/internal/conversations/{conversation_id}/context?limit=20`: Returns `ConversationContextResponse` including `pending_clarification.clarification_attempt_count`.
- `GET /api/v1/internal/departments/taxonomy`: Returns active `departments`, active `categories`, and `primary_request_types`.

### 2.3 Message Claim Endpoint
`POST /api/v1/internal/conversations/{conversation_id}/messages/{message_id}/claim`

- **Request**:
  ```json
  {
    "event_id": "<uuid>",
    "workflow_execution_id": "<n8n-execution-id>"
  }
  ```
- **Response (`200 OK`)**:
  ```json
  {
    "message_id": "<uuid>",
    "conversation_id": "<uuid>",
    "workflow_execution_id": "<n8n-execution-id>",
    "lease_token": "<cryptographic-token>",
    "lease_expires_at": "2026-12-20T01:00:00Z",
    "processing_status": "PROCESSING"
  }
  ```
- **Semantics**: Uses `ai_message_lease_seconds` (default `180s`). Validates `requires_claim_lease=True`, `current_outbox_event_id == event_id`, `OutboxEvent.status in (PROCESSING, PROCESSED)`, `lease_token IS NULL`, and unexpired ack lease (`lease_expires_at > now` if set). Transitions `OutboxEvent` `PROCESSING` → `PROCESSED` in the same transaction.

### 2.4 Lease Renewal Endpoint
`POST /api/v1/internal/conversations/{conversation_id}/messages/{message_id}/renew`

- **Request**:
  ```json
  {
    "event_id": "<uuid>",
    "workflow_execution_id": "<n8n-execution-id>",
    "lease_token": "<lease-token>"
  }
  ```
- **Response (`200 OK`)**:
  ```json
  {
    "message_id": "<uuid>",
    "conversation_id": "<uuid>",
    "workflow_execution_id": "<n8n-execution-id>",
    "lease_expires_at": "2026-12-20T01:03:00Z",
    "lease_renewed_count": 1,
    "processing_status": "PROCESSING"
  }
  ```
- **Semantics**: Extends `lease_expires_at = now + ai_message_lease_seconds` without changing `lease_token`, incrementing `lease_renewed_count` atomically while `lease_expires_at > now` and `lease_renewed_count < ai_message_max_lease_renewals` (default `3`).

### 2.5 Fenced Callback Endpoint
`POST /api/v1/internal/conversations/{conversation_id}/ai-callback`

- For `requires_claim_lease=True` messages, `event_id`, `workflow_execution_id` (non-blank), and `lease_token` (non-blank) are mandatory (`422 LEASE_FIELDS_REQUIRED` if omitted).
- Enforces `current_outbox_event_id == event_id`, `processing_status == PROCESSING`, matching `workflow_execution_id`, constant-time `lease_token` match, and `lease_expires_at > now` in both service validation and SQL `UPDATE ... WHERE`.
- **Idempotency**: A retry after `COMPLETED` (or `FAILED`) returns `200 OK` with the existing `ASSISTANT` reply (or `FAILED` message) **only** when `(event_id, workflow_execution_id, lease_token)` match. Different or stale executions are rejected (`409`).
- **Legacy compatibility**: Pre-migration rows (`requires_claim_lease=False`) retain tokenless callback behavior and reject any `lease_token` (`409 INVALID_LEASE_TOKEN`).

---

## 3. Lease Expiry, Recovery & Error Codes

- **Lease boundary**: Active ownership is strictly `lease_expires_at > now`. At `lease_expires_at <= now`, the lease is expired and belongs to recovery.
- **Stale recovery (`ConversationRepository.recover_stale_processing_messages`)**: Runs on each `_run_outbox_tick` (isolated in its own `try/except` so recovery errors never block dispatch) using PostgreSQL `FOR UPDATE SKIP LOCKED`:
  - Targets `USER` messages with `requires_claim_lease=True`, `processing_status in (PENDING, PROCESSING)`, `lease_expires_at <= now`, and `current_outbox_event_id IS NOT NULL`.
  - If `recovery_attempts < ai_message_max_recovery_attempts` (default `3`): atomically resets to `PENDING`, clears `lease_token`/`lease_expires_at`/`lease_renewed_count`, increments `recovery_attempts`, inserts a replacement `OutboxEvent`, and sets `current_outbox_event_id = new_event_id`.
  - If exhausted: marks `AIMessage` `FAILED` without creating a replacement event.

| HTTP Status | `error.code` | Meaning |
|---|---|---|
| `401` | `UNAUTHORIZED` | Invalid `X-Service-Token`, timestamp, or HMAC signature |
| `404` | `NOT_FOUND` | Missing conversation, message, or outbox event |
| `422` | `VALIDATION_ERROR` | Schema error, non-`USER` message, `ARCHIVED`/`ESCALATED_TO_TICKET` conversation |
| `422` | `LEGACY_MESSAGE_NO_LEASE` | `/claim` or `/renew` called on `requires_claim_lease=False` message |
| `422` | `LEASE_FIELDS_REQUIRED` | Missing `event_id` or `lease_token` on callback for `requires_claim_lease=True` |
| `409` | `EVENT_NOT_DISPATCHED` / `OUTBOX_EVENT_FAILED` | Outbox event is `PENDING` or `FAILED` on `/claim` |
| `409` | `STALE_OUTBOX_EVENT` | `event_id` does not match `AIMessage.current_outbox_event_id` |
| `409` | `DUPLICATE_EXECUTION_CLAIM` / `ACTIVE_LEASE` | Message already claimed by same or another execution |
| `409` | `LEASE_EXPIRED_PENDING_RECOVERY` / `LEASE_EXPIRED` | Lease expired (`<= now`); recovery owns the message |
| `409` | `MESSAGE_NOT_CLAIMED` / `EXECUTION_MISMATCH` / `INVALID_LEASE_TOKEN` | Missing claim, execution mismatch, or token mismatch |
| `409` | `MAX_LEASE_RENEWALS_REACHED` / `LEASE_RENEWAL_CONFLICT` | Renewal limit reached or concurrent renewal conflict |
| `409` | `ALREADY_COMPLETED` / `ALREADY_FAILED` | Message already in terminal state |
