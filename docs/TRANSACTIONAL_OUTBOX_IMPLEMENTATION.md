# CampusDesk — Transactional Outbox Implementation

## 1. Architecture Implemented
To guarantee durable at-least-once delivery of AI message events from FastAPI to n8n without making external HTTP calls inside database transactions, CampusDesk now uses the **Transactional Outbox** pattern:

```text
POST /api/v1/conversations/{id}/messages
  ├── Validate & authorize user (ConversationService.queue_user_message)
  ├── Single DB Transaction (ConversationRepository.create_message_with_outbox)
  │     ├── Insert AIMessage (status = PENDING)
  │     └── Insert OutboxEvent (event_type = "ai.message.queued", status = PENDING)
  └── Commit → Return HTTP 202 Accepted

FastAPI Lifespan Background Worker (_outbox_worker_loop → OutboxDispatcher.run_once)
  ├── Claim batch atomically (FOR UPDATE SKIP LOCKED + status=PENDING → PROCESSING)
  ├── Commit claim
  ├── POST signed webhook to n8n (N8nWebhookDispatcher.dispatch_with_result)
  └── Record result:
        ├── 2xx → OutboxEvent=PROCESSED, AIMessage=PROCESSING (if still PENDING)
        ├── Transient (429/5xx/timeout/network) → OutboxEvent=PENDING + exponential backoff
        └── Permanent (400/401/403/404/422) or max_attempts reached → OutboxEvent=FAILED
```

## 2. Database Schema (`outbox_events`)
Added in [app/core/outbox/models.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/outbox/models.py) and [20261219_0003_create_outbox_events.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/alembic/versions/20261219_0003_create_outbox_events.py) (revision `20261219_0003`):
- `id` (`VARCHAR(36)`, PK) — also used as the stable `event_id` / `idempotency_key`
- `event_type` (`VARCHAR(64)`, indexed)
- `aggregate_type` (`VARCHAR(64)`, indexed), `aggregate_id` (`VARCHAR(36)`, indexed)
- `payload` (`JSON`)
- `status` (`PENDING`, `PROCESSING`, `PROCESSED`, `FAILED`, indexed)
- `attempts` (`INTEGER`, default `0`), `max_attempts` (`INTEGER`, default `5`)
- `available_at` (`TIMESTAMPTZ`, indexed), `created_at`, `updated_at`, `processed_at`
- `last_error` (`TEXT`, sanitized), `locked_at` (`TIMESTAMPTZ`), `lock_owner` (`VARCHAR(128)`)
- Composite index: `ix_outbox_events_status_available_at (status, available_at)`

## 3. Transaction Boundaries
- `ConversationRepository.create_message_with_outbox` ([app/modules/ai_conversations/repository.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/modules/ai_conversations/repository.py)) flushes `AIMessage` to obtain its generated `id`, populates `OutboxEvent.aggregate_id` and `payload["message_id"]`, adds `OutboxEvent`, and commits both together. Any exception rolls back the entire transaction.
- `OutboxRepository.claim_pending_batch` ([app/core/outbox/repository.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/outbox/repository.py)) commits the `PROCESSING` claim **before** `N8nWebhookDispatcher.dispatch_with_result` executes the HTTP `POST`.

## 4. Dispatcher Lifecycle
- Implemented via FastAPI `lifespan` in [app/main.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/main.py) when `Settings.outbox_dispatcher_enabled=True`:
  1. **Startup**: Calls `OutboxRepository.reclaim_stale_locks(outbox_lock_timeout_seconds)` to recover any `PROCESSING` rows orphaned by a crash.
  2. **Loop**: Runs a single `asyncio` task polling every `outbox_poll_interval_seconds` (`2.0s`) via `asyncio.to_thread(_run_outbox_tick)`.
  3. **Shutdown**: Signals `stop_event` and cleanly cancels/awaits the worker task.
- **Future Worker Separation**: To move the dispatcher to a standalone worker container later, set `OUTBOX_DISPATCHER_ENABLED=false` on the web API containers and run a dedicated process calling `OutboxDispatcher(db).run_once()` in a loop.

## 5. Retry and Backoff Strategy
- Implemented in `compute_backoff_seconds` ([app/core/outbox/dispatcher.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/outbox/dispatcher.py)):
  $$\text{delay} = \min(\text{base} \times 2^{\text{attempt}-1},\ \text{max\_backoff})$$
  With defaults (`base=5s`, `max=300s`, `max_attempts=5`), retries occur at `+5s`, `+10s`, `+20s`, `+40s` before marking `FAILED`.
- Permanent client/auth errors (`400`, `401`, `403`, `404`, `422`) are marked `FAILED` immediately without retrying.

## 6. Idempotency Behavior
- Every `OutboxEvent.id` is included in both `payload["event_id"]` / `payload["idempotency_key"]` and the `X-Idempotency-Key` HTTP header ([app/core/n8n_client.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/core/n8n_client.py)).
- Downstream callback handling in `ConversationService.handle_n8n_callback` ([app/modules/ai_conversations/service.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/app/modules/ai_conversations/service.py)) remains idempotent: duplicate `COMPLETED` callbacks return the existing assistant reply without creating duplicate messages or `TicketDraft`s.
- `ConversationRepository.mark_message_processing_if_pending` only transitions `PENDING` → `PROCESSING`, so a fast callback completing first is never overwritten.

## 7. Failure Recovery
- **Process crash mid-HTTP**: `reclaim_stale_locks` resets `PROCESSING` rows whose `locked_at` is older than `outbox_lock_timeout_seconds` (`60s`) back to `PENDING` on startup.
- **n8n temporary downtime**: Failed deliveries stay in PostgreSQL with exponential backoff until n8n recovers.

## 8. Test Results
- `python -m pytest -v`: **24 passed, 0 failed** (including 7 new tests in [tests/test_outbox.py](file:///c:/Users/M.Charan/Desktop/CampusHelpDesk/tests/test_outbox.py) covering atomic commit, rollback on outbox failure, dispatch success, exponential backoff & max attempts, permanent `401` failure, concurrent dispatcher claiming, and stale-lock crash recovery).
- `python -m compileall -q app tests alembic`: exited `0`.
- `python -m alembic current`: `20261219_0003 (head)`.
- `git diff --check`: exited `0`.

## 9. Remaining Limitations
- `knowledge-ingest` and `notification-dispatch` still call `N8nWebhookDispatcher.dispatch` directly (outbox integration for those event types can follow in a later phase using the same `OutboxEvent` table).
- `reclaim_stale_locks` currently runs on startup; in a multi-worker deployment without restarts, calling it periodically inside the worker loop is recommended.

## 10. How to Start & Inspect the Dispatcher
- **Start FastAPI (dispatcher runs automatically via `lifespan`)**:
  ```powershell
  uvicorn app.main:app --host 0.0.0.0 --port 8000
  ```
- **Inspect outbox events in PostgreSQL**:
  ```sql
  SELECT id, event_type, status, attempts, available_at, last_error
  FROM outbox_events
  ORDER BY created_at DESC
  LIMIT 20;
  ```
