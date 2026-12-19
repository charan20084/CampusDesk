# CampusDesk Backend

## 1. Project Overview
**CampusDesk** is an AI-powered centralized college helpdesk platform for students, faculty, department staff, and administrators (built for the Yugmora 2026 hackathon). Users can ask policy/procedure questions via AI, escalate unresolved issues into tracked support tickets upon explicit confirmation, and communicate with assigned department staff.

FastAPI serves as the temporary backend, structured as a clean modular monolith to simplify future migration to **Serverpod**.

## 2. Technology Stack
- **Language**: Python 3.13
- **Web Framework**: FastAPI
- **ORM**: SQLAlchemy 2.x
- **Database**: PostgreSQL 17 with `pgvector`
- **Validation & Settings**: Pydantic v2 & `pydantic-settings`
- **Migrations**: Alembic
- **Containerization**: Docker & Docker Compose
- **Workflow Orchestration (external)**: n8n

## 3. Project Structure
```text
CampusHelpDesk/
├── app/
│   ├── main.py                 # FastAPI entrypoint & /health
│   ├── api/
│   │   └── router.py           # /api/v1 router & /api/v1/health/database
│   ├── core/
│   │   ├── config.py           # Environment-based settings
│   │   ├── database.py         # SQLAlchemy engine, SessionLocal, Base, get_db
│   │   ├── dependencies.py     # Auth & n8n verification dependencies
│   │   ├── exceptions.py       # Domain exceptions & handlers
│   │   ├── n8n_client.py       # Outbound n8n webhook dispatcher
│   │   ├── security.py         # scrypt hashing, JWT HS256, HMAC signing
│   │   └── types.py            # Portable EmbeddingVector (pgvector / JSON)
│   ├── models/
│   │   └── base.py             # Shared declarative Base export
│   └── modules/
│       ├── auth/
│       ├── ai_conversations/
│       ├── knowledge/
│       ├── tickets/
│       ├── departments/
│       ├── notifications/
│       └── reporting/
├── alembic/                    # Database migrations
├── docker/postgres/init/       # pgvector init SQL
├── docs/ERD.md                 # Initial Entity Relationship Design
├── tests/                      # Automated pytest suite
├── docker-compose.yml
├── alembic.ini
├── requirements.txt
├── .env.example
└── .gitignore
```

## 4. Prerequisites
- Python 3.11+ (verified on Python 3.13.5)
- Docker Desktop (running)

## 5. Environment Configuration
Copy `.env.example` to `.env` and fill in your local credentials:
```powershell
Copy-Item .env.example .env
```
- When running FastAPI directly on the host, set `DATABASE_URL` to use `localhost:5432`.
- When running FastAPI inside Docker on the same Compose network, set the host to the Compose service name `postgres` (`postgres:5432`).
- Never commit `.env` (already excluded in `.gitignore`).

## 6. Docker PostgreSQL Startup
Start the PostgreSQL 17 + `pgvector` service:
```powershell
docker compose up -d postgres
```
Check container status and health:
```powershell
docker compose ps
```
> Note: If an existing `pgvector/pgvector:pg17` container is already bound to port `5432`, do not start a second instance on the same port.

## 7. Enable & Verify `pgvector`
The initialization script [01_enable_pgvector.sql](docker/postgres/init/01_enable_pgvector.sql) and initial Alembic migration both run:
```sql
CREATE EXTENSION IF NOT EXISTS vector;
```
To verify `pgvector` manually inside the running container:
```powershell
docker exec -it <container_name> psql -U postgres -d campusdesk -c "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';"
```

## 8. Run FastAPI
Start the development server:
```powershell
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
Health endpoints:
- `GET http://localhost:8000/health`
- `GET http://localhost:8000/api/v1/health/database`

## 9. Run Tests
```powershell
python -m pytest -v
```

## 10. Run Alembic Migrations
Once `alembic` is installed (`pip install -r requirements.txt`) and PostgreSQL is reachable via `DATABASE_URL`:
```powershell
alembic upgrade head
```
To generate a new migration after model changes:
```powershell
alembic revision --autogenerate -m "describe_change"
```
