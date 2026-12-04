# Enterprise Copilot

An AI assistant that answers questions from a company's own documents, with verifiable citations, strict workspace isolation, and a self-hosted open model (no third-party AI APIs).

> Status: **in development**. See [FINAL_PLAN.md](FINAL_PLAN.md) for scope and the module plan.

## What works so far

| Module | Features |
|---|---|
| M1 Backend foundation | FastAPI app, settings from env, JSON logs with request IDs, RFC 9457 error responses, `/health` and `/ready`, PostgreSQL schema with Alembic migrations, CI |
| M2 Login + workspaces | Google Sign-In (OIDC with PKCE), server-side sessions in an httpOnly cookie, workspaces with owner/member roles, add members by email, cross-workspace isolation (outsiders get 404) |
| M3 Document ingestion | Upload PDF, Markdown and text files (type, content and size checks), original files stored, text extracted with page numbers and headings, overlapping chunks, duplicate detection by content hash, delete removes rows and the stored file |
| M4 Indexing + hybrid search | Background indexing into Qdrant (dense `bge-small-en-v1.5` embeddings + BM25 keywords, CPU-only via fastembed), status `ready` → `indexed`/`failed` with retry, `/search` in four modes (dense, BM25, hybrid with RRF fusion, hybrid + cross-encoder rerank), every result with its document, page and heading, two layers of workspace isolation, delete removes the vectors |
| M5 Grounded answers | Questions answered by a self-hosted Qwen3 model (OpenAI-compatible API: Ollama locally) as short claims, each with a passage ID and a word-for-word quote; a citation checker in code removes any citation whose passage or quote is not real; "insufficient evidence" when the documents do not cover the question; an extractive fallback (best passages, quoted and cited) when the model is down; conversations, messages with an audit trail (model, prompt version, search mode, latency, evidence), thumbs up/down feedback |

Next: GitHub connector and retrieval evaluation (M6).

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

The search models (~150 MB) download on first use into `.cache/models` at the repository root (`MODEL_CACHE_DIR` changes this).

> Use `127.0.0.1`, not `localhost`, in database URLs on Windows: `localhost` tries IPv6 first and adds ~2 s to every new connection.

## Sign in

- **Google:** create an OAuth client (Google Cloud Console → Google Auth Platform → Clients, type "Web application") with the redirect URI `http://127.0.0.1:8000/api/v1/auth/google/callback`, and put its ID and secret in `backend/.env`. While the app is in "Testing", only the Gmail addresses listed as test users can sign in.
- Then open http://127.0.0.1:8000/api/v1/auth/google/login (use `127.0.0.1`, not `localhost`, so the cookie matches). You land on `/api/v1/auth/me`.
- **Dev login** (local and tests only, disabled in production): `POST /api/v1/auth/dev-login` with `{"email": "you@example.com"}`.

## API (so far)

| Method and path | Purpose |
|---|---|
| `GET /health`, `GET /ready` | Liveness; database and Qdrant readiness |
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
| `POST /api/v1/workspaces/{id}/documents/{doc}/reindex` | Index the document again (e.g. after `failed`); safe to repeat |
| `DELETE /api/v1/workspaces/{id}/documents/{doc}` | Delete the stored file, the vectors, the chunks and the document (uploader or owner) |
| `POST /api/v1/workspaces/{id}/conversations`, `GET .../conversations` | Start a conversation (optional `title`); list yours, most recent first |
| `GET /api/v1/workspaces/{id}/conversations/{conv}`, `DELETE ...` | A conversation with its messages, citations and your feedback; delete it |
| `POST /api/v1/workspaces/{id}/conversations/{conv}/messages` | Ask: `{"question": "..."}`. Returns the question and the answer: `status` (`answered`, `insufficient_evidence`, `fallback`), `content` with `[n]` markers, `claims`, `citations` (file, page, heading, quote, chunk) and the audit fields |
| `POST /api/v1/workspaces/{id}/messages/{msg}/feedback` | `{"rating": 1}` or `-1`, optional `comment`; sending again replaces your vote |
| `POST /api/v1/workspaces/{id}/search` | `{"query": "...", "mode": "hybrid", "top_k": 10}`; modes `dense`, `bm25`, `hybrid`, `hybrid_rerank`. Returns passages with document, page, heading and score |

After upload a document is `ready`; indexing then runs in the background until it is `indexed` (searchable) or `failed`.

## Search and isolation

- One Qdrant collection; each chunk is a point with a `dense` vector (meaning) and a `bm25` sparse vector (exact words such as error codes; Qdrant applies IDF). The payload holds only IDs.
- Hybrid fuses both rankings with Reciprocal Rank Fusion: in the local check, BM25 alone finds `E4021` but misses "vacation allowance" (the text says "paid leave"), dense finds the paraphrase, and hybrid finds both.
- Every vector query takes the workspace ID as a required argument and filters by it (a tenant index); the hits are then joined to PostgreSQL with the workspace filter applied again. Leak tests cover each layer and fail when that layer's filter is removed.
- Memory (measured on CPU): the API with the embedding models is ~400 MB with `EMBED_BATCH_SIZE=8`, `MODEL_THREADS=1`; the reranker adds ~330 MB, so `RERANK_ENABLED=false` on 512 MB servers.

## Grounded answers

1. Hybrid search over the workspace (`ANSWER_SEARCH_MODE`, top `ANSWER_TOP_K` passages).
2. Evidence check: if the closest passage's cosine similarity is below `MIN_EVIDENCE_SCORE` (0.6), the answer is "insufficient evidence" and the model is not called. In the local check, questions covered by the handbook scored 0.78–0.83 and unrelated ones 0.41–0.48.
3. The model (prompt `v1`) sees the passages as `<evidence id="E1">…</evidence>`, is told to treat them as data rather than instructions, and replies in JSON: `{"insufficient_evidence": …, "claims": [{"text": …, "citations": [{"id": "E1", "quote": …}]}]}`.
4. The citation checker keeps a citation only if its ID was given to the model and its quote occurs in that passage (case, spacing, curly quotes and `...` tolerated). Claims left without a citation are dropped, so every sentence shown has a source.
5. If the model is turned off, unreachable, slow, or returns nothing verifiable, the answer falls back to the best sentences of the top passages, quoted and cited (`status: "fallback"`).
6. The answer is stored with its model, prompt version, search mode, latency, evidence score, passages considered and rejected citations. Conversations are private to the member who started them.

Local model: `ollama pull qwen3:4b` (2.5 GB; fits a 4 GB GPU) and keep the default `LLM_BASE_URL`. Measured on a GTX 1650: 5–7 s per answer once the model is loaded, ~20 s for the first question.

Interactive docs: http://127.0.0.1:8000/docs (local only).

## Tests

```bash
cd backend
pytest -q                     # unit + integration tests (skip if Postgres/Qdrant are not running; no model needed)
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
| `backend/app/search` | Models (embeddings, BM25, reranker), the Qdrant store, background indexing, search modes |
| `backend/app/answers` | Model client (OpenAI-compatible), prompt v1 and answer schema, citation checker, extractive fallback, answer pipeline |
| `backend/tests` | Unit tests; `tests/integration` needs PostgreSQL and Qdrant |
| `infra/` | Local service configuration |
