# Enterprise Copilot

An AI assistant that answers questions from a company's own documents, with verifiable citations, strict workspace isolation, and a self-hosted open model (no third-party AI APIs).

> Status: **in development**. See [FINAL_PLAN.md](FINAL_PLAN.md) for scope and the module plan.

## What works so far

| Module | Features |
|---|---|
| M1 Backend foundation | FastAPI app, settings from env, JSON logs with request IDs, RFC 9457 error responses, `/health` and `/ready`, PostgreSQL schema with Alembic migrations, CI |
| M2 Login + workspaces | Google Sign-In (OIDC with PKCE), server-side sessions in an httpOnly cookie, workspaces with owner/member roles, add members by email, cross-workspace isolation (outsiders get 404) |
| M3 Document ingestion | Upload PDF, Markdown and text files (type, content and size checks), original files stored, text extracted with page numbers and headings, overlapping chunks, duplicate detection by content hash, delete removes rows and the stored file |

Next: embeddings and hybrid search (M4).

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
cp ../.env.example .env         # then fill in GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET

# 3. Database schema
alembic upgrade head

# 4. Run the API  →  http://127.0.0.1:8000/docs
uvicorn app.main:create_app --factory --reload
```

> Use `127.0.0.1`, not `localhost`, in database URLs on Windows: `localhost` tries IPv6 first and adds ~2 s to every new connection.

## Sign in

- **Google:** create an OAuth client (Google Cloud Console → Google Auth Platform → Clients, type "Web application") with the redirect URI `http://127.0.0.1:8000/api/v1/auth/google/callback`, and put its ID and secret in `backend/.env`. While the app is in "Testing", only the Gmail addresses listed as test users can sign in.
- Then open http://127.0.0.1:8000/api/v1/auth/google/login (use `127.0.0.1`, not `localhost`, so the cookie matches). You land on `/api/v1/auth/me`.
- **Dev login** (local and tests only, disabled in production): `POST /api/v1/auth/dev-login` with `{"email": "you@example.com"}`.

## API (so far)

| Method and path | Purpose |
|---|---|
| `GET /health`, `GET /ready` | Liveness; database readiness |
| `GET /api/v1/auth/google/login` | Start Google Sign-In |
| `GET /api/v1/auth/google/callback` | Google redirects here; creates the session |
| `GET /api/v1/auth/me` | The signed-in user |
| `POST /api/v1/auth/logout` | End the session |
| `POST /api/v1/workspaces`, `GET /api/v1/workspaces` | Create a workspace (you become owner); list yours |
| `GET /api/v1/workspaces/{id}` | One workspace (404 if you are not a member) |
| `GET /api/v1/workspaces/{id}/members` | List members |
| `POST /api/v1/workspaces/{id}/members` | Add a member by email (owner only; the person must have signed in once) |
| `POST /api/v1/workspaces/{id}/documents` | Upload a file (multipart field `file`; `.pdf`, `.md`, `.txt`; 20 MB max). 409 if the same content is already in the workspace |
| `GET /api/v1/workspaces/{id}/documents` | List documents, newest first |
| `GET /api/v1/workspaces/{id}/documents/{doc}` | One document with its status, page count and chunk count |
| `GET /api/v1/workspaces/{id}/documents/{doc}/chunks` | The document's chunks with page numbers and headings |
| `DELETE /api/v1/workspaces/{id}/documents/{doc}` | Delete the document, its chunks and the stored file (uploader or owner) |

Interactive docs: http://127.0.0.1:8000/docs (local only).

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
| `backend/app/models.py` | ORM models (users, workspaces, memberships, login sessions, documents, chunks) |
| `backend/app/api` | HTTP routes |
| `backend/app/auth` | Google Sign-In, sessions, the current-user dependency |
| `backend/app/workspaces` | Workspace access control, reused by every workspace-scoped endpoint |
| `backend/app/ingestion` | File checks, text extraction (PDF pages, Markdown headings) and chunking |
| `backend/app/storage` | Storage for original files (a local folder in development) |
| `backend/tests` | Unit tests; `tests/integration` needs PostgreSQL |
| `infra/` | Local service configuration |
