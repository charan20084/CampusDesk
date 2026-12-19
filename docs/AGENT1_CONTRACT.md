# CampusDesk — Agent 1 Input & Output Contract (v1.0)

## 1. Purpose & Responsibility Boundaries

Agent 1 (**Request Understanding & Validation**) is the first AI stage in the CampusDesk n8n orchestration pipeline. It uses Gemini to interpret a user's message in context, classify its primary request type and semantic intent, extract structured non-sensitive fields, detect ambiguity or multiple independent requests, flag potential sensitive grievances, and optionally recommend a category and department from the active backend taxonomy.

### Strict System Boundaries

| Component | Owns | Explicitly Does NOT Do |
|---|---|---|
| **Agent 1 (Gemini via n8n)** | Natural-language understanding, `primary_request_type`, semantic `intent`, `intent_confidence`, `extracted_fields`, `multiple_requests_detected`, `needs_clarification`, `clarification_questions`, `missing_information`, `is_sensitive`, optional `recommended_category_code` / `recommended_department_code`. | Does **not** create tickets, create/confirm `TicketDraft`s directly, assign staff, retrieve RAG knowledge chunks, or make authorization/RBAC decisions. |
| **Agent 2 (Downstream via n8n)** | RAG knowledge retrieval (`POST /api/v1/internal/knowledge/search`), grounded answer synthesis, and evaluating `requires_human_intervention`. | Does **not** bypass FastAPI taxonomy validation or auto-create tickets without user confirmation. |
| **FastAPI Backend (Source of Truth)** | Authentication, RBAC, PostgreSQL persistence, Transactional Outbox dispatch, active taxonomy (`Department`, `TicketCategory`, `PRIMARY_REQUEST_TYPES`), callback validation, `ConversationStatus` transitions, `TicketDraft` persistence, and explicit user-confirmed ticket creation. | Does **not** embed LLM prompts or orchestrate multi-step AI agent flows. |

### Key Business Rules
- **No automatic ticket creation**: Neither Agent 1 nor Agent 2 creates tickets. When human intervention is required, the backend persists a `TicketDraft`, and ticket creation happens **only** after explicit user confirmation (`POST /api/v1/conversations/{conversation_id}/drafts/{draft_id}/confirm`).
- **Clarification never creates a ticket**: When `needs_clarification=true`, the backend stores the assistant's clarification message, sets `ConversationStatus.AWAITING_CLARIFICATION`, and forces `requires_human_intervention=false` in `analysis_metadata` without creating a `TicketDraft`.
- **Sensitive grievances**: Messages flagged `is_sensitive=true` or classified as `SENSITIVE_GRIEVANCE` follow restricted backend-controlled handling (e.g., confidential handler departments with `is_confidential_handler=true` and restricted visibility/notifications).

---

## 2. Backend Integration Flow for Agent 1

1. **Outbox Dispatch (FastAPI → n8n)**
   - When a user sends a message (`POST /api/v1/conversations/{conversation_id}/messages`), FastAPI atomically persists `AIMessage` (`PENDING`) and `OutboxEvent` (`event_type="ai.message.queued"`), returning HTTP `202 Accepted`.
   - `OutboxDispatcher` claims the event and sends a signed `POST` to n8n webhook path `ai-message`.
2. **Context & Taxonomy Fetch (n8n → FastAPI)**
   - `GET /api/v1/internal/conversations/{conversation_id}/context?limit=20`
   - `GET /api/v1/internal/departments/taxonomy`
   - Both endpoints require `X-Service-Token` (`verify_n8n_request`).
3. **Agent 1 Execution (n8n → Gemini)**
   - n8n assembles the Agent 1 Input Contract below and invokes Gemini for structured JSON output.
4. **Callback / Downstream Handoff (n8n → FastAPI)**
   - **Clarification path (`needs_clarification=true`)**:
     - Agent 1 identifies missing information and produces `clarification_questions`.
     - n8n constructs the user-facing `assistant_reply` from those `clarification_questions`.
     - n8n submits the complete callback to `POST /api/v1/internal/conversations/{conversation_id}/ai-callback` (signed with `X-Service-Token`, `X-CampusDesk-Timestamp`, and `X-CampusDesk-Signature`).
     - FastAPI validates and persists the callback; Agent 2 is **not** required just to construct a clarification response.
   - **Downstream Agent 2 path (`needs_clarification=false`)**:
     - n8n passes Agent 1's structured output to Agent 2 (RAG + intervention assessment), and the final `AICallbackRequest` persists both Agent 1 and Agent 2 outputs atomically.

### Multi-Request Handling Policy

- Agent 1 must **never** silently discard secondary independent requests in a user message.
- When multiple independent requests are detected:
  - Set `multiple_requests_detected=true`.
  - Preserve the detected topics in `extracted_fields`, for example:
    `{"detected_topics": ["HOSTEL_WIFI_ISSUE", "ID_CARD_REPLACEMENT"]}`.
  - Set `needs_clarification=true` and provide a clarification question asking which request the user wants to handle first.
  - Do **not** process multiple independent requests as one combined request.
- After the user selects one request, process the chosen request while retaining the other request in conversation context for later handling.
- **Orchestration vs. Schema Rule**: This is an Agent 1 / n8n orchestration rule; the current Pydantic `AICallbackRequest` schema does not enforce a coupling between `multiple_requests_detected` and `needs_clarification`.

---

## 3. Agent 1 Input Contract (`agent1-contract-v1.0`)

### 3.1 Source Payloads

#### A. Outbox Event Payload (`ai.message.queued`)
```json
{
  "event_id": "8e8a4e32-1c2d-4c4b-9e6a-1b2c3d4e5f60",
  "idempotency_key": "8e8a4e32-1c2d-4c4b-9e6a-1b2c3d4e5f60",
  "conversation_id": "c1a2b3c4-d5e6-7890-abcd-ef1234567890",
  "message_id": "m1a2b3c4-d5e6-7890-abcd-ef1234567890",
  "user_id": "u1a2b3c4-d5e6-7890-abcd-ef1234567890",
  "user_role": "STUDENT",
  "content": "My hostel Wi-Fi in Block C Room 202 has been down since morning."
}
```

#### B. Conversation Context (`GET /api/v1/internal/conversations/{conversation_id}/context`)
- `conversation_id`: `string` (UUID)
- `status`: `"ACTIVE" | "AWAITING_CLARIFICATION" | "ESCALATED_TO_TICKET" | "ARCHIVED"`
- `requester`: `{ "user_id": "string", "role": "STUDENT" | "FACULTY" | "STAFF" | "ADMIN" }` (no password hashes, tokens, or unnecessary PII)
- `original_user_request`: `string | null` (always preserves the very first `USER` message in the conversation, even when earlier messages fall outside the returned `messages` window)
- `messages`: `ContextMessageItem[]` (the **most recent `limit` messages** returned in chronological order; `limit` defaults to `20`, max `100`):
  - `id`, `sender_type` (`USER` | `ASSISTANT`), `content`, `processing_status`, `analysis_metadata` (`dict | null`), `created_at`
- `pending_clarification`:
  - `is_awaiting_clarification`: `boolean`
  - `clarification_attempt_count`: `integer` (default `0`; authoritative count of completed `ASSISTANT` clarification messages across the entire conversation, independent of `limit`)
  - `clarification_questions`: `string[]`
  - `missing_information`: `string[]`
- `ticket_draft`: `TicketDraftResponse | null`

#### C. Active Taxonomy (`GET /api/v1/internal/departments/taxonomy`)
- `primary_request_types`: list of `{ "code": string, "description": string }`:
  - `INFORMATIONAL_QUERY`
  - `SERVICE_REQUEST`
  - `COMPLAINT`
  - `SENSITIVE_GRIEVANCE`
  - `UNCLEAR`
- `departments`: active departments ordered by `code`, each containing only active categories belonging to that department:
  - `code`, `name`, `description`, `is_confidential_handler`
  - `categories[]`: `code`, `name`, `default_priority`, `requires_confidential_handling`

### 3.2 Canonical Assembled Agent 1 Input Payload

```json
{
  "contract_version": "1.0",
  "event_id": "8e8a4e32-1c2d-4c4b-9e6a-1b2c3d4e5f60",
  "idempotency_key": "8e8a4e32-1c2d-4c4b-9e6a-1b2c3d4e5f60",
  "conversation_id": "c1a2b3c4-d5e6-7890-abcd-ef1234567890",
  "message_id": "m1a2b3c4-d5e6-7890-abcd-ef1234567890",
  "conversation_status": "ACTIVE",
  "requester": {
    "user_id": "u1a2b3c4-d5e6-7890-abcd-ef1234567890",
    "role": "STUDENT"
  },
  "current_message": {
    "message_id": "m1a2b3c4-d5e6-7890-abcd-ef1234567890",
    "content": "My hostel Wi-Fi in Block C Room 202 has been down since morning."
  },
  "original_user_request": "My hostel Wi-Fi in Block C Room 202 has been down since morning.",
  "conversation_history": [
    {
      "id": "m1a2b3c4-d5e6-7890-abcd-ef1234567890",
      "sender_type": "USER",
      "content": "My hostel Wi-Fi in Block C Room 202 has been down since morning.",
      "processing_status": "PROCESSING",
      "analysis_metadata": null,
      "created_at": "2026-12-19T18:00:00Z"
    }
  ],
  "pending_clarification": {
    "is_awaiting_clarification": false,
    "clarification_attempt_count": 0,
    "clarification_questions": [],
    "missing_information": []
  },
  "taxonomy": {
    "primary_request_types": [
      {
        "code": "INFORMATIONAL_QUERY",
        "description": "General college policy, schedule, or campus information question"
      },
      {
        "code": "SERVICE_REQUEST",
        "description": "Actionable request for campus, IT, hostel, or academic service"
      },
      {
        "code": "COMPLAINT",
        "description": "Report of a non-confidential campus issue or service failure"
      },
      {
        "code": "SENSITIVE_GRIEVANCE",
        "description": "Confidential complaint involving harassment, ragging, or threats"
      },
      {
        "code": "UNCLEAR",
        "description": "Ambiguous or low-confidence request requiring clarification or fallback"
      }
    ],
    "departments": [
      {
        "code": "IT_SUPPORT",
        "name": "IT Support",
        "description": "Campus network, Wi-Fi, portal, and lab systems",
        "is_confidential_handler": false,
        "categories": [
          {
            "code": "NETWORK_WIFI",
            "name": "Network & Wi-Fi",
            "default_priority": "HIGH",
            "requires_confidential_handling": false
          }
        ]
      }
    ]
  }
}
```

---

## 4. Agent 1 Output Contract & Callback Mapping

Agent 1 produces a single structured JSON object per `USER` message. When sent to FastAPI via `POST /api/v1/internal/conversations/{conversation_id}/ai-callback` (`AICallbackRequest`), FastAPI validates every field and persists the approved Agent 1 metadata in `AIMessage.analysis_metadata`.

### 4.1 Agent 1 Output Fields

| Field | Type | Nullable | Default | Validation & Semantics |
|---|---|---|---|---|
| `primary_request_type` | `string` | Yes (optional on legacy callbacks; required in Agent 1 output) | `null` | Normalized `strip().upper()`. Must be one of `INFORMATIONAL_QUERY`, `SERVICE_REQUEST`, `COMPLAINT`, `SENSITIVE_GRIEVANCE`, `UNCLEAR`. |
| `intent` | `string` | Yes | `null` | Semantic intent label (e.g., `EXAM_REVALUATION_POLICY`, `NETWORK_OUTAGE`). Max `100` chars. Distinct from `primary_request_type` and `recommended_category_code`. |
| `intent_confidence` | `float` | Yes | `null` | Finite float in `[0.0, 1.0]` (`allow_inf_nan=False`). |
| `extracted_fields` | `object` | Yes | `null` | Flat key-value map (`str \| int \| float \| bool \| list[str] \| null`). Max `15` keys; key regex `^[A-Za-z0-9_-]{1,64}$`; strings max `300` chars; lists max `10` items (each max `100` chars); no nested dicts; finite floats only; compact UTF-8 JSON max `4096` bytes; reasoning/prompt/auth/secret/role keys rejected. |
| `multiple_requests_detected` | `boolean` | No | `false` | `true` when the user message bundles multiple independent requests/intents that require disambiguation or splitting. |
| `needs_clarification` | `boolean` | No | `false` | `true` when Agent 1 cannot proceed reliably without user follow-up. When `true` on a `COMPLETED` callback, `assistant_reply` must be non-empty and `clarification_questions` must have `>= 1` item. |
| `clarification_questions` | `string[]` | Yes | `null` | Max `5` items; each non-empty after `strip()`, max `300` chars. |
| `missing_information` | `string[]` | Yes | `null` | Max `10` items; each non-empty after `strip()`, max `100` chars. |
| `is_sensitive` | `boolean` | No | `false` | `true` for harassment, ragging, threats, or other confidential grievances. |
| `recommended_category_code` | `string` | Yes | `null` | Active category `code` from `taxonomy.departments[].categories[]`, or `null` if informational/unclear. |
| `recommended_department_code` | `string` | Yes | `null` | Active department `code` from `taxonomy.departments[]`, or `null` if informational/unclear. |

### 4.2 Callback Envelope Fields (`AICallbackRequest`)

When n8n posts to `POST /api/v1/internal/conversations/{conversation_id}/ai-callback` (see [AI_MESSAGE_RELIABILITY_CONTRACT.md](AI_MESSAGE_RELIABILITY_CONTRACT.md) for the full `/claim`, `/renew`, and fencing protocol):
- `message_id` (`string`, required): Correlation ID of the `USER` message.
- `event_id` (`string | null`, required for `requires_claim_lease=True`): Outbox event ID matching `AIMessage.current_outbox_event_id`.
- `workflow_execution_id` (`string`, required, non-blank `1..128` chars): n8n execution identifier for traceability, fencing, and idempotency.
- `lease_token` (`string | null`, required for `requires_claim_lease=True`): Active lease token obtained from `/claim`.
- `processing_status` (`"PENDING" | "PROCESSING" | "COMPLETED" | "FAILED"`, required): Callbacks cannot revert to `PENDING`.
- `assistant_reply` (`string | null`): User-facing assistant message (required and non-empty when `needs_clarification=true` on `COMPLETED`; on Agent 1 clarification turns, n8n constructs `assistant_reply` from Agent 1's `clarification_questions`).
- `source_references` (`SourceReference[] | null`): Populated by Agent 2 when RAG sources are used.
- `requires_human_intervention` (`boolean`, default `false`): Evaluated downstream by Agent 2; forced to `false` by backend when `needs_clarification=true`.
- `proposed_title` / `proposed_description` (`string | null`): Optional draft text when `requires_human_intervention=true`.
- `error_message` (`string | null`): Populated when `processing_status="FAILED"`.

### 4.3 Error Behavior & Idempotency

| HTTP Status | Condition |
|---|---|
| `200 OK` | Callback persisted, or idempotent replay of an already-`COMPLETED` `message_id` (returns existing `ASSISTANT` reply without duplicating rows or drafts), or duplicate `FAILED` callback with matching `workflow_execution_id`. |
| `401 Unauthorized` | Missing/invalid `X-Service-Token`, missing/invalid/expired `X-CampusDesk-Timestamp`, or invalid/missing `X-CampusDesk-Signature` HMAC (enforced by `verify_n8n_request`). |
| `404 Not Found` | Unknown `conversation_id` or `message_id` not belonging to that conversation. |
| `409 Conflict` | Invalid state transition (e.g., `COMPLETED` → `FAILED`/`PROCESSING`, or `FAILED` → another status without a new user message). |
| `422 Unprocessable Entity` | Schema/validation failure: invalid `primary_request_type`, out-of-range or non-finite `intent_confidence`, disallowed or oversized `extracted_fields`, `needs_clarification=true` without `assistant_reply` or `clarification_questions`, callback on `ARCHIVED` or `ESCALATED_TO_TICKET` conversation, or unknown/inactive `recommended_category_code` / `recommended_department_code` when creating a `TicketDraft`. |

---

## 5. Examples

> **Note on Taxonomy Codes**: Category and department codes shown in these examples (such as `ACADEMIC_DOCUMENTS`, `NETWORK_WIFI`, `HARASSMENT_RAGGING`, and `STUDENT_WELFARE_CONFIDENTIAL`) are **illustrative only**. Agent 1 must select recommendations dynamically from the active taxonomy returned by `GET /api/v1/internal/departments/taxonomy` and must never hardcode category or department codes.

### Example 1: Clear Informational Question
```json
{
  "primary_request_type": "INFORMATIONAL_QUERY",
  "intent": "EXAM_REVALUATION_PROCEDURE",
  "intent_confidence": 0.96,
  "extracted_fields": {
    "topic": "examination revaluation",
    "semester": "Fall 2026"
  },
  "multiple_requests_detected": false,
  "needs_clarification": false,
  "clarification_questions": null,
  "missing_information": null,
  "is_sensitive": false,
  "recommended_category_code": null,
  "recommended_department_code": null
}
```

### Example 2: Service Request
```json
{
  "primary_request_type": "SERVICE_REQUEST",
  "intent": "BONAFIDE_CERTIFICATE_REQUEST",
  "intent_confidence": 0.93,
  "extracted_fields": {
    "document_type": "bonafide certificate",
    "purpose": "passport renewal",
    "department": "Computer Science"
  },
  "multiple_requests_detected": false,
  "needs_clarification": false,
  "clarification_questions": null,
  "missing_information": null,
  "is_sensitive": false,
  "recommended_category_code": "ACADEMIC_DOCUMENTS",
  "recommended_department_code": "ACADEMIC_OFFICE"
}
```

### Example 3: Missing Information Requiring Clarification
```json
{
  "primary_request_type": "COMPLAINT",
  "intent": "NETWORK_OUTAGE",
  "intent_confidence": 0.84,
  "extracted_fields": {
    "issue_summary": "Wi-Fi not connecting"
  },
  "multiple_requests_detected": false,
  "needs_clarification": true,
  "clarification_questions": [
    "Which hostel block or academic building are you in?",
    "What is your room or lab number?"
  ],
  "missing_information": [
    "building",
    "room_number"
  ],
  "is_sensitive": false,
  "recommended_category_code": "NETWORK_WIFI",
  "recommended_department_code": "IT_SUPPORT"
}
```

### Example 4: Multiple Independent Requests
```json
{
  "primary_request_type": "UNCLEAR",
  "intent": "MULTIPLE_REQUESTS",
  "intent_confidence": 0.62,
  "extracted_fields": {
    "detected_topics": ["hostel wifi outage", "bonafide certificate"]
  },
  "multiple_requests_detected": true,
  "needs_clarification": true,
  "clarification_questions": [
    "You mentioned both a hostel Wi-Fi outage and a bonafide certificate request. Which one would you like to handle first?"
  ],
  "missing_information": [
    "primary_request_selection"
  ],
  "is_sensitive": false,
  "recommended_category_code": null,
  "recommended_department_code": null
}
```

### Example 5: Unclear Message
```json
{
  "primary_request_type": "UNCLEAR",
  "intent": "AMBIGUOUS_HELP_REQUEST",
  "intent_confidence": 0.35,
  "extracted_fields": {},
  "multiple_requests_detected": false,
  "needs_clarification": true,
  "clarification_questions": [
    "Could you share more details about what you need help with (for example, academics, hostel, IT, or campus policies)?"
  ],
  "missing_information": [
    "request_subject"
  ],
  "is_sensitive": false,
  "recommended_category_code": null,
  "recommended_department_code": null
}
```

### Example 6: Sensitive Grievance
```json
{
  "primary_request_type": "SENSITIVE_GRIEVANCE",
  "intent": "HARASSMENT_OR_RAGGING_REPORT",
  "intent_confidence": 0.95,
  "extracted_fields": {
    "location": "Hostel Block A",
    "incident_timeframe": "last night"
  },
  "multiple_requests_detected": false,
  "needs_clarification": false,
  "clarification_questions": null,
  "missing_information": null,
  "is_sensitive": true,
  "recommended_category_code": "HARASSMENT_RAGGING",
  "recommended_department_code": "STUDENT_WELFARE_CONFIDENTIAL"
}
```

---

## 6. Confidence & Clarification Policy

### 6.1 Confidence Calibration & Principles
- **Configurable thresholds**: Any confidence thresholds used by n8n routing (e.g., high-confidence direct handoff vs. low-confidence clarification) must be configurable (via n8n workflow configuration or environment variables) rather than permanently hardcoded arbitrary magic numbers.
- **Calibration**: Thresholds should be calibrated against representative CampusDesk evaluation cases across all `primary_request_type` classes.
- **Not a substitute for safety or required fields**: Confidence never overrides safety checks (`is_sensitive`, `SENSITIVE_GRIEVANCE`) or missing required operational fields. Even a high-confidence classification must trigger clarification if required details are missing (except where restricted sensitive-grievance handling applies).

### 6.2 Decision Matrix by Request Clarity

1. **Clear request with sufficient information**:
   - Agent 1 completes request understanding (`needs_clarification=false`) and passes the structured result downstream to Agent 2 for RAG knowledge retrieval and `requires_human_intervention` evaluation.
2. **Missing required information**:
   - Agent 1 sets `needs_clarification=true`, populates `missing_information` and targeted `clarification_questions`.
   - n8n constructs `assistant_reply` from `clarification_questions` and posts the callback to FastAPI without invoking Agent 2.
3. **Resolvable ambiguity**:
   - Agent 1 asks targeted clarification questions rather than guessing intent, category, or department.
4. **Completely unclear messages**:
   - On initial occurrence, Agent 1 sets `primary_request_type="UNCLEAR"`, `needs_clarification=true`, and asks the user to describe the issue in more detail.
   - FastAPI transitions the conversation to `ConversationStatus.AWAITING_CLARIFICATION`.
5. **Multiple independent requests**:
   - Agent 1 preserves all detected topics in `extracted_fields` (e.g., `detected_topics`), sets `multiple_requests_detected=true` and `needs_clarification=true`, and asks which request to handle first.
   - Secondary requests are never silently discarded.
6. **Repeated unsuccessful clarification (loop prevention & manual-review fallback)**:
   - Clarification loops are bounded by a configurable maximum number of clarification attempts (an orchestration decision in n8n; no arbitrary threshold is hardcoded in FastAPI).
   - n8n **must** use the backend-provided `pending_clarification.clarification_attempt_count` from `GET /api/v1/internal/conversations/{conversation_id}/context` rather than counting messages in the truncated `messages` window.
   - `clarification_attempt_count` counts only persisted `ASSISTANT` messages with `processing_status == COMPLETED` and `analysis_metadata.needs_clarification == true` across the full conversation (user follow-ups, failed callbacks, non-clarification replies, and duplicate idempotent callbacks do not increment it).
   - Once the configured maximum clarification attempts are reached without resolution, Agent 1/n8n must stop asking repetitive clarification questions and transition to the documented safe **manual-review fallback**.
   - Manual-review fallback must **never** automatically create a ticket or bypass explicit user confirmation (`POST /api/v1/conversations/{conversation_id}/drafts/{draft_id}/confirm`). Instead, it presents a clear fallback response (and, when mapped to an active triage/general category and department, creates a `TicketDraft` for explicit user confirmation).
7. **Sensitive grievances**:
   - Messages with `is_sensitive=true` or `primary_request_type="SENSITIVE_GRIEVANCE"` always follow restricted backend-controlled handling regardless of `intent_confidence`.
   - They must not be routed through ordinary broad department notifications, and sensitive content must not be exposed in ordinary summaries or logs.

### 6.3 Clarification State & Context Continuity
- FastAPI preserves prior `USER` and `ASSISTANT` turns (along with `analysis_metadata` and `pending_clarification`) in `GET /api/v1/internal/conversations/{conversation_id}/context`.
- When the user replies to a `AWAITING_CLARIFICATION` conversation, FastAPI atomically resets the conversation status to `ACTIVE` and queues the new message via the Transactional Outbox.
- Agent 1 re-evaluates the full request using `original_user_request`, chronological `conversation_history`, and `pending_clarification`, preventing infinite clarification loops via the configurable attempt limit.
