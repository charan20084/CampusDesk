# CampusDesk

**AI-powered college helpdesk platform with grounded RAG answers, workflow-orchestrated triage, and role-based ticket management.**

CampusDesk is a centralized support platform for students, faculty, department staff, and administrators (built for **Yugmora 2026**). Students and faculty often struggle to locate accurate policy information, requests get scattered across departments, and manual triage slows down resolution. CampusDesk solves this by combining natural-language AI request understanding, approved-knowledge semantic search with citations, explicit user-confirmed ticket creation, and full department-based ticket tracking.

---

## Key Features

### AI Assistant
- Natural-language chat interface for students and faculty.
- Structured request understanding, intent extraction, and sensitivity detection via **Agent 1**.
- Knowledge-grounded answers with approved-document citations via **pgvector RAG** and **Agent 2**.
- Multi-turn clarification handling (`ACTIVE` ↔ `AWAITING_CLARIFICATION`).
- AI-generated ticket drafts for issues requiring staff intervention.
- **Explicit user confirmation** before any ticket is created.
- Asynchronous `202 Accepted` processing with live polling, error feedback, and duplicate-submit protection.

### Ticket Management
- End-to-end ticket lifecycle (`OPEN`, `ASSIGNED`, `IN_PROGRESS`, `WAITING_FOR_REQUESTER`, `RESOLVED`, `CLOSED`).
- Priority levels (`LOW`, `MEDIUM`, `HIGH`, `URGENT`) and department/category routing.
- Atomic staff claiming (returns `409 Conflict` on concurrent claims) and unclaiming.
- Public replies vs **internal staff notes** (internal notes strictly excluded from students/faculty).
- Complete status history and assignment history audit trails.

### Role-Based Experiences
- **Student & Faculty:** Personal dashboard, AI Assistant (`/assistant`), My Tickets (`/my-tickets`), ticket details with public staff replies and status history, and direct navigation from confirmed AI ticket drafts to created tickets.
- **Staff:** Department ticket queue (`/tickets`) with tabs (`All`, `Available`, `My Tickets`), search/status/priority/department/date filters, atomic claim, status transitions, public replies, and internal notes.
- **Admin:** Platform overview (`/admin`) with live ticket KPIs, department ticket distribution, recent activity (confidential grievance titles masked), read-only Departments & Categories overview (`/admin/departments`), and User & Staff directory (`/admin/users`) with active/inactive toggling.

### Workflow Automation (n8n)
- Active workflow: **`CampusDesk - AI Message Processing`** (ID: `jDZ4pKrAwlgetCF9`, exported backup in `n8n/workflows/campusdesk_ai_message_processing.json`).
- HMAC-SHA256 webhook verification over exact raw request bytes.
- Lease-based message claim before acknowledgement, transactional outbox dispatch, and bounded stale-processing recovery.
- Agent 1 analysis & persistence, explicit `STOP_LEASE_LOST` handling, clarification bypass (never calls RAG or Agent 2), sensitive-request RAG suppression, Agent 2 + signed retrieval receipt verification, and bounded transient callback retries (`429`/`5xx`).

---

## Architecture

CampusDesk uses **FastAPI** as the authoritative source of truth for authentication, authorization, business logic, persistence, and retrieval. **n8n** orchestrates asynchronous AI execution and callbacks, while the **React** frontend communicates exclusively with FastAPI.

```mermaid
flowchart LR
    U["Student / Faculty / Staff / Admin"] --> FE["React + TypeScript + Vite<br/>(frontend/)"]
    FE -->|REST + JWT Bearer| API["FastAPI Backend<br/>(app/)"]
    API --> PG["PostgreSQL 17 + pgvector"]
    API -->|Transactional Outbox<br/>HMAC-signed webhook| N8N["n8n Workflow Engine<br/>(Docker)"]
    N8N -->|Claim / Context / Taxonomy| API
    N8N -->|Agent 1 Analysis| A1["Gemini Agent 1"]
    N8N -->|Approved Policy Search| PG
    N8N -->|Agent 2 Synthesis| A2["Gemini Agent 2"]
    N8N -->|Signed Callback + Lease Token| API
```

### Request Lifecycle (AI Chat)
`Student/Faculty → React → FastAPI (202 Accepted + Outbox) → n8n (HMAC + Lease Claim) → Agent 1 → [Clarification Callback | Sensitive Bypass or pgvector RAG → Agent 2] → FastAPI Callback → React (polled)`

### Component Responsibilities
- **React Frontend (`frontend/`):** UI, authentication/refresh flows, role-aware navigation, polling for async AI replies, ticket draft confirmation, staff/admin dashboards.
- **FastAPI Backend (`app/`):** Auth & RBAC, ticket lifecycle, knowledge ingestion/search, signed retrieval receipts, outbox dispatch, internal agent runners, and callback fencing.
- **n8n (`n8n/`):** Async workflow orchestration, Agent 1/2 invocation, branching, bounded retries, and callback coordination.
- **PostgreSQL + pgvector:** Persistent relational data and `vector(768)` HNSW cosine similarity search over approved document chunks.
- **Gemini API:** `gemini-embedding-001` embeddings (768-dim) plus Agent 1 and Agent 2 structured analysis.

---

## Technology Stack

| Layer | Technology | Responsibility |
| --- | --- | --- |
| Frontend | React 19, TypeScript, Vite 6, React Router 7, Tailwind CSS 4, Lucide Icons | Role-aware SPA, API client, responsive UI |
| Backend | Python 3.13 (3.11+), FastAPI, Pydantic v2, pydantic-settings | REST APIs, validation, auth, business logic |
| ORM & Migrations | SQLAlchemy 2.x, Alembic | Database models, queries, schema migrations |
| Database & Vector Store | PostgreSQL 17, `pgvector` | Relational storage & HNSW cosine similarity search |
| AI Provider | Google Gemini (`google-genai`) | Embeddings (`gemini-embedding-001`), Agent 1 & Agent 2 |
| Orchestration | n8n (Docker) | Event-driven AI workflow, branching, retries |
| Testing | pytest, TypeScript (`tsc -b`), Vite build | Unit, integration, RBAC, pgvector, and build verification |

---

## Project Structure

```text
CampusHelpDesk/
├── app/
│   ├── main.py                        # FastAPI entrypoint, outbox/recovery loop, /health
│   ├── api/router.py                  # /api/v1 router registration & /health/database
│   ├── agents/
│   │   ├── router.py                  # Internal /agents/agent1 & agent2 endpoints
│   │   ├── agent1/                    # Prompt, schemas, validator, Gemini provider, evaluator
│   │   └── agent2/                    # Prompt, schemas, validator, Gemini provider, evaluator
│   ├── core/                          # Config, DB, security, exceptions, outbox, n8n client, embeddings
│   └── modules/                       # auth, departments, knowledge, ai_conversations, tickets, notifications, reporting
├── alembic/                           # Database migrations (head: 20261220_0005)
├── docker/postgres/init/              # pgvector extension init SQL
├── docs/                              # ERD, Agent 1 contract, reliability contract, API audit
├── frontend/                          # React + TypeScript + Vite + Tailwind app
│   └── src/
│       ├── auth/                      # Token storage, AuthContext, ProtectedRoute
│       ├── components/                # LoadingScreen, TicketBadges, TicketDraftCard
│       ├── layouts/                   # DashboardLayout (responsive sidebar & header)
│       ├── pages/                     # Login, Register, Dashboard, Assistant, MyTickets, StaffTickets, TicketDetail, Admin pages
│       ├── services/                  # apiClient, authService, chatService, ticketService, adminService
│       └── types/                     # TypeScript API contracts
├── n8n/workflows/                     # Secret-free backup of active n8n workflow JSON
├── scripts/
│   └── seed_demo_data.py              # Idempotent presentation demo dataset seeder
├── tests/                             # Automated pytest suite & synthetic evaluation fixtures
├── docker-compose.yml                 # Local PostgreSQL 17 + pgvector Compose config
├── alembic.ini
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## Installation & Local Setup (Windows PowerShell)

### Prerequisites
- **Git**
- **Python 3.11+** (verified on Python 3.13)
- **Node.js 20+** and **npm**
- **Docker Desktop** (for PostgreSQL/pgvector and n8n)
- **Gemini API key** (for live embeddings and Agent 1/2 analysis)

### 1. Clone the repository
```powershell
git clone https://github.com/charan20084/CampusDesk.git
cd CampusDesk
```

### 2. Configure backend environment
```powershell
Copy-Item .env.example .env
```
Edit `.env` with your local PostgreSQL password, JWT secret, n8n tokens/secrets, and Gemini API key. Never commit `.env`.

### 3. Configure frontend environment (optional)
By default, Vite proxies `/api` and `/health` to `http://localhost:8000`:
```powershell
Copy-Item frontend\.env.example frontend\.env
```

### 4. Start PostgreSQL + pgvector
```powershell
docker compose up -d postgres
docker compose ps
```

### 5. Install Python dependencies & run migrations
```powershell
pip install -r requirements.txt
alembic upgrade head
```

### 6. Start n8n (Docker)
Run n8n with access to `CAMPUSDESK_BACKEND_BASE_URL=http://host.docker.internal:8000/api/v1`, `N8N_SERVICE_TOKEN`, `N8N_WEBHOOK_SECRET`, `NODE_FUNCTION_ALLOW_BUILTIN=crypto`, and `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`. Import `n8n/workflows/campusdesk_ai_message_processing.json` into n8n and publish/activate it.

### 7. Start FastAPI backend
```powershell
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### 8. Start React frontend
```powershell
npm --prefix frontend install
npm --prefix frontend run dev
```

### Local Access URLs
- **Frontend:** http://127.0.0.1:5173
- **FastAPI Backend:** http://localhost:8000
- **Interactive API Docs (Swagger):** http://localhost:8000/docs
- **n8n Editor:** http://localhost:5678

---

## Environment Variables

All backend settings are loaded from `.env` via `app/core/config.py`:

| Variable | Required | Purpose | Example |
| --- | --- | --- | --- |
| `APP_NAME` | No | Service name | `CampusDesk` |
| `APP_ENV` | No | Environment (`development` / `production`) | `development` |
| `DEBUG` | No | Debug mode (must be `false` in production) | `false` |
| `API_V1_PREFIX` | No | API route prefix | `/api/v1` |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | Yes (Docker) | PostgreSQL container config | `campusdesk` / `postgres` / `your_password` |
| `DATABASE_URL` | Yes | SQLAlchemy PostgreSQL connection URI | `postgresql+psycopg2://postgres:your_password@localhost:5432/campusdesk` |
| `JWT_SECRET_KEY` | Yes (prod >=32 chars) | HS256 JWT signing key | `change-this-to-a-long-random-secret` |
| `JWT_ALGORITHM` | No | JWT signing algorithm | `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | Access token TTL | `60` |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | Refresh token TTL | `7` |
| `N8N_WEBHOOK_BASE_URL` | Yes | Base URL for n8n webhooks | `http://localhost:5678/webhook` |
| `N8N_SERVICE_TOKEN` | Yes | Shared service auth header (`X-Service-Token`) | `change-this-n8n-service-token` |
| `N8N_WEBHOOK_SECRET` | Yes | HMAC-SHA256 signing secret | `change-this-n8n-hmac-secret` |
| `N8N_TIMEOUT_SECONDS` | No | Outbound webhook timeout | `10.0` |
| `N8N_SIGNATURE_TTL_SECONDS` | No | Replay/clock-skew window | `300` |
| `OUTBOX_DISPATCHER_ENABLED` | No | Enable background outbox worker | `true` |
| `OUTBOX_POLL_INTERVAL_SECONDS` | No | Outbox poll interval | `2.0` |
| `OUTBOX_BATCH_SIZE` | No | Events per poll batch | `10` |
| `OUTBOX_MAX_ATTEMPTS` | No | Max delivery retries | `5` |
| `OUTBOX_BASE_BACKOFF_SECONDS` | No | Exponential retry base backoff | `5.0` |
| `OUTBOX_MAX_BACKOFF_SECONDS` | No | Retry backoff cap | `300.0` |
| `OUTBOX_LOCK_TIMEOUT_SECONDS` | No | Stale outbox lock reclaim threshold | `60` |
| `AI_MESSAGE_ACK_LEASE_SECONDS` | No | Initial acknowledgement lease (5–300s) | `30` |
| `AI_MESSAGE_LEASE_SECONDS` | No | Active worker lease (15–600s) | `180` |
| `AI_MESSAGE_MAX_LEASE_RENEWALS` | No | Max lease renewals per attempt | `3` |
| `AI_MESSAGE_MAX_RECOVERY_ATTEMPTS` | No | Max stale-processing recoveries | `3` |
| `GEMINI_API_KEY` | Yes (live AI/RAG) | Gemini API key | `your_gemini_api_key_here` |
| `GEMINI_EMBEDDING_MODEL` | No | Embedding model | `gemini-embedding-001` |
| `GEMINI_EMBEDDING_DIMENSIONS` | No | pgvector embedding size | `768` |
| `GEMINI_MAX_INPUT_TOKENS` / `GEMINI_TOKEN_SAFETY_MARGIN` | No | Chunk token budget | `2048` / `32` |
| `GEMINI_TIMEOUT_SECONDS` | No | Embedding request timeout | `15.0` |
| `GEMINI_AGENT1_MODEL` / `TIMEOUT_SECONDS` / `MAX_RETRIES` / `TEMPERATURE` | No | Agent 1 model config | `gemini-3.5-flash-lite` / `30.0` / `2` / `0.0` |
| `GEMINI_AGENT2_MODEL` / `TIMEOUT_SECONDS` / `MAX_RETRIES` / `TEMPERATURE` | No | Agent 2 model config | `gemini-3.5-flash-lite` / `30.0` / `2` / `0.0` |

Frontend variable (`frontend/.env`):
- `VITE_API_BASE_URL` (optional, default `/api/v1`).

> **n8n secrets:** Store `N8N_SERVICE_TOKEN` and `N8N_WEBHOOK_SECRET` in your local n8n container environment (e.g., `C:\n8n-local\.env`) — never inside exported workflow JSON files.

---

## Database & Knowledge Base

- **Migrations:** Managed with Alembic (`alembic upgrade head`). Head revision: `20261220_0005_ai_message_claim_lease`.
- **pgvector:** Enabled via `docker/postgres/init/01_enable_pgvector.sql` with `vector(768)` embeddings and an HNSW index (`ix_document_chunks_embedding_hnsw`).
- **Knowledge Ingestion & Citations:** Documents are registered, approved, chunked, and embedded via Gemini (`gemini-embedding-001`), then searched using `POST /api/v1/internal/knowledge/search`. Search returns signed retrieval receipts; Agent 2 verifies provenance so only real approved chunks can be cited.

---

## Demo Data

An **idempotent** seed script is provided at `scripts/seed_demo_data.py` to populate a realistic college dataset without deleting or modifying existing records:

```powershell
$env:CAMPUSDESK_DEMO_PASSWORD = "<strong-demo-password>"
python scripts/seed_demo_data.py
```

Current demo dataset (safe to re-run; creates zero duplicates on subsequent runs):
- **23 users:** 12 students, 4 faculty, 6 staff (1 per department), 1 admin (`@campusdesk-demo.edu`)
- **6 departments** and **12 categories**
- **28 tickets** across all statuses and priorities, **52 ticket messages** (public replies + internal staff notes), **85 status history events**, **22 assignment history events**
- **5 AI conversations** (grounded answer with citation, clarification turn, confirmed ticket draft linked to a ticket, pending draft ready to confirm, simple info query) and **2 ticket drafts**

No demo passwords are stored in the repository.

---

## API Overview

Interactive Swagger documentation is available at `http://localhost:8000/docs`. All routes are mounted under `/api/v1`:

- **Health:** `GET /health`, `GET /api/v1/health/database`
- **Authentication:** `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`
- **Users:** `GET /users/me`, `GET /users`, `POST /users`, `GET /users/{user_id}`, `PATCH /users/{user_id}/status`
- **Conversations & Drafts:** `POST /conversations`, `GET /conversations`, `GET /conversations/{id}/messages`, `POST /conversations/{id}/messages`, `GET /conversations/{id}/drafts`, `POST /conversations/{id}/drafts/{draft_id}/confirm`, `POST /conversations/{id}/drafts/{draft_id}/dismiss`
- **Tickets:** `POST /tickets`, `GET /tickets`, `GET /tickets/{id}`, `POST /tickets/{id}/claim`, `POST /tickets/{id}/unclaim`, `PATCH /tickets/{id}/status`, `POST /tickets/{id}/reopen`, `GET /tickets/{id}/messages`, `POST /tickets/{id}/messages`, `GET /tickets/{id}/history/status`, `GET /tickets/{id}/history/assignments`
- **Departments & Categories:** `POST /departments`, `GET /departments`, `POST /categories`, `GET /categories`, `POST /staff/assignments`, `GET /departments/{id}/staff`, `PATCH /staff/me/availability`
- **Knowledge:** `POST /knowledge/documents`, `POST /knowledge/documents/{id}/approve`, `POST /knowledge/documents/{id}/archive`, `GET /knowledge/documents`
- **Internal (n8n, service-token + HMAC):**
  - `GET /internal/conversations/{id}/context`
  - `POST /internal/conversations/{id}/messages/{message_id}/claim`
  - `POST /internal/conversations/{id}/messages/{message_id}/renew`
  - `POST /internal/conversations/{id}/messages/{message_id}/agent1-result`
  - `POST /internal/conversations/{id}/ai-callback`
  - `GET /internal/departments/taxonomy`, `GET /internal/departments/{id}/eligible-staff`
  - `GET /internal/knowledge/approved-documents`, `PATCH /internal/knowledge/documents/{id}/ingestion-status`, `POST /internal/knowledge/search`
  - `POST /internal/agents/agent1/analyze`, `POST /internal/agents/agent2/analyze`

---

## Security & Authorization

- Scrypt password hashing, HS256 JWT access tokens, and rotating refresh tokens with `family_id` reuse detection.
- In-memory rate limiting on auth routes (e.g., 20 login requests / 60s per IP).
- Role-based access control (`STUDENT`, `FACULTY`, `STAFF`, `ADMIN`) enforced on FastAPI routes and mirrored in React `ProtectedRoute` guards.
- Students and faculty can view/reply only to their own tickets; internal staff notes (`is_internal_note=true`) are filtered out by the backend.
- Internal n8n endpoints require `X-Service-Token`, and mutating calls require `X-CampusDesk-Timestamp` + `X-CampusDesk-Signature` (HMAC-SHA256).
- Sensitive grievances bypass ordinary RAG search and mask previews in the admin activity table.

---

## Testing

```powershell
# Complete backend test suite (SQLite + live PostgreSQL/pgvector integration tests)
python -m pytest -q

# Frontend TypeScript check & production build
npm --prefix frontend run build
```

Verified results before release:
- **Backend pytest suite:** `129 passed, 0 failed` (1 Starlette deprecation warning).
- **Frontend build (`tsc -b && vite build`):** Passed with 0 TypeScript errors.
- **Live E2E integration:** Verified full flow through Vite proxy → FastAPI → Outbox → n8n → Gemini Agent 1 → pgvector RAG → Gemini Agent 2 → Signed Callback → React.

---

## Presentation Demo Flow

1. Sign in as a **Student** (`student1@campusdesk-demo.edu`) and open **AI Assistant**.
2. Show the grounded library hours answer with its approved document citation chip.
3. Open the pending ticket draft conversation and click **Confirm & Create Ticket** → follow **View Ticket →**.
4. Sign in as **Staff** (`staff.hostel@campusdesk-demo.edu` or `staff.it@campusdesk-demo.edu`), claim a ticket, update status, and add both a public reply and an internal note.
5. Sign back in as **Student** to show the public reply and status history while verifying the internal note remains hidden.
6. Sign in as **Admin** (`admin@campusdesk-demo.edu`) to show live KPIs, department distribution, user directory, and departments overview.

---

## Roadmap & Future Scope

- **Completed:** FastAPI backend, PostgreSQL + pgvector RAG, Agent 1 & Agent 2, n8n workflow (`jDZ4pKrAwlgetCF9`), React + TypeScript + Vite frontend (Auth, AI Assistant, Ticket Drafts, Staff Queue, Admin Dashboard, Student/Faculty Ticket Tracking), and idempotent demo dataset.
- **Planned (not yet implemented):** Knowledge Base admin UI (`/knowledge`), production CORS/reverse-proxy deployment configuration, and intended long-term migration from FastAPI + React to **Serverpod + Flutter**.

---

## Contributors & License

- **Repository:** [charan20084/CampusDesk](https://github.com/charan20084/CampusDesk)
- **License:** No license file is currently present in this repository. All rights reserved until a license is selected and added.
