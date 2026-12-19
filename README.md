# CampusDesk

**CampusDesk** is an AI-powered centralized college helpdesk platform for students, faculty, department staff, and administrators (developed for the **Yugmora 2026** hackathon). Users can ask policy and campus-service questions via AI, clarify ambiguous requests, and escalate unresolved issues into tracked support tickets upon explicit user confirmation.

The current backend is a **FastAPI modular monolith** backed by **PostgreSQL 17 + `pgvector`**, designed with clean module boundaries for a planned future migration to a **Serverpod** backend and **Flutter** frontend.

---

## 1. Architecture & Implementation Status

### Implemented in This Repository
- **FastAPI Modular Monolith** (`app/modules/`):
  - `auth`: User registration/login, scrypt password hashing, HS256 JWT access tokens, atomic refresh-token rotation with `family_id` reuse detection, RBAC (`STUDENT`, `FACULTY`, `STAFF`, `ADMIN`), and in-memory rate limiting.
  - `departments`: Departments, active ticket categories, staff profiles, availability, confidential-handler flags, and `GET /api/v1/internal/departments/taxonomy`.
  - `ai_conversations`: Multi-turn AI conversations, public message isolation (`PublicAIMessageResponse`), internal context (`clarification_attempt_count`), clarification state (`ACTIVE` ↔ `AWAITING_CLARIFICATION`), `TicketDraft` creation, and explicit user-confirmed ticket escalation.
  - `knowledge`: Approved document versioning, `gemini-embedding-001` (`768`-dim) embeddings with `google-genai` token-budget checks, `pgvector` HNSW cosine similarity search (`POST /api/v1/internal/knowledge/search`).
  - `tickets`, `notifications`, `reporting`: Ticket lifecycle, atomic staff claiming, confidential grievance isolation, audit logs, and reporting.
- **Transactional Outbox & Lease-Fenced Execution** (`app/core/outbox/`, `app/modules/ai_conversations/`):
  - Atomic `AIMessage` + `OutboxEvent` persistence (`202 Accepted`), `SKIP LOCKED` dispatch with exponential backoff, HMAC-SHA256 signed webhooks (`X-CampusDesk-Timestamp`, `X-CampusDesk-Signature`), `/claim`, `/renew`, fenced `/ai-callback`, and bounded stale-`PROCESSING` recovery.
- **Agent 1 Foundation** (`app/agents/agent1/`):
  - Versioned system prompt (`agent1-prompt-v1.0`), untrusted-input framing, dynamic taxonomy validator, `AICallbackRequest`-compatible normalization, `GeminiAgent1Provider`, and repeatable 12-scenario synthetic evaluation runner.
  - **Evaluation Status**: Agent 1 is **not yet production-ready**. On the initial 12-scenario synthetic benchmark, `gemini-3.5-flash-lite` achieved `12/12` structured/taxonomy validity (`1.00` sensitive recall, `1.00` multi-request F1, `0.92` category/clarification accuracy, `1.02s` avg latency), but `0.42` `primary_request_type` accuracy and requires further prompt calibration.

### Planned (Not Yet Implemented)
- Full **n8n** Agent 1 & Agent 2 production workflows (external orchestration).
- **Agent 2** (RAG synthesis and `requires_human_intervention` evaluation).
- **Flutter** frontend application.
- Future migration from FastAPI to **Serverpod**.

---

## 2. Documentation & Contracts
- [docs/ERD.md](docs/ERD.md) — Core Entity-Relationship Design
- [docs/AGENT1_CONTRACT.md](docs/AGENT1_CONTRACT.md) — Agent 1 Input/Output Contract, Policy & Examples
- [docs/AI_MESSAGE_RELIABILITY_CONTRACT.md](docs/AI_MESSAGE_RELIABILITY_CONTRACT.md) — Outbox, `/claim`, `/renew`, Recovery & Callback Fencing Protocol

---

## 3. Technology Stack
- **Language**: Python 3.11+ (verified on Python 3.13.5)
- **Web Framework**: FastAPI
- **ORM & Migrations**: SQLAlchemy 2.x & Alembic
- **Database & Vector Store**: PostgreSQL 17 with `pgvector`
- **Validation & Settings**: Pydantic v2 & `pydantic-settings`
- **AI SDK**: `google-genai` (Gemini embeddings + Agent 1 generative evaluation)
- **Workflow Orchestration (external)**: n8n (Docker)

---

## 4. Project Structure
```text
CampusHelpDesk/
├── app/
│   ├── main.py                    # FastAPI entrypoint, lifespan outbox/recovery loop, /health
│   ├── api/router.py              # /api/v1 router & /api/v1/health/database
│   ├── agents/agent1/             # Agent 1 prompt, schemas, taxonomy validator, Gemini provider, evaluator
│   ├── core/                      # Config, DB, security, exceptions, outbox, n8n client, embeddings
│   ├── models/base.py             # Shared declarative Base
│   └── modules/                   # auth, ai_conversations, knowledge, tickets, departments, notifications, reporting
├── alembic/                       # Database migrations (head: 20261220_0005)
├── docker/postgres/init/          # pgvector init SQL
├── docs/                          # ERD, Agent 1 contract, and reliability contract
├── tests/                         # Automated pytest suite & synthetic evaluation fixtures
├── docker-compose.yml
├── alembic.ini
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## 5. Setup & Local Development

### Prerequisites
- Python 3.11+
- Docker Desktop (for local PostgreSQL 17 + `pgvector`)

### Environment Configuration
Copy `.env.example` to `.env` and set your local values:
```powershell
Copy-Item .env.example .env
```
- When running FastAPI on the host, use `localhost:5432` in `DATABASE_URL`.
- When running inside Docker Compose, use `postgres:5432`.
- Never commit `.env` (excluded via `.gitignore`). Production startup (`APP_ENV=production`) rejects known default secrets and `DEBUG=true`.

### Start PostgreSQL + `pgvector`
```powershell
docker compose up -d postgres
docker compose ps
```
Verify `pgvector` inside the container:
```powershell
docker exec -it <container_name> psql -U postgres -d campusdesk -c "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';"
```

### Install Dependencies & Run Migrations
```powershell
pip install -r requirements.txt
alembic upgrade head
```

### Run FastAPI
```powershell
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
- Health: `GET http://localhost:8000/health`
- Database health: `GET http://localhost:8000/api/v1/health/database`
- Swagger UI: `GET http://localhost:8000/docs`

### Run Automated Tests
All standard tests run offline using SQLite + mocked Gemini/n8n clients, with live PostgreSQL integration/concurrency tests executing against `DATABASE_URL`:
```powershell
python -m pytest -v
```
