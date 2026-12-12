# Enterprise Copilot: Final Plan (10-day delivery)

| | |
|---|---|
| **Product** | An AI assistant that answers questions from a company's own documents, with verifiable citations |
| **Deadline** | 10 working days, ending in a deployed public app |
| **Budget** | $0: free tiers only, no paid or limited AI APIs |
| **Owner** | Single developer |
| **Working mode** | Module by module. A module starts only after the previous module's checkpoints pass |

---

## 1. What companies actually require (and how this plan answers it)

The requirements are ranked by what enterprise buyers of knowledge assistants ask for first: trust, access control and fresh data, ahead of "more AI".

| # | Company requirement | Why it matters | How we deliver it | Module |
|---|---|---|---|---|
| R1 | **Answers grounded in our documents, with proof** | Hallucinations destroy trust; people need to verify answers | Retrieval-augmented generation; every claim cites a passage; a code-level citation checker removes fake citations | M4, M5 |
| R2 | **Says "I don't know"** when the documents don't cover a question | A wrong confident answer is worse than no answer | Evidence-strength threshold plus an `insufficient_evidence` flag | M5 |
| R3 | **Strict access control**: teams only see their own data | Data leaks are a compliance failure | Workspaces with members; every database and vector query is filtered by workspace; automated leak tests | M2, M4 |
| R4 | **Single sign-on** with company accounts | No new passwords; IT-friendly | Google Sign-In (OIDC) with server-side sessions | M2 |
| R5 | **Connects to where knowledge lives**: files and code | Value grows with coverage | PDF/Markdown/TXT upload plus GitHub repository connector | M3, M6 |
| R6 | **Fresh data**: updates and deletions are reflected | Stale answers mislead | Content hashing; GitHub sync by commit; deleting removes the vectors too | M3, M6 |
| R7 | **Good search quality on technical text** (error codes, names) | Pure semantic search misses exact terms | Hybrid search (meaning + BM25 keywords) plus a reranker, chosen by measurement | M4, M6 |
| R8 | **Auditability**: which model and sources produced an answer | Debugging and compliance | Every answer stores the model, prompt version, sources and latency | M5 |
| R9 | **Works even when the AI model is down** | Reliability | Extractive fallback: shows the best matching passages with citations | M5 |
| R10 | **No data sent to third-party AI APIs** | Privacy | A self-hosted open model (Qwen3) behind our own endpoint | M5, M8 |
| R11 | **Data deletion on request** | Privacy rules | Deleting a document, source or workspace purges the database, vectors and stored files | M3, M6 |

---

## 2. Scope for the 10 days

**In scope:**
- Google login.
- Workspaces with two roles: owner and member.
- File upload (PDF, MD, TXT).
- Public GitHub repository connector with manual sync.
- Hybrid search with reranking.
- Cited answers from a self-hosted Qwen3 model, including "I don't know" and the extractive fallback.
- Conversations.
- A thumbs up/down feedback button.
- A small retrieval evaluation report.
- Deployment.
- README with screenshots (no demo video: dropped by the owner 2026-12-12).

**Moved to Phase 2 (after the deadline; designed for, not built):**
- QLoRA fine-tuning of Qwen3 and the base-vs-fine-tuned evaluation.
- DPO.
- Website crawler connector.
- Scheduled sync.
- Admin/evaluation dashboard.
- More roles (admin, viewer).

**Out of scope:** paid AI APIs, training from scratch, LangChain, multi-agent systems, Kubernetes, AWS.

> Why fine-tuning moved: one QLoRA run needs dataset building, baseline evaluation, a training run and a fair comparison, which is about 1.5–2 weeks on its own. Fitting it into 10 days would mean an unfinished app *and* an unreliable experiment. The app is built so a fine-tuned adapter can be plugged in later without code changes (OpenAI-compatible model endpoint).

---

## 3. Architecture

```mermaid
flowchart LR
  U[Browser] --> FE[React + Vite SPA · Vercel]
  FE -->|/api/* proxy| BE[FastAPI · Render Docker]
  BE --> PG[(PostgreSQL · Neon)]
  BE --> QD[(Qdrant Cloud)]
  BE -->|OpenAI-compatible API| LLM[Qwen3 · vLLM on Modal<br/>local dev: Ollama]
  BE -.->|model down| FB[Extractive fallback]
  BE --> GH[GitHub API]
  BE --> GO[Google OIDC]
```

**Answer flow:**
1. Check workspace access.
2. Hybrid search (dense + BM25, fused with RRF), always filtered by workspace.
3. Rerank.
4. Assess the evidence. If it's too weak, answer "insufficient evidence".
5. The LLM generates JSON with claims, evidence IDs and quotes.
6. The citation checker verifies the IDs and quotes against the evidence.
7. Save the answer with its sources, model and latency, and return it.

The pipeline is plain Python. LangGraph is not needed for a single fixed flow.

**Storage split:**
- **PostgreSQL:** users, sessions, workspaces, sources, documents, chunk text, conversations, messages, citations, feedback; the original files of uploads live in a second, separate Neon database in production (see §5b).
- **Qdrant:** vectors plus IDs only, with a mandatory `workspace_id` filter.
- **Original files:** a local folder in development; in production a **second free Neon project** used only for files (owner decision 2026-12-09: no card for object storage, nothing that pauses, and the app database keeps its own 0.5 GB). Files from GitHub sources are **not stored**: they are downloaded again from GitHub when needed.

## 4. Technology stack

| Layer | Choice | Reason |
|---|---|---|
| Frontend | **React + Vite** (TypeScript), React Router, TanStack Query, Tailwind, Radix UI primitives → **Vercel** (static hosting, `/api` rewrite to the backend) | Everything sits behind a login, so server rendering and SEO add nothing; the FastAPI backend already does all server work. A static single-page app is simpler, quick to build, and free to host |
| Backend | Python 3.12, **FastAPI**, Pydantic v2, SQLAlchemy 2 (async), Alembic → **Render** (Docker, free) | Typed, async; a long-running process allows background ingestion |
| Auth | Google Sign-In (Authlib) + server-side sessions | Company SSO pattern; no passwords |
| Database | PostgreSQL (**Neon** free) | System of record |
| Vector search | **Qdrant** (dense + BM25 sparse, RRF fusion) | Hybrid search in one store; tenant filters |
| Embeddings / rerank | `BAAI/bge-small-en-v1.5` + MiniLM cross-encoder via **fastembed (ONNX, CPU)** | Free, no GPU, fits small servers |
| LLM | **Qwen3** (4B, or 1.7B if resources are tight) via an OpenAI-compatible API: **Ollama** locally, **vLLM on Modal** (free credits) in production | Self-hosted, no third-party AI API, swappable |
| Storage | Original files: local folder in dev, **PostgreSQL (Neon)** in production | Free |
| Quality | pytest, ruff, GitHub Actions | Automated checks |

## 5. Modules and checkpoints (one module per day)

| Day | Module | What gets built | Checkpoints (all must pass) |
|---|---|---|---|
| 1 | **M1 Backend foundation** | Repository, FastAPI app, config, logging, error format, database models, Alembic migration, Docker Compose (Postgres + Qdrant), health endpoints, tests, CI | ✅ `/health` returns ok; `/ready` reports the database status · ✅ `alembic upgrade head` creates the tables · ✅ tests pass · ✅ no secrets in the repository |
| 2 | **M2 Login + workspaces** | Google OIDC login, sessions (httpOnly cookie), `/auth/me`, workspace create/list, add member, owner/member roles | ✅ Log in with Google in the browser · ✅ create a workspace and add a member · ✅ **leak test:** user B gets 404 on user A's workspace |
| 3 | **M3 Document ingestion** | Upload PDF/MD/TXT, type and size checks, storage, text extraction (page numbers, headings), chunking, content hash, document status, delete | ✅ A PDF becomes chunks with correct page numbers · ✅ duplicate upload detected · ✅ bad file type rejected · ✅ delete removes rows and the file |
| 4 | **M4 Indexing + hybrid search** | Embeddings + BM25 into Qdrant, background indexing, `/search` (dense, BM25, hybrid, hybrid + rerank) | ✅ Status reaches "indexed" · ✅ search returns relevant chunks with pages · ✅ **leak test:** search never returns another workspace's chunks · ✅ deleting a document removes its vectors |
| 5 | **M5 Grounded answers** | LLM provider (OpenAI-compatible, plus fake and extractive), prompt v1, JSON answer schema, citation checker, insufficient-evidence rule, conversations and messages, feedback | ✅ A question returns a cited answer (Qwen via Ollama) · ✅ checker removes a fabricated citation (test) · ✅ off-topic question → "insufficient evidence" · ✅ model offline → extractive fallback |
| 6 | **M6 GitHub connector + evaluation** | Public repository ingestion (Markdown/text/code by glob), sync by commit SHA (added/changed/removed), 30-question retrieval evaluation comparing the 4 search modes | ✅ Sync after a new commit picks up exactly the changed files · ✅ a removed file disappears from search · ✅ evaluation report with Recall@5/10 and MRR for the 4 modes; the default mode is chosen from the data |
| 7–8 | **M7 Frontend** (React + Vite; design in §5a) | Login page, workspace switcher, sources and documents page (upload, GitHub, live status), chat with clickable citations and an evidence panel, conversation history, feedback, members | ✅ The full flow works in the browser: login → upload → ask → citation opens the passage · ✅ no fake buttons · ✅ "insufficient evidence" and fallback states are shown |
| 9 | **M8 Deployment** (plan in §5b) | Neon (database and original files), Qdrant Cloud, Render (Docker, models baked into the image), Vercel, Modal vLLM endpoint, Google OAuth production redirect, production smoke test; Office uploads (.docx/.pptx/.xlsx) if time allows | ✅ Public URL works with the laptop off · ✅ smoke test passes (upload → ask → valid citation) · ✅ the app still answers with the fallback when Modal is stopped |
| 10 | **M9 Hardening + showcase** | Security pass (cross-workspace tests, prompt-injection test documents, secret scan), seeded demo workspace, README with architecture and real evaluation numbers and screenshots | ✅ All tests green · ✅ README numbers come from the saved evaluation run |
| 11 | **M10 Fair-use limits** | Per-user quotas (3 workspaces, ~30 MB files and ~5,000 chunks across them, 2 GitHub sources per workspace), per-user rate limits from a `usage_events` table (questions, searches, uploads per hour; one sync per source per 10 min) → 429 with "try again in N min", site-wide stop for new uploads/syncs near the free-tier limits (reading and asking keep working), usage bar and friendly 429/413 messages in the frontend; every limit is a setting | ✅ All tests green · ✅ on the live site a test account hits the workspace and question limits with clear messages · ✅ normal use unaffected |
| 12 | **M10 part 2: Answer quality** | Readable answers without a model (whole sentences across line breaks, only sentences that match the question, "not enough evidence" when the question's key words are missing), structured display (points with sources; quote cards in no-model mode), follow-up questions (short follow-ups combined with the previous question for search; the model also sees the previous turn), streamed answers (server-sent events: stages, then each verified claim as the model writes), answer-quality evaluation on the demo handbook (correct facts, valid citations, wrong refusals, wrong answers, latency; no-model run gated in CI against a saved baseline) | ✅ The demo questions give clean, relevant answers without a model; the uncovered question is declined · ✅ "and for part-timers?" after the leave question gets the part-time rule · ✅ evaluation report saved and its regression test passes · ✅ answers stream locally with Qwen3 · ✅ all tests green |
| 13 | **M11 Bring your own model** | Visitors choose how answers are written: no model (quoted passages, the default), their own local model (Ollama on their machine) or their own API key (OpenAI-compatible providers that accept browser calls). The browser calls the model; the server searches, signs which passages it gave (short-lived token), and checks the reply with the same citation checker before storing it. Keys stay in the browser; the server never calls an address a visitor typed. Workspace owners decide whether members may use cloud keys | ✅ token from another workspace/conversation → 404, tampered/expired/reused token refused, both routes in the isolation test · ✅ fabricated reply caught by the checker · ✅ public-site flow with a local Qwen3 server gives streamed, cited answers · ✅ cloud-key flow works (mocked provider) and is refused where the owner has not allowed it · ✅ "No model" unchanged · ✅ all tests green |
| 14 | **M12 Workspace administration** (owner request 2026-12-12) | Delete a workspace (owner; type the name; files, vectors and rows purged, a failed purge finished by a background upkeep), remove members / leave, invitation links (random token stored as a hash, sent after `#`, expiry, use limit, revocable; `/join` page), automatic GitHub sync per source (background upkeep every few minutes syncs sources due after `AUTO_SYNC_INTERVAL_HOURS`, atomic claim) | ✅ deleted workspace leaves no rows, vectors or files; other workspaces untouched · ✅ invite links join, expire, run out, get revoked; only hashes stored · ✅ new routes in the isolation test · ✅ auto sync picks up a new commit when due, skips sources with it off and deleted workspaces · ✅ all tests green |

**Buffer rule:** if a day slips, cut in this order: M6 sync detail → evaluation size → frontend polish. **Never cut the security tests.**

### 5a. M7 frontend design

**Decision (2026-12-08):** React + Vite instead of Next.js. The app is a logged-in tool, so server rendering and SEO bring nothing. The backend already does all the server work, and a static app is the simplest thing that meets the checkpoints. It is still React and TypeScript.

**Stack:**
- React + TypeScript on Vite; React Router; TanStack Query for server data (caching, polling, retries).
- Tailwind CSS with Radix UI primitives (dialog, dropdown, tooltip) and `lucide-react` icons; `sonner` for toasts.
- API types generated from the backend's OpenAPI schema (`openapi-typescript`), so the frontend cannot drift from the API.
- Only well-known open-source (MIT) libraries, and no hosted services.

**One origin, no CORS cookie trouble:** the browser only ever talks to the frontend's origin.
- Locally, Vite's dev server proxies `/api` to `127.0.0.1:8000`.
- In production, a Vercel rewrite sends `/api/*` to Render.
- The session cookie therefore stays first-party, and `SESSION_COOKIE_SAMESITE` stays `lax`.

**Screens and interactions:**

| Screen | What the user can do | Interactive details |
|---|---|---|
| Login | Sign in with Google; a dev login form appears only in local development | Redirects back to the page the user wanted |
| App shell | Switch workspace, create a workspace, log out | Sidebar with the workspace switcher; the active workspace is in the URL (`/w/:id/...`) |
| Sources and documents | Upload files; add a GitHub repository; sync; retry a failed document; delete | Drag-and-drop for several files with per-file progress bars. Status badges update live (polling while `ready`/`syncing`). A sync shows its diff (+added ~changed −removed, skipped files with reasons). Failures show the server's message with a Retry button. Deletes ask for confirmation. Synced files can't be deleted one by one, and the UI explains why |
| Chat | Ask; browse and delete past conversations; rate answers | Enter sends, Shift+Enter adds a line. The question appears at once, and a progress indicator shows while the answer is generated (5–20 s locally). Citation numbers `[n]` are clickable chips; hovering shows the quote, clicking opens the **evidence panel** with file, page or heading, the passage with the quote highlighted, and the passages around it. **Insufficient evidence** shows as a clear notice, not an answer; **fallback** says the model is offline and shows the quoted passages. Feedback is a thumbs up/down with an optional comment. A "details" toggle shows model, search mode and latency |
| Members | See members; the owner adds people by email | Non-owners see why they can't add people (no dead buttons) |
| Everywhere | — | Loading skeletons, empty states that say what to do next, toasts with the server's error text, and a redirect to login on 401. Keyboard: `/` focuses the question box, Esc closes the panel |

**Small backend additions:**
- `GET /workspaces/{id}/documents/{doc}/chunks/{chunk}`: one passage plus its neighbours, for the evidence panel. Workspace-filtered, with a leak test.
- Local settings: `POST_LOGIN_REDIRECT_URL` points at the frontend, and `CORS_ORIGINS` includes the Vite origin (the Origin check on POSTs).

**Tests:**
- Vitest + React Testing Library with MSW (mocked API) cover the rendering logic: citations, the three answer states, upload errors and status polling.
- Playwright end-to-end tests use the **installed Chrome** (`channel: "chrome"`), so there is no browser download. They run against the real backend: dev login → workspace → upload → indexed → ask → click a citation → the panel shows the passage, plus an off-topic question (insufficient evidence) and model-off (fallback).
- CI gets a frontend job: install, lint, typecheck, unit tests and build. The end-to-end tests stay local, because they need the models.

**Order of work:**
- **Day 7:** scaffold, generated API client, auth, shell and workspaces, the sources and documents page with live status.
- **Day 8:** chat, citations and the evidence panel, answer states, feedback, history, members, tests, the CI job and README screenshots.

### 5b. M8 deployment plan

**Goal:** a public HTTPS URL that works with the laptop off, costs $0, and keeps every guarantee from M1–M7: workspace isolation, verified citations, and the fallback when the model is down.

**Target layout (one origin for the browser):**

| Piece | Service (free tier) | Notes |
|---|---|---|
| Frontend | **Vercel** Hobby | Static Vite build. `vercel.json` rewrites `/api/*` to Render and everything else to `index.html` (client-side routes) |
| API | **Render** free web service, Docker | 512 MB RAM, about 0.1 CPU. Sleeps after ~15 min idle (cold start ~1 min). No persistent disk |
| Database | **Neon** Postgres free | `DATABASE_URL` with `sslmode=require` (converted for asyncpg already) |
| Vectors | **Qdrant Cloud** free cluster (1 GB) | `QDRANT_URL` + `QDRANT_API_KEY`; collection `chunks` created on startup |
| Original files | **A second Neon project** (Postgres, table `stored_files`), only for uploaded files | Needed because Render's disk is wiped on every deploy or restart. Owner decision 2026-12-09: R2 needs a card and Supabase's free projects pause after a week idle. A separate project gives files their own 0.5 GB, so they can never fill the app database. GitHub files are not stored (re-downloaded from GitHub). Uploads stay capped (`MAX_UPLOAD_MB`) and a per-workspace limit gives a clear 413 |
| Model | **Qwen3-4B on vLLM, Modal** (monthly free credits) | OpenAI-compatible endpoint protected by an API key; scales to zero; weights cached in a Modal Volume |
| Sign-in | Google OAuth client | Add the production redirect URI on the **frontend** domain and the frontend origin |

Limits above are from the providers' free plans as known when this plan was written; confirm them at sign-up.

**Requests in production:**
1. The browser only talks to `https://<app>.vercel.app`.
2. Vercel forwards `/api/*` to `https://<api>.onrender.com/api/*`. `Set-Cookie` comes back through the rewrite, so the `ec_session` cookie is first-party, `Secure`, `SameSite=lax`.
3. Google redirects to `https://<app>.vercel.app/api/v1/auth/google/callback` (through the rewrite), then to `POST_LOGIN_REDIRECT_URL=https://<app>.vercel.app/`.
4. Unsafe requests carry `Origin: https://<app>.vercel.app`, which must be in `CORS_ORIGINS`.

**Work, in order** (each step ends with a check):

| # | Step | Files | Check |
|---|---|---|---|
| 1 | **Database storage for original files** (owner decisions 2026-12-09): `PostgresStorage` implementing the existing `Storage` protocol (put/get/exists/delete) on a table `stored_files` (`key` primary key, `workspace_id`, `size`, `content bytea`, `created_at`) in a **separate database**: setting `FILES_DATABASE_URL` (second Neon project; its own small engine; the table is created by a tiny migration step of its own at startup, not by the app's Alembic chain). Setting `STORAGE_BACKEND=local\|postgres`; production guard: `postgres` required. Per-workspace total limit `WORKSPACE_STORAGE_MB` (default 50) → 413 with a clear message. **GitHub documents are not stored:** the syncer skips `storage.put`, and Retry (and any re-index) for a repository document downloads the file again from GitHub at the source's synced commit; deleting it doesn't touch storage | `app/storage/`, `app/core/config.py`, `app/connectors/`, `app/ingestion/lifecycle.py`, tests | Unit + integration tests: round trip, delete, limit, another workspace's file is unreadable, GitHub document retry re-downloads (mocked GitHub), nothing stored for GitHub files |
| 2 | **Production settings and proxy:** uvicorn with `--proxy-headers --forwarded-allow-ips=*` (correct `https` and client IP behind Render). `LLM_TIMEOUT_S≈25` so a cold or stopped model falls back before the proxy gives up. On startup, re-queue documents stuck in `ready` (open item since M5) | `app/main.py`, `app/search/` | Unit tests; config guard tests |
| 3 | **Dockerfile** (`backend/Dockerfile`, `.dockerignore`): Python 3.12 slim, multi-stage; dependencies first for caching; **fastembed models downloaded at build time** into `/models` (`MODEL_CACHE_DIR=/models`); non-root user; `CMD` runs `alembic upgrade head` then uvicorn on `$PORT`. No local image build (Docker's disk is on C:): Render builds it | `backend/Dockerfile`, `render.yaml` (blueprint, env var names only, values set in the dashboard) | Render build log green; `/health` and `/ready` OK |
| 4 | **Data services and staying awake:** Neon project + `alembic upgrade head` (run by the container); Qdrant Cloud cluster. A scheduled GitHub Actions workflow calls `/ready` every ~10 minutes: Render's free service doesn't sleep (one service fits the 750 free hours a month), and Neon and Qdrant see regular use, so the free Qdrant cluster is not suspended for inactivity | Render env vars, `.github/workflows/keepalive.yml` | `/ready` shows database and Qdrant ok; the keep-alive runs green |
| 5 | **Memory on 512 MB:** `RERANK_ENABLED=false`, `EMBED_BATCH_SIZE=8`, `MODEL_THREADS=1`, one uvicorn worker. Measure memory in Render's metrics during an upload + ask | Render env vars | Peak under ~450 MB; no restart from out-of-memory |
| 6 | **Modal vLLM endpoint:** `infra/modal/serve_qwen.py`. vLLM's OpenAI server for `Qwen/Qwen3-4B` on one small GPU (L4 class), `--api-key` from a Modal secret, `--max-model-len 8192`, scale to zero after ~5 min, weights in a Modal Volume. API settings: `LLM_BASE_URL=https://<modal-url>/v1`, `LLM_API_KEY`, `LLM_MODEL=Qwen/Qwen3-4B`, `LLM_EXTRA_BODY={"chat_template_kwargs": {"enable_thinking": false}}` | `infra/modal/serve_qwen.py`, README | `curl` to `/v1/models` with the key; one cited answer through the API |
| 7 | **Vercel frontend:** project root `frontend/`, build `npm run build`, output `dist`; `vercel.json` rewrites; check that uploads up to `MAX_UPLOAD_MB` pass the rewrite (lower the limit if the proxy caps request size) | `frontend/vercel.json` | Site loads; deep link `/w/<id>/sources` loads (no 404) |
| 8 | **Google OAuth production:** redirect URI `https://<app>.vercel.app/api/v1/auth/google/callback`, authorised origin `https://<app>.vercel.app`; set `GOOGLE_REDIRECT_URI`, `POST_LOGIN_REDIRECT_URL`, `CORS_ORIGINS`. Publish the consent screen (or add test users). A failed callback redirects to `/login?error=…` instead of showing raw JSON | Google console, `app/api/auth.py`, `LoginPage.tsx` | Log in with Google on the public URL |
| 9 | **Smoke test:** `backend/scripts/smoke.py <base-url>` with a session cookie from a real login (env `SMOKE_SESSION`): create a workspace → upload a small PDF → wait for `indexed` → ask → check `status=answered` and that each citation's quote is in the cited passage → delete the workspace's data | `backend/scripts/smoke.py` | Passes against production |
| 10 | **Fallback check:** stop the Modal app → ask → `status=fallback` with cited passages, in the UI too | — | Passes |
| 11 | **Office uploads** (owner decision 2026-12-09): .docx (`python-docx`: paragraphs + tables, heading styles → heading path), .pptx (`python-pptx`: slides + notes, slide number as `page`), .xlsx (`openpyxl` read-only: sheet → heading, rows as "Column: value"). Check the real zip content type and cap the uncompressed size (zip bombs); clear errors for damaged, encrypted, empty or legacy .doc/.ppt/.xls. No images or OCR | `app/ingestion/extract.py`, `frontend/src/lib/upload.ts`, tests | Unit tests per format + upload → indexed → search integration test + leak test; works on the public URL |
| 12 | README: architecture as deployed, environment variables, how to deploy, costs ($0) and limits (cold starts) | `README.md` | — |

**Cut order if the day runs out:** step 11 (Office) → step 12 polish. Never cut steps 1–10 or the security tests.

**Security checklist for production:**
- Secrets only in the Render, Vercel and Modal dashboards; `render.yaml` holds variable names only. Run a secret scan of the repository before going public.
- `ENV=production`: dev login is off (404), cookies are `Secure`, the existing guards refuse local database/Qdrant/model URLs, `CORS_ORIGINS` has only the Vercel URL.
- Original files are read only through the workspace-checked document routes; the Modal endpoint requires the API key; Qdrant and Neon use their own keys and TLS.
- Leak tests stay in CI; the smoke test also checks that a second account gets 404 on the first account's workspace.

**What the owner prepares before M8** (accounts, all free; sign in with GitHub where possible):
- Neon, Qdrant Cloud, Render and Vercel accounts; a **second Neon project** for files (same region and Postgres version).
- Modal account; install the CLI with `pip install modal` into the backend venv and run `modal setup` (opens the browser).
- Access to the Google Cloud console project used for sign-in.

**M8 checkpoints:**
- ✅ The public URL works with the laptop off.
- ✅ The smoke test passes (upload → ask → valid citation).
- ✅ The app still answers with the fallback when Modal is stopped.
- ✅ Memory stays under the 512 MB limit during upload and ask.
- ✅ Google sign-in works on the public URL; dev login returns 404 there.

## 6. Phase 2 (after the deadline; optional)

| Step | Description |
|---|---|
| P2.1 | Build the training data from HotpotQA and SQuAD 2.0 (CC BY-SA 4.0) plus hand-written examples. Locked test set; leakage check. |
| P2.2 | Baseline: evaluate untrained Qwen3 on the locked test set (Colab T4). |
| P2.3 | QLoRA SFT (Transformers + PEFT + TRL + bitsandbytes, fp16 on T4). Adapter published to Hugging Face Hub. |
| P2.4 | Fair comparison of base vs fine-tuned (same prompts, same evidence); serve the adapter through the same Modal endpoint. |
| P2.5 | Optional: DPO, website connector, scheduled sync, evaluation dashboard. |

Rule: no Gemini or ChatGPT outputs are used as training data.

## 7. Risks

| Risk | Mitigation |
|---|---|
| 10 days is tight | Strict one-module-per-day checkpoints; buffer cut order (§5) |
| Render free has 512 MB RAM | Small ONNX models, measured in M4; reranker can be switched off |
| Modal free credits or cold start (~1–2 min) | "Model warming" message; extractive fallback always works |
| Google OAuth setup delays | Dev-only login endpoint for local testing (refuses to run in production) |
| Laptop GPU too small for Qwen3-4B | Use Qwen3-1.7B in Ollama for local development |
| Free services sleep (Render, Neon, Qdrant) | Warm-up before demos; the README screenshots are the fallback |

## 8. Ways of working

- **Definition of done:** checkpoints pass, tests are green, no secrets are committed, and a README section is updated.
- **Branch per module.** Commits are made only when you ask.
- **End of each day:** a short status (done / blocked / next) in `PROGRESS.md`.
- **Results rule:** every number shown publicly comes from a saved run.
