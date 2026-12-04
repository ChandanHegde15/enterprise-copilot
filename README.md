# Enterprise Copilot

An AI assistant that answers questions from a company's own documents, with verifiable citations, strict workspace isolation, and a self-hosted open model (no third-party AI APIs).

> Status: **in development**. See [FINAL_PLAN.md](FINAL_PLAN.md) for scope and the module plan, and [PROGRESS.md](PROGRESS.md) for current status.

## Run locally (Windows / macOS / Linux)

Requirements: Python 3.12, Docker Desktop.

```bash
# 1. Start PostgreSQL and Qdrant
docker compose up -d

# 2. Backend environment
cd backend
python -m venv .venv            # Windows: py -3.12 -m venv .venv
.venv/Scripts/activate          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
cp ../.env.example .env         # optional; defaults match docker compose

# 3. Database schema
alembic upgrade head

# 4. Run the API  →  http://127.0.0.1:8000/docs
uvicorn app.main:create_app --factory --reload
```

> Use `127.0.0.1`, not `localhost`, in database URLs on Windows: `localhost` tries IPv6 first and adds ~2 s to every new connection.

## Tests

```bash
cd backend
pytest -q                     # unit tests + DB tests (DB tests skip if Postgres is not running)
pytest -q -m "not integration"   # unit tests only, nothing needs to be running
ruff check . && ruff format --check .
```

## Project layout

| Path | Contents |
|---|---|
| `backend/app/core` | Settings, logging, error format, request-ID middleware |
| `backend/app/db` | SQLAlchemy base, sessions, Alembic migrations |
| `backend/app/models.py` | ORM models (users, workspaces, memberships) |
| `backend/app/api` | HTTP routes |
| `backend/tests` | Unit tests; `tests/integration` needs PostgreSQL |
| `infra/` | Local service configuration |
