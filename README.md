# Enterprise Copilot

An AI assistant that answers questions from a company's own documents, with verifiable citations, strict workspace isolation, and a self-hosted open model (no third-party AI APIs).

![Answer with a citation open in the evidence panel](docs/screenshots/chat-evidence.png)

> Status: **in development**. See [FINAL_PLAN.md](FINAL_PLAN.md) for scope and the module plan.

## What works so far

| Module | Features |
|---|---|
| M1 Backend foundation | FastAPI app, settings from env, JSON logs with request IDs, RFC 9457 error responses, `/health` and `/ready`, PostgreSQL schema with Alembic migrations, CI |
| M2 Login + workspaces | Google Sign-In (OIDC with PKCE), server-side sessions in an httpOnly cookie, workspaces with owner/member roles, add members by email, cross-workspace isolation (outsiders get 404) |
| M3 Document ingestion | Upload PDF, Word, PowerPoint, Excel, Markdown and text files (type, content and size checks), original files stored, text extracted with page numbers and headings, overlapping chunks, duplicate detection by content hash, delete removes rows and the stored file |
| M4 Indexing + hybrid search | Background indexing into Qdrant (dense `bge-small-en-v1.5` embeddings + BM25 keywords, CPU-only via fastembed), status `ready` → `indexed`/`failed` with retry, `/search` in four modes (dense, BM25, hybrid with RRF fusion, hybrid + cross-encoder rerank), every result with its document, page and heading, two layers of workspace isolation, delete removes the vectors |
| M5 Grounded answers | Questions answered by a self-hosted Qwen3 model (OpenAI-compatible API: Ollama locally) as short claims, each with a passage ID and a word-for-word quote; a citation checker in code removes any citation whose passage or quote is not real; "insufficient evidence" when the documents do not cover the question; an extractive fallback (best passages, quoted and cited) when the model is down; conversations, messages with an audit trail (model, prompt version, search mode, latency, evidence), thumbs up/down feedback |
| M6 GitHub connector + evaluation | Public GitHub repositories as sources (Markdown, text and code files chosen by globs), manual sync by commit: only files whose git blob SHA changed are downloaded and re-indexed, removed files leave search, a source can be pinned to a branch, tag or commit; deleting a source purges its documents, vectors and files. A 30-question retrieval evaluation of the four search modes on the httpx docs ([report](backend/eval/REPORT.md)) |
| M7 Frontend | React + Vite single-page app: Google or dev sign-in, workspace switcher, sources and documents (drag-and-drop upload with progress, live indexing status, GitHub repositories with a sync diff, retry, delete), chat (the question shows at once, progress while answering, `[n]` citation chips with the quote on hover, an evidence panel with the passage, its neighbours and the quote highlighted, clear "insufficient evidence" and "model offline" states, feedback, details, history), members. API types are generated from the backend's OpenAPI schema |
| M8 Deployment (in progress) | Public site on Vercel, API on Render (Docker image with the search models built in), Neon PostgreSQL, Qdrant Cloud; uploaded files kept in a second, separate database with a per-workspace limit; Google sign-in on the public URL; a production smoke test; Word (.docx), PowerPoint (.pptx, one section per slide) and Excel (.xlsx, rows as "Column: value") uploads with zip-bomb and legacy-format checks |

Live demo: **https://enterprise-copilotai.vercel.app** (sign in with Google). To stay at $0 with no card, the public site answers with quoted, cited passages (the extractive fallback) instead of a hosted model; generated answers from Qwen3 run locally with Ollama. See [Deployment](#deployment).

| Sources and documents | "Insufficient evidence" instead of a guess |
|---|---|
| ![Sources page](docs/screenshots/sources.png) | ![Insufficient evidence](docs/screenshots/chat-insufficient.png) |

## Run locally (Windows / macOS / Linux)

Requirements: Python 3.12, Node.js 24, Docker Desktop. For generated answers: [Ollama](https://ollama.com) with `qwen3:4b` (without it, answers fall back to quoted passages).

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

# 5. In a second terminal: the web app  →  http://127.0.0.1:5173
cd frontend
npm install
npm run dev
```

The web app talks only to its own origin: Vite forwards `/api` to the API on port 8000 (in production a Vercel rewrite does the same), so the session cookie stays first-party.

The search models (~150 MB) download on first use into `.cache/models` at the repository root (`MODEL_CACHE_DIR` changes this).

> Use `127.0.0.1`, not `localhost`, in database URLs on Windows: `localhost` tries IPv6 first and adds ~2 s to every new connection.

## Sign in

- **Google:** create an OAuth client (Google Cloud Console → Google Auth Platform → Clients, type "Web application") with the redirect URI `http://127.0.0.1:8000/api/v1/auth/google/callback`, and put its ID and secret in `backend/.env`. While the app is in "Testing", only the Gmail addresses listed as test users can sign in.
- Open http://127.0.0.1:5173 (use `127.0.0.1`, not `localhost`, so the cookie matches) and choose **Continue with Google**. After sign-in you return to the page you asked for (`POST_LOGIN_REDIRECT_URL` points at the web app).
- **Dev login** (local and tests only, disabled in production): the login page shows a password-less form, backed by `POST /api/v1/auth/dev-login` with `{"email": "you@example.com"}`. The page only offers the sign-in methods the server has (`GET /api/v1/auth/providers`).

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
| `GET /api/v1/workspaces/{id}/documents` | List documents, newest first (`?source_id=` for one source's files) |
| `GET /api/v1/workspaces/{id}/documents/{doc}` | One document with its status, page count and chunk count |
| `GET /api/v1/workspaces/{id}/documents/{doc}/chunks` | The document's chunks with page numbers and headings |
| `POST /api/v1/workspaces/{id}/documents/{doc}/reindex` | Index the document again (e.g. after `failed`); safe to repeat |
| `DELETE /api/v1/workspaces/{id}/documents/{doc}` | Delete the stored file, the vectors, the chunks and the document (uploader or owner) |
| `POST /api/v1/workspaces/{id}/conversations`, `GET .../conversations` | Start a conversation (optional `title`); list yours, most recent first |
| `GET /api/v1/workspaces/{id}/conversations/{conv}`, `DELETE ...` | A conversation with its messages, citations and your feedback; delete it |
| `POST /api/v1/workspaces/{id}/conversations/{conv}/messages` | Ask: `{"question": "..."}`. Returns the question and the answer: `status` (`answered`, `insufficient_evidence`, `fallback`), `content` with `[n]` markers, `claims`, `citations` (file, page, heading, quote, chunk) and the audit fields |
| `POST /api/v1/workspaces/{id}/messages/{msg}/feedback` | `{"rating": 1}` or `-1`, optional `comment`; sending again replaces your vote |
| `POST /api/v1/workspaces/{id}/sources` | Add a public GitHub repository: `{"repository": "encode/httpx", "ref": "master", "include_globs": ["docs/**/*.md"]}` (`ref` defaults to the default branch, globs to `**/*.md`). The first sync starts in the background. 409 if the repository is already a source |
| `GET /api/v1/workspaces/{id}/sources`, `GET .../sources/{src}` | Sources with status (`syncing`, `synced`, `failed`), last commit, file count and what the last sync added, changed, removed and skipped |
| `PATCH /api/v1/workspaces/{id}/sources/{src}` | Change `ref` or `include_globs` (applies at the next sync; whoever added the source, or the owner) |
| `POST /api/v1/workspaces/{id}/sources/{src}/sync` | Sync again (any member). 409 while a sync is running |
| `DELETE /api/v1/workspaces/{id}/sources/{src}` | Delete the source and every document it brought in (whoever added it, or the owner) |
| `POST /api/v1/workspaces/{id}/search` | `{"query": "...", "mode": "hybrid", "top_k": 10}`; modes `dense`, `bm25`, `hybrid`, `hybrid_rerank`. Returns passages with document, page, heading and score |

After upload a document is `ready`; indexing then runs in the background until it is `indexed` (searchable) or `failed`.

## Search and isolation

- One Qdrant collection; each chunk is a point with a `dense` vector (meaning) and a `bm25` sparse vector (exact words such as error codes; Qdrant applies IDF). The payload holds only IDs.
- Hybrid fuses both rankings with Reciprocal Rank Fusion: in the local check, BM25 alone finds `E4021` but misses "vacation allowance" (the text says "paid leave"), dense finds the paraphrase, and hybrid finds both.
- Every vector query takes the workspace ID as a required argument and filters by it (a tenant index); the hits are then joined to PostgreSQL with the workspace filter applied again. Leak tests cover each layer and fail when that layer's filter is removed.
- Memory (measured on CPU): the API with the embedding models is ~400 MB with `EMBED_BATCH_SIZE=8`, `MODEL_THREADS=1`; the reranker adds ~330 MB, so `RERANK_ENABLED=false` on 512 MB servers.

## GitHub sources

- A sync costs two GitHub API calls: the commit the ref points to, and that commit's full file tree with each file's git blob SHA. File contents come from `raw.githubusercontent.com` pinned to the commit, and each download is checked against its blob SHA.
- Comparing blob SHAs with the stored ones gives the exact change set: **added** files are indexed, **changed** files keep their document ID and get new chunks and vectors, **removed** files (or files that no longer match the globs) are deleted from storage, Qdrant and PostgreSQL, and **unchanged** files are not downloaded at all. Each file is committed on its own, so an interrupted sync resumes where it stopped.
- Live check: syncing httpx docs from `1805ee0` to `e347fb5` changed exactly the 10 files GitHub's compare view lists; the other 13 kept their content and vectors; a resync of the same commit did nothing.
- Synced files appear as documents named by their repository path (citations show `docs/advanced/timeouts.md`); they cannot be deleted one by one, only through the repository or by deleting the source.
- Limits: public repositories only, `GITHUB_MAX_FILES` (500) matching files and `GITHUB_MAX_FILE_KB` (512) per file; binary, non-UTF-8 and empty files are skipped with a reason.

## Retrieval evaluation

`backend/eval/` holds 30 questions about the httpx docs (14 with exact identifiers, 16 paraphrased) and a script that syncs the pinned commit through the connector and scores each search mode. Mean of 3 runs:

| Mode | Recall@5 | Recall@10 | MRR | Latency |
|---|---|---|---|---|
| dense | 0.917 | 0.967 | 0.876 | 40 ms |
| bm25 | 0.867 | 0.883 | 0.747 | 25 ms |
| **hybrid** | **0.950** | **0.983** | **0.901** | 33 ms |
| hybrid_rerank | 0.867 | 0.950 | 0.869 | 2.1 s |

Hybrid stays the answer default (`ANSWER_SEARCH_MODE`). The reranker lowered quality on this corpus and costs ~2 s per query on CPU. Details, failure cases and limitations are in [REPORT.md](backend/eval/REPORT.md). Run it again with `cd backend && .venv/Scripts/python -m eval.run_eval`.

## Grounded answers

1. Hybrid search over the workspace (`ANSWER_SEARCH_MODE`, top `ANSWER_TOP_K` passages).
2. Evidence check: if the closest passage's cosine similarity is below `MIN_EVIDENCE_SCORE` (0.6), the answer is "insufficient evidence" and the model is not called. In the local check, questions covered by the handbook scored 0.78–0.83 and unrelated ones 0.41–0.48.
3. The model (prompt `v1`) sees the passages as `<evidence id="E1">…</evidence>`, is told to treat them as data rather than instructions, and replies in JSON: `{"insufficient_evidence": …, "claims": [{"text": …, "citations": [{"id": "E1", "quote": …}]}]}`.
4. The citation checker keeps a citation only if its ID was given to the model and its quote occurs in that passage (case, spacing, curly quotes and `...` tolerated). Claims left without a citation are dropped, so every sentence shown has a source.
5. If the model is turned off, unreachable, slow, or returns nothing verifiable, the answer falls back to the best sentences of the top passages, quoted and cited (`status: "fallback"`).
6. The answer is stored with its model, prompt version, search mode, latency, evidence score, passages considered and rejected citations. Conversations are private to the member who started them.

Local model: `ollama pull qwen3:4b` (2.5 GB; fits a 4 GB GPU) and keep the default `LLM_BASE_URL`. Measured on a GTX 1650: 5–7 s per answer once the model is loaded, ~20 s for the first question.

Interactive docs: http://127.0.0.1:8000/docs (local only).

## Deployment

Everything runs on free plans ($0 a month). The browser talks to one origin; Vercel forwards `/api/*` to the API, so the session cookie is first-party.

| Piece | Service | Notes |
|---|---|---|
| Web app | Vercel | Static Vite build; `frontend/vercel.json` forwards `/api/*` to Render and serves `index.html` for app routes |
| API | Render, Docker (`backend/Dockerfile`, blueprint `render.yaml`) | 512 MB RAM: one worker, reranker off, small embedding batches. Runs `alembic upgrade head`, then uvicorn behind Render's proxy |
| Database | Neon PostgreSQL | Users, workspaces, documents, chunks, conversations |
| Uploaded files | A second Neon project | Table `stored_files`; Render's disk is wiped on every deploy. 50 MB per workspace. Repository files are not stored (GitHub keeps them) |
| Vectors | Qdrant Cloud | One collection, filtered by workspace |
| Model | None in the free deployment (`LLM_ENABLED=false`) | Answers are quoted, cited passages. Every free GPU host checked needs a card (Modal) or a paid plan; `infra/modal/serve_qwen.py` serves Qwen3-4B on vLLM for anyone who can add one |
| Keep-alive | GitHub Actions (`.github/workflows/keepalive.yml`) | Calls `/ready` every 10 minutes so the free services stay awake |

**Deploy your own:**
1. Create the free accounts: Neon (two projects: app data and files), Qdrant Cloud, Render, Vercel, a Google OAuth client.
2. Render → New → **Blueprint** → this repository. Fill in the values `render.yaml` leaves empty (`DATABASE_URL`, `FILES_DATABASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`) in the dashboard. Use Neon's direct (not pooled) connection strings.
3. Vercel → import the repository with root directory `frontend`. Point the `/api` rewrite in `frontend/vercel.json` at your Render URL.
4. With the Vercel URL, set `GOOGLE_REDIRECT_URI` (`https://<app>.vercel.app/api/v1/auth/google/callback`), `POST_LOGIN_REDIRECT_URL` and `CORS_ORIGINS` on Render, and add the same origin and redirect URI to the Google OAuth client.
5. Set the repository variable `API_URL` to the Render URL for the keep-alive.
6. Check it: `/ready` on the Render URL, then the smoke test (below).

**Production safeguards.** With `ENV=production` the API refuses to start with local database, Qdrant or model URLs, with local file storage, or with the files database equal to the app database. Dev login answers 404, cookies are `Secure`, the interactive API docs are off. Configuration errors name the setting, never its value.

**Smoke test** (upload → indexed → ask → every citation's quote is in its passage; a second account gets 404). Run it on your machine with the session cookie of a signed-in browser (`ec_session`), kept in your shell only:

```powershell
cd backend
$env:SMOKE_SESSION = '<ec_session cookie>'
$env:SMOKE_SESSION_2 = '<cookie of a second account>'   # optional isolation check
python -m scripts.smoke https://<app>.vercel.app --expect fallback   # or --expect answered with the model on
```

**Limits of the free setup.** The first request after the API has slept takes about a minute (the keep-alive avoids this). Uploads are capped at 4 MB because they pass through Vercel's proxy. With a hosted model (Modal, card required) the first question after an idle period waits 1–2 minutes for it to start; until then answers fall back to quoted passages.

## Tests

```bash
cd backend
pytest -q                     # unit + integration tests (skip if Postgres/Qdrant are not running; no model needed)
pytest -q -m "not integration"   # unit tests only, nothing needs to be running
ruff check . && ruff format --check .

cd ../frontend
npm run lint && npm run typecheck
npm test                      # Vitest + Testing Library, API mocked with MSW
npm run e2e                   # Playwright in the installed Chrome, against the real API (needs Postgres, Qdrant, Ollama)
```

The end-to-end tests run the full flow (sign in → upload → indexed → ask → citation opens the passage), an off-topic question ("insufficient evidence"), the fallback with the model turned off (a second API on port 8001 with `LLM_ENABLED=false`), conversation history, and members. They start the servers they need or reuse running ones. CI runs everything except the end-to-end tests, which need the models.

After changing the API, regenerate the frontend types: `python -m app.export_openapi ../frontend/openapi.json` (in `backend/`), then `npm run gen:api` (in `frontend/`). CI fails if either is out of date.

## Project layout

| Path | Contents |
|---|---|
| `backend/app/core` | Settings, logging, error format, request-ID middleware |
| `backend/app/db` | SQLAlchemy base, sessions, Alembic migrations |
| `backend/app/models.py` | ORM models (users, workspaces, memberships, login sessions, documents, chunks, sources, conversations, messages, citations, feedback) |
| `backend/app/api` | HTTP routes |
| `backend/app/auth` | Google Sign-In, sessions, the current-user dependency |
| `backend/app/workspaces` | Workspace access control, reused by every workspace-scoped endpoint |
| `backend/app/ingestion` | File checks, text extraction (PDF pages, Markdown headings, Word/PowerPoint/Excel) and chunking |
| `backend/app/storage` | Storage for original files (a local folder in development, a separate PostgreSQL database in production) |
| `backend/app/search` | Models (embeddings, BM25, reranker), the Qdrant store, background indexing, search modes |
| `backend/app/connectors` | GitHub client (commit, tree, raw downloads) and the source sync (diff by blob SHA) |
| `backend/eval` | Retrieval evaluation: questions, script, report and results |
| `backend/app/answers` | Model client (OpenAI-compatible), prompt v1 and answer schema, citation checker, extractive fallback, answer pipeline |
| `backend/tests` | Unit tests; `tests/integration` needs PostgreSQL and Qdrant |
| `frontend/src/api` | Fetch client (problem+json errors), generated API types, TanStack Query hooks |
| `frontend/src/pages` | Login, home, chat, sources and documents, members |
| `frontend/src/components` | App shell, chat (answers, citation chips, evidence panel), sources (upload, documents, repositories), shared UI |
| `frontend/e2e` | Playwright end-to-end tests |
| `backend/scripts` | Production smoke test |
| `backend/Dockerfile`, `render.yaml` | API image and Render blueprint |
| `frontend/vercel.json` | Vercel build and `/api` rewrite |
| `infra/postgres` | Local database setup (test database) |
| `infra/modal` | Qwen3 on vLLM for Modal |
