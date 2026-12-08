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
- README and demo video.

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
  BE --> OS[(Object storage · R2)]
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
- **PostgreSQL:** users, sessions, workspaces, sources, documents, chunk text, conversations, messages, citations, feedback.
- **Qdrant:** vectors plus IDs only, with a mandatory `workspace_id` filter.
- **Object storage:** original files.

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
| Storage | S3 API: local folder in dev, **Cloudflare R2** in production | Free |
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
| 9 | **M8 Deployment** | Neon, Qdrant Cloud, R2, Render (Docker, models baked into the image), Vercel, Modal vLLM endpoint, Google OAuth production redirect, production smoke test | ✅ Public URL works with the laptop off · ✅ smoke test passes (upload → ask → valid citation) · ✅ the app still answers with the fallback when Modal is stopped |
| 10 | **M9 Hardening + showcase** | Security pass (cross-workspace tests, prompt-injection test documents, secret scan), seeded demo workspace, README with architecture and real evaluation numbers, 2–3 minute demo video | ✅ All tests green · ✅ README numbers come from the saved evaluation run · ✅ demo video recorded |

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
| Free services sleep (Render, Neon, Qdrant) | Warm-up before demos; the demo video is the fallback |

## 8. Ways of working

- **Definition of done:** checkpoints pass, tests are green, no secrets are committed, and a README section is updated.
- **Branch per module.** Commits are made only when you ask.
- **End of each day:** a short status (done / blocked / next) in `PROGRESS.md`.
- **Results rule:** every number shown publicly comes from a saved run.
