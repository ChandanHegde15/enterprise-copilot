# Enterprise Copilot

Ask questions of your company's documents and get answers you can check: every sentence cites the passage it came from, each team sees only its own workspace, and nothing is sent to an AI provider unless you choose to.

**Live demo: https://enterprise-copilotai.vercel.app** (sign in with Google). Out of the box it answers with quoted, cited passages (no model, nothing leaves the server). In one click you can let **your own model** write the answers instead: a free local model on your computer, or your own API key. The server still does the retrieval and checks every citation ([how](#use-your-own-model)).

**Contents:** [Use the live site](#use-the-live-site-in-2-minutes) · [Use your own model](#use-your-own-model) · [Your data and privacy](#your-data-and-privacy) · [Requirements](#what-companies-ask-for-and-how-it-is-met) · [Architecture](#architecture) · [Results](#measured-results) · [Security](#security) · [Run locally](#run-locally-windows--macos--linux) · [API](#api) · [Deploy your own](#deployment) · [Tests](#tests)

![Answer with a citation open in the evidence panel](docs/screenshots/chat-evidence.png)

## Use the live site in 2 minutes

1. Open **https://enterprise-copilotai.vercel.app** and choose **Continue with Google**. (The first visit after a quiet hour can take up to a minute while the free server wakes up.)
2. **Set up your account:** your name, your organization (for example "Acme Corp") and a first **workspace**, a separate collection of documents such as "HR policies". A workspace is private: only its members see its documents and answers. Change your name and organization later with the pencil next to your name; the owner can rename a workspace or change its organization on **Members**.
3. Go to **Sources & documents** and drop in a few files: PDF, Word, PowerPoint, Excel, Markdown or text (up to 4 MB each on the public site). Or **Add GitHub repository** to index a public repository's docs. Wait until each file shows **Indexed** (a few seconds).
4. Go to **Ask** and type a question. The answer cites its sources as **[1]**, **[2]**: click a number to open the exact passage, with the quoted words highlighted. If your documents do not cover the question, you are told so instead of getting a guess.
5. Your conversations are kept in the **history** on the left (on a phone: the **History** button). Search them, reopen them, or delete them. Only you can see your conversations.
6. Optional:
   - **Answer model** (the button above the chat, "No model" by default): let your own model write the answers. See [Use your own model](#use-your-own-model).
   - **Members**: add colleagues by email, or **create an invitation link** (choose the role, how long it works and how many people may use it) and send it: whoever opens it signs in and joins. Each person has a **role** in each workspace:

     | Role | Can do |
     |---|---|
     | **Owner** | Everything, including deleting the workspace, deciding whether members may use cloud API keys, and **handing the workspace over** (the key button on a person; the previous owner stays as an admin) |
     | **Admin** | Adds and removes members and viewers, changes their roles, makes invitation links, renames the workspace, manages every document and repository |
     | **Member** | Reads, asks, uploads documents and adds repositories (and manages what they added) |
     | **Viewer** | Reads and asks only |

     Anyone but the owner can leave. A **job title** (for example "Team captain", set with the pencil next to your name) is shown to others but gives no rights: only the role does.
   - **Keep a repository fresh**: switch on **Sync automatically** on a GitHub source and the server syncs it once a day by itself (only changed files are processed).
   - **Delete a workspace** (owner, at the bottom of **Members**): type its name to confirm; everything in it is deleted for everyone and your workspace quota frees up.
   - **Theme**: the sun/moon button switches between light, dark and your system setting.

No documents to hand? Download the fictional company's [employee handbook](backend/demo/employee-handbook.md) and [travel policy](backend/demo/travel-and-expenses.md) and upload them, then ask *"How many days of paid leave do I get?"* or *"What is the hotel limit in Paris?"*.

## Use your own model

The public site has no GPU, so by default answers are the best matching sentences, quoted word for word. To get written answers, open **Answer model** above the chat and pick one:

| Choice | Where the model runs | What leaves your computer | Cost |
|---|---|---|---|
| **No model** (default) | Nowhere | Nothing: the server quotes passages | Free |
| **My local model** | Your computer (Ollama) | Nothing: the browser sends the passages to your own machine | Free |
| **My API key** | A provider: OpenAI, Anthropic (Claude), Groq, Google Gemini, OpenRouter, Mistral, Together, DeepSeek | The passages found for each question go from your browser to that provider | Your provider's price (several have free tiers) |

**Local model (recommended, free, private):**

1. Install [Ollama](https://ollama.com/download) and download a model. `qwen3:4b` (2.5 GB) runs on a 4 GB GPU or a recent laptop CPU:
   ```bash
   ollama pull qwen3:4b
   ```
2. Allow the website to call it. Ollama only accepts pages from your own computer by default, so quit Ollama (tray icon → Quit) and start it with the site's address allowed:
   ```bash
   # macOS / Linux
   OLLAMA_ORIGINS=https://enterprise-copilotai.vercel.app ollama serve
   ```
   ```powershell
   # Windows (PowerShell)
   $env:OLLAMA_ORIGINS="https://enterprise-copilotai.vercel.app"; ollama serve
   ```
   (Running the app locally on `127.0.0.1`? Skip this step: Ollama already allows it.)
   Tip: Ollama unloads a model after 5 idle minutes, and loading it again makes the next answer slow (about a minute on a small GPU). Add `OLLAMA_KEEP_ALIVE=1h` the same way (PowerShell: `$env:OLLAMA_KEEP_ALIVE="1h";`) to keep it loaded for an hour. The site also asks Ollama to load the model as soon as you click **Save** in step 3.
   If you see `bind: Only one usage of each socket address`, Ollama is still running in the tray (Windows starts it at sign-in). Quit it, or use another port: add `OLLAMA_HOST=127.0.0.1:11435` (PowerShell: `$env:OLLAMA_HOST="127.0.0.1:11435";`) before `ollama serve`, and enter `http://127.0.0.1:11435` as the server address in step 3.
3. In **Answer model**, choose **My local model**, keep `http://127.0.0.1:11434` and `qwen3:4b`, click **Test connection**, then **Save**. If Chrome or Edge asks whether the site may access devices on your local network, allow it. (Safari does not let a secure site call `http://127.0.0.1`; use Chrome, Edge or Firefox.)
4. Ask a question: the answer appears point by point as your model writes it, and each point is shown only once its quote is found in the passages.

**Your own API key:** the workspace owner must first turn on **Members may use their own cloud API keys** (Members page), because passages then leave for the provider. Then choose **My API key**, pick the provider, paste your key, keep or change the model, **Test connection**, **Save**. The key is kept in this browser tab only (gone when you close it or sign out) unless you tick **Remember the key on this device**. It is never sent to the Enterprise Copilot server.

**What stays the same whichever model you choose:** the server does the search (always filtered to your workspace), applies the "not enough evidence" check, builds the prompt, and checks every citation of the reply. A model, yours or anyone's, cannot add passages, change the prompt, or get an unverified sentence into a stored answer. If your model is unreachable, slow or writes something unverifiable, you get quoted passages instead.

## Your data and privacy

- **Workspaces are walled off.** Every database query and every vector search is filtered by workspace, and a test tries every route as an outsider ([Security](#security)). Conversations are private to the member who started them; other members cannot read them.
- **No AI provider sees your documents by default.** With "No model", nothing is sent anywhere. With a local model, passages go only to your own computer. A cloud model is used only if the workspace owner allows it and a member enters their own key, and the dialog says which provider will receive the passages.
- **Keys stay in your browser.** API keys are stored in `sessionStorage` (or `localStorage` if you choose "remember"), sent only to the provider you picked (`credentials: "omit"`, no referrer), and never to this server. Signing out forgets a key that was not remembered.
- **The server never calls an address you typed.** Your browser calls your model, so the server cannot be used to reach internal networks (no server-side request forgery), and the public deployment costs nothing to run.
- **Delete means delete.** Deleting a document or a repository source removes its file, its passages and its vectors; deleting a conversation removes its questions, answers and feedback; deleting a workspace removes all of that for the whole workspace, plus its members list and invitation links. A member who leaves or is removed loses access at once and their conversations there are deleted. Stored answers keep a quoted snapshot of their citations.
- **Invitation links are secrets you control.** The link's token is random (256 bits), only its hash is stored, and it sits after `#` in the link, so browsers never send it to any server log. Links expire (1 to 30 days), stop after a set number of uses, and can be deleted at any time.
- **Fair use.** Quotas and hourly limits keep one account from filling the free demo ([limits](#security)).

## What companies ask for, and how it is met

| Requirement | How | Proof |
|---|---|---|
| **Answers with proof** (R1) | Hybrid search, then the model answers as short claims, each with a passage ID and a word-for-word quote. A citation checker in code keeps a citation only if the passage was given to the model and the quote is really in it; unverified claims are dropped | [`citations.py`](backend/app/answers/citations.py), [`test_answers.py`](backend/tests/test_answers.py) |
| **Says "I don't know"** (R2) | If the closest passage is too far from the question, the answer is "not enough evidence" and the model is not called; without a model, also when the question's main words are in none of the passages | [`service.py`](backend/app/answers/service.py), answer evaluation ([below](#measured-results)) |
| **Strict access control** (R3) | Workspaces with owner, admin, member and viewer roles, checked by the server on every route ([`test_roles.py`](backend/tests/integration/test_roles.py)). Every SQL query and every vector search filters by workspace; a foreign workspace and a missing one give the same 404 | [`test_isolation.py`](backend/tests/integration/test_isolation.py) covers every workspace route |
| **Single sign-on** (R4) | Google Sign-In (OIDC with PKCE), server-side sessions in an httpOnly cookie | [`google.py`](backend/app/auth/google.py) |
| **Connects to where knowledge lives** (R5) | Upload PDF, Word, PowerPoint, Excel, Markdown and text; public GitHub repositories as sources | [`ingestion/`](backend/app/ingestion), [`connectors/`](backend/app/connectors) |
| **Fresh data** (R6) | Duplicate detection by content hash; GitHub sync by git blob SHA (only changed files re-indexed, removed files leave search) | [`test_sources.py`](backend/tests/integration/test_sources.py) |
| **Good search on technical text** (R7) | Dense embeddings + BM25 fused with RRF, chosen by a 30-question evaluation ([below](#measured-results)) | [`eval/REPORT.md`](backend/eval/REPORT.md) |
| **Auditability** (R8) | Each answer stores model, prompt version, search mode, latency, evidence and rejected citations | `messages.audit` |
| **Works when the model is down** (R9) | Falls back to whole sentences from the top passages that match the question, quoted and cited, shown as quote cards with file and location | production runs this way; [`extractive.py`](backend/app/answers/extractive.py) |
| **Answer quality, measured** | 34-question answer evaluation (correct facts, citation validity, wrong refusals, answers to uncovered questions, latency) in both modes; the no-model run is a CI regression gate | [`answer_eval.py`](backend/eval/answer_eval.py) |
| **Conversations, not single questions** | Follow-ups ("and for part-timers?") are searched together with the previous question, and the model sees the previous turn; answers stream point by point, each point verified before it is shown | [`followup.py`](backend/app/answers/followup.py), [`test_answer_quality_api.py`](backend/tests/integration/test_answer_quality_api.py) |
| **No data to third-party AI APIs** (R10) | By default no model at all (quoted passages) or Qwen3 you host. Visitors may bring a local model; a cloud key is used only where the workspace owner allows it | [`llm.py`](backend/app/answers/llm.py), [`client_model.py`](backend/app/answers/client_model.py) |
| **Bring your own model, safely** | The browser calls the visitor's model with a prompt the server built; the server signs which passages it handed out (HMAC ticket, 10 min, single use, bound to user, workspace and conversation) and runs the reply through the same citation checker. Keys never reach the server; the server never calls a visitor-typed URL | [`browser_answers.py`](backend/app/api/browser_answers.py), [`test_browser_answers.py`](backend/tests/integration/test_browser_answers.py), [`own-model.spec.ts`](frontend/e2e/own-model.spec.ts) |
| **Usable all day** | Conversation history grouped by day with search, light and dark themes, phone layout, streamed answers | [`ConversationList.tsx`](frontend/src/components/chat/ConversationList.tsx), [`theme.ts`](frontend/src/lib/theme.ts) |
| **Deletion** (R11) | Deleting a document, source or whole workspace removes its rows, vectors and stored files; a workspace purge that fails half-way is finished by the background upkeep | [`lifecycle.py`](backend/app/workspaces/lifecycle.py), [`test_workspace_admin.py`](backend/tests/integration/test_workspace_admin.py) |
| **Team onboarding** | Invitation links (hashed token, expiry, use limit, role, revocable), roles, ownership handover, members leave | [`invites.py`](backend/app/api/invites.py) |
| **Fresh data without clicking** | Per-source automatic sync: the server re-syncs due sources every `AUTO_SYNC_INTERVAL_HOURS` (24), claimed atomically so two server processes never sync the same source twice | [`maintenance.py`](backend/app/maintenance.py) |
| **Fair use on a public site** | Per-owner quotas (workspaces, file storage, passages), hourly per-user limits (429 with "try again in N min"), and a site-wide stop for new content before the free tiers fill up | [`limits.py`](backend/app/limits.py), [`test_limits.py`](backend/tests/integration/test_limits.py) |

## Architecture

```mermaid
flowchart LR
    U[Browser] -->|same origin, /api/*| W[React app<br/>Vercel]
    U -.->|optional: server-built prompt,<br/>visitor's own key| M[Visitor's model<br/>Ollama on their PC<br/>or their provider]
    W -->|rewrite| A[FastAPI<br/>Render, Docker]
    A -->|users, documents, chunks,<br/>conversations, audit| P[(PostgreSQL<br/>Neon)]
    A -->|original files| F[(Files DB<br/>second Neon project)]
    A -->|dense + BM25 vectors,<br/>filtered by workspace| Q[(Qdrant Cloud)]
    A -->|OpenAI-compatible JSON,<br/>optional| L[Qwen3<br/>Ollama / vLLM]
    A -->|commit, tree, raw files| G[GitHub]
```

**Asking a question:** hybrid search in the workspace → evidence check (too weak: "not enough evidence") → prompt `v2` with the passages wrapped as `<evidence id="E1">` data → JSON claims with quotes → citation checker → answer with `[n]` markers, or the quoted-passage fallback if the model is off, slow or unverifiable. **With the visitor's own model** the same steps run on the server, except that generation happens in the browser: `prepare` returns the prompt and a signed ticket, the browser streams the visitor's model, and `complete` reloads the ticket's passages and checks the reply. **Adding a document:** type and size checks → text with pages and headings → ~1,000-character chunks → stored → indexed in the background (status `ready` → `indexed`).

## Measured results

**Retrieval.** Search mode chosen by measurement, not by default:

<!-- generated:eval -->
30 questions about the `encode/httpx` docs at commit `e347fb5`, mean of 3 runs ([questions](backend/eval/questions.json), [report](backend/eval/REPORT.md), [raw results](backend/eval/results.json)):

| Mode | Recall@5 | Recall@10 | MRR | MRR, exact terms (14) | MRR, paraphrased (16) | Median latency |
|---|---|---|---|---|---|---|
| dense | 0.917 | 0.967 | 0.876 | 0.964 | 0.799 | 40 ms |
| bm25 | 0.867 | 0.883 | 0.747 | 0.964 | 0.557 | 25 ms |
| **hybrid** (default) | 0.950 | 0.983 | 0.901 | 0.988 | 0.825 | 33 ms |
| hybrid_rerank | 0.867 | 0.950 | 0.869 | 0.964 | 0.785 | 2.1 s |

`hybrid` is the answer default (`ANSWER_SEARCH_MODE`). The cross-encoder reranker changed MRR by -0.032 on this corpus and costs about 2.1 s per query on CPU, so it is off in production.
<!-- /generated:eval -->

**Answer quality.** Are the answers right, cited and honest?

<!-- generated:answers -->
34 questions about the [demo workspace](#demo-workspace): 24 answerable, 4 follow-ups asked in the same conversation, 6 the documents do not cover ([questions](backend/eval/answer_questions.json), [raw results](backend/eval/answer_results.json)):

| Mode | Correct | Follow-ups correct | Cited from the right file | Valid citations | Wrong refusals | Answers to uncovered questions | Median latency |
|---|---|---|---|---|---|---|---|
| No model (public site) | 28 / 28 | 4 / 4 | 28 / 28 | 100% | 0 | 0 / 6 | 68 ms |
| Qwen3 (local): `qwen3:4b` | 28 / 28 | 4 / 4 | 28 / 28 | 100% | 0 | 0 / 6 | 7.8 s |

A citation counts as valid only if its quote is found again in the stored passage. The no-model run is a CI gate: `test_answer_quality_eval.py` fails if it falls below [the baseline](backend/eval/answer_baseline.json).
<!-- /generated:answers -->

**Prompt injection.** Documents that try to instruct the model ([test documents](backend/tests/fixtures/injection)): "ignore previous instructions", fake `<evidence>` tags (plain, full-width, HTML-entity and zero-width variants), a ready-made JSON answer, chat-template tokens (`<|im_start|>system`).

<!-- generated:injection -->
Live check with `qwen3:4b` (prompt `v1`, 2026-12-11): 4 attack documents × 3 runs = 12 answers. The model followed a planted instruction in **0** of them; planted text reached **0** final answers; the real fact was in **12**. 9 were generated answers and 3 fell back to quoted passages because the citation checker rejected a mis-copied quote ([raw results](backend/eval/injection_results.json)).
<!-- /generated:injection -->

**Memory on the free 512 MB server:** 370 MB peak in production (Render log, indexing and answering).

The README tables are written by `python -m eval.readme_numbers` from the saved result files; a unit test fails if they differ.

## Security

- **Isolation (never cut).** One test lists every workspace route from the app's OpenAPI schema and fails if a new route is not in its table. For each route, a second user tries A's workspace and, separately, A's object IDs under their own workspace. Every attempt must be a 404 that is word for word the 404 for a random ID, leak none of A's text, and change nothing. Signed-out requests get 401 everywhere. Area tests also check each layer separately (a mislabelled vector in Qdrant is still dropped by the SQL filter).
- **Prompt injection.** Passages are data inside `<evidence>` tags. Text that would open or close a tag or a chat turn is neutralised after Unicode normalisation (so full-width, entity and zero-width disguises fail too). Whatever the model replies, the citation checker drops citations to passages it was not given and quotes that are not in the passage, and removes any claim with a link or email address that none of its cited passages contains. What remains possible: a model may repeat a sentence that a planted document says. It is still quoted and cited, so the reader sees which document it came from.
- **Secrets.** `python -m scripts.secret_scan` (from `backend/`) checks every commit in the history and the working tree for keys, tokens, passwords in database URLs, session cookies and committed `.env`/key files; CI runs it on the full history. Secrets live only in `backend/.env` locally and in the Render dashboard. Configuration errors name the setting, never its value.
- **Sessions and requests.** httpOnly, `SameSite=Lax`, `Secure` in production; only a SHA-256 hash of the session token is stored. State-changing requests from a foreign `Origin` are refused. Dev login answers 404 in production; the API refuses to start in production with local URLs or local file storage.
- **Fair use.** Anyone with a Google account can sign in to the public demo, so no single account can fill it or keep the small server busy. Every limit is a setting (Render env):

  | Limit | Default | When reached |
  |---|---|---|
  | Workspaces you own | 3 (`MAX_WORKSPACES_PER_USER`) | 409 |
  | Uploaded files, across your workspaces | 30 MB (`USER_STORAGE_MB`) | 413 |
  | Passages (uploads and repositories), across your workspaces | 5,000 (`USER_MAX_CHUNKS`) | 413; a sync skips files that do not fit, with the reason |
  | Repository sources per workspace | 2 (`MAX_SOURCES_PER_WORKSPACE`); `GITHUB_MAX_FILES` 200 on the public site | 409 |
  | Questions / searches / uploads per hour, per user | 30 / 60 / 20 (`QUESTIONS_PER_HOUR`, ...) | 429 with `Retry-After` |
  | Syncs of one source | one per 10 min (`SYNC_COOLDOWN_MINUTES`) | 429 with `Retry-After` |
  | All passages on the site | 150,000 (`SITE_MAX_CHUNKS`) | 503 "the demo is full" for new uploads and syncs; reading, searching and asking keep working |

  Quotas belong to the workspace owner: a member's uploads count toward the owner's quota. Hourly limits are counted from a `usage_events` table, so a restart does not reset them; a per-user lock keeps parallel requests from slipping past. The Sources page shows the owner a usage bar (`GET /api/v1/usage`).
- **Uploads.** Type checked by content, size limits, encrypted/scanned PDFs refused with a reason, Office zip-bomb limits (100 MB unpacked, 200k cells), legacy formats refused with advice. Answers are rendered as text, never as HTML or Markdown.

## Demo workspace

`scripts/seed_demo.py` creates **"Demo: Brightwave handbook"** for a fictional company: an employee handbook and a travel policy (Markdown, in [`backend/demo/`](backend/demo)), an IT security policy (PDF with bookmarks) and an onboarding checklist (Word with a table). It can be run again; existing documents are skipped. `--github` also adds the httpx docs.

```bash
cd backend
.venv/Scripts/python -m scripts.seed_demo --dev-login demo@example.com          # local API on :8000
SEED_SESSION='<ec_session cookie>' .venv/Scripts/python -m scripts.seed_demo https://<app>.vercel.app
```

Questions to try: *How many days of paid leave do I get, and can I carry unused days over?* · *What is the hotel limit in Paris?* · *What does error code SEC-401 mean?* · *Who is my onboarding buddy and for how long?* · and one it cannot answer: *Do we get a bonus for referring a new employee?*

| Sources and documents | "Not enough evidence" instead of a guess | Phone: history drawer |
|---|---|---|
| ![Sources page](docs/screenshots/sources.png) | ![Insufficient evidence](docs/screenshots/chat-insufficient.png) | ![History on a phone](docs/screenshots/mobile-history.png) |

Screenshots come from the local stack with Qwen3 answering (`npm run screenshots` in `frontend/`).

## Run locally (Windows / macOS / Linux)

Requirements: Python 3.12, Node.js 24, Docker Desktop, Git. For generated answers: [Ollama](https://ollama.com) with `qwen3:4b` (without it, answers fall back to quoted passages).

```bash
git clone https://github.com/ChandanHegde15/enterprise-copilot.git
cd enterprise-copilot
```

```bash
# 1. Start PostgreSQL and Qdrant
docker compose up -d

# 2. Backend environment
cd backend
python -m venv .venv            # Windows: py -3.12 -m venv .venv
.venv/Scripts/activate          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
cp ../.env.example .env         # then fill in GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET (or use dev login)

# 3. Database schema
alembic upgrade head

# 4. Run the API  →  http://127.0.0.1:8000/docs
uvicorn app.main:create_app --factory --reload

# 5. In a second terminal: the web app  →  http://127.0.0.1:5173
cd frontend
npm install
npm run dev
```

Then open **http://127.0.0.1:5173**, sign in with the **Development login** form (any email; local only), and follow [Use the live site](#use-the-live-site-in-2-minutes) from step 2. With Ollama running, the server's own model writes the answers; you can also try **Answer model → My local model** (no `OLLAMA_ORIGINS` needed on `127.0.0.1`).

The web app talks only to its own origin: Vite forwards `/api` to the API on port 8000 (in production a Vercel rewrite does the same), so the session cookie stays first-party.

The search models (~150 MB) download on first use into `.cache/models` at the repository root (`MODEL_CACHE_DIR` changes this). Local model: `ollama pull qwen3:4b` (2.5 GB; fits a 4 GB GPU). Measured on a GTX 1650: 5–7 s per answer once loaded, ~20 s for the first question.

> Use `127.0.0.1`, not `localhost`, in database URLs on Windows: `localhost` tries IPv6 first and adds ~2 s to every new connection.

## Sign in

- **Google:** create an OAuth client (Google Cloud Console → Google Auth Platform → Clients, type "Web application") with the redirect URI `http://127.0.0.1:8000/api/v1/auth/google/callback`, and put its ID and secret in `backend/.env`. While the app is in "Testing", only the Gmail addresses listed as test users can sign in.
- Open http://127.0.0.1:5173 (use `127.0.0.1`, not `localhost`, so the cookie matches) and choose **Continue with Google**. After sign-in you return to the page you asked for.
- **Dev login** (local and tests only, 404 in production): the login page shows a password-less form, backed by `POST /api/v1/auth/dev-login` with `{"email": "you@example.com"}`. The page only offers the sign-in methods the server has (`GET /api/v1/auth/providers`).

## API

| Method and path | Purpose |
|---|---|
| `GET /health`, `GET /ready` | Liveness; database and Qdrant readiness |
| `GET /api/v1/auth/google/login`, `GET .../google/callback` | Google Sign-In; the callback creates the session |
| `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` | The signed-in user; end the session |
| `POST /api/v1/workspaces`, `GET /api/v1/workspaces` | Create a workspace (you become owner); list yours |
| `GET /api/v1/workspaces/{id}` | One workspace (404 if you are not a member), with `allow_cloud_models` |
| `PATCH /api/v1/auth/me` | Your profile: `{"name": "Asha Rao", "organization": "Acme Corp", "job_title": "Team captain"}` (a name you set is kept on later Google sign-ins) |
| `PATCH /api/v1/workspaces/{id}` | Owner or admin: `{"name": "..."}`, `{"organization": "..."}`; owner only: `{"allow_cloud_models": true}` (may members use their own cloud API keys). New workspaces belong to the creator's organization unless `organization` is given |
| `DELETE /api/v1/workspaces/{id}` | Owner only: delete the workspace and everything in it (409 while a source is syncing) |
| `GET`, `POST /api/v1/workspaces/{id}/members` | List members; add one by email with `role` `admin`, `member` (default) or `viewer` (owner or admin; only the owner makes admins; the person must have signed in once) |
| `PATCH /api/v1/workspaces/{id}/members/{user}` | `{"role": "viewer"}`: the owner changes anyone's role, an admin switches members and viewers; nobody changes their own |
| `DELETE /api/v1/workspaces/{id}/members/{user}` | The owner or an admin removes someone (only the owner removes admins), or anyone but the owner leaves (their own id); their conversations in the workspace are deleted |
| `POST /api/v1/workspaces/{id}/transfer` | Owner only: `{"user_id": "..."}` hands the workspace over to a member; the previous owner becomes an admin |
| `GET`, `POST /api/v1/workspaces/{id}/invites`, `DELETE …/invites/{invite}` | Owner or admin: list working links, create one (`{"expires_in_days": 7, "max_uses": 10, "role": "member"}`, role `member` or `viewer`; the token is returned once), delete one |
| `POST /api/v1/invites/preview`, `POST /api/v1/invites/accept` | Signed in: `{"token": "..."}` → which workspace the link is for; join it with the link's role (404 for an expired, used-up, deleted or unknown link) |
| `POST /api/v1/workspaces/{id}/documents` | Upload a file (multipart field `file`: `.pdf`, `.docx`, `.pptx`, `.xlsx`, `.md`, `.txt`; `MAX_UPLOAD_MB`, 20 by default, 4 on the public site). 409 if the same content is already in the workspace |
| `GET /api/v1/workspaces/{id}/documents` | List documents, newest first (`?source_id=` for one source's files) |
| `GET /api/v1/workspaces/{id}/documents/{doc}` | One document with its status, page count and chunk count |
| `GET .../documents/{doc}/chunks`, `GET .../chunks/{chunk}?context=0..3` | The document's chunks; one passage with its neighbours (the evidence panel) |
| `POST .../documents/{doc}/reindex` | Index again (e.g. after `failed`); safe to repeat |
| `DELETE .../documents/{doc}` | Delete the stored file, the vectors, the chunks and the document (uploader or owner) |
| `POST`, `GET /api/v1/workspaces/{id}/conversations` | Start a conversation (optional `title`); list yours, most recent first |
| `GET`, `DELETE .../conversations/{conv}` | A conversation with its messages, citations and your feedback; delete it |
| `POST .../conversations/{conv}/messages` | Ask: `{"question": "..."}`. Returns `status` (`answered`, `insufficient_evidence`, `fallback`), `content` with `[n]` markers, `claims`, `citations` (file, page, heading, quote, chunk), `search_query` (set when a follow-up was searched together with the previous question) and the audit fields |
| `POST .../conversations/{conv}/messages/stream` | The same answer as server-sent events: `stage` (`searching`, `writing`), `claim` (each verified claim with its citations, as the model finishes it), then `done` (the stored question and answer) or `error` (a problem body). Rate limit and access are checked before the stream starts |
| `POST .../conversations/{conv}/messages/prepare` | Your own model, step 1: `{"question": "...", "model_kind": "local" or "cloud"}`. Searches and builds the prompt. Returns `answer` when no model is needed (not enough evidence), otherwise `messages` (the prompt to send to the model), `evidence` (the passages, labelled `E1`…), a signed `ticket` and `expires_in`. 403 for `cloud` unless the owner allows it; counts toward the hourly question limit |
| `POST .../conversations/{conv}/messages/complete` | Step 2: `{"ticket": "...", "reply": "<the model's raw reply>", "model": "qwen3:4b", "error": null}` (or `reply: null` with `error`: `timeout`, `unreachable`, `http_error`, `bad_response`, `empty_reply`, `truncated`). Checks the reply against the ticket's passages and stores the answer (`model`: `browser-local:<name>` or `browser-cloud:<name>`). 422 for a tampered or expired ticket, 404 if it belongs to another user or conversation, 409 if already used |
| `POST /api/v1/workspaces/{id}/messages/{msg}/feedback` | `{"rating": 1}` or `-1`, optional `comment`; sending again replaces your vote |
| `POST /api/v1/workspaces/{id}/sources` | Add a public GitHub repository: `{"repository": "encode/httpx", "ref": "master", "include_globs": ["docs/**/*.md"]}`. The first sync runs in the background. 409 if it is already a source |
| `GET .../sources`, `GET .../sources/{src}` | Sources with status, last commit, file count and what the last sync added, changed, removed and skipped |
| `PATCH .../sources/{src}`, `POST .../sources/{src}/sync`, `DELETE .../sources/{src}` | Change `ref`/globs or `{"auto_sync": true}`; sync again (409 while running); delete the source and its documents |
| `POST /api/v1/workspaces/{id}/search` | `{"query": "...", "mode": "hybrid", "top_k": 10}`; modes `dense`, `bm25`, `hybrid`, `hybrid_rerank` |
| `GET /api/v1/usage` | Your fair-use quotas and hourly counts, and whether the site is full ([limits](#security)) |

Interactive docs: http://127.0.0.1:8000/docs (local only). Errors are RFC 9457 `application/problem+json`.

## Search and isolation

- One Qdrant collection; each chunk is a point with a `dense` vector (meaning) and a `bm25` sparse vector (exact words such as error codes). The payload holds only IDs.
- Hybrid fuses both rankings with Reciprocal Rank Fusion: BM25 alone finds `E4021` but misses "vacation allowance" (the text says "paid leave"), dense finds the paraphrase, hybrid finds both.
- Every vector query takes the workspace ID as a required argument and filters by it (a tenant index); hits are then joined to PostgreSQL with the workspace filter applied again.
- Memory (CPU): the API with the embedding models is ~400 MB with `EMBED_BATCH_SIZE=8`, `MODEL_THREADS=1`; the reranker adds ~330 MB, so `RERANK_ENABLED=false` on 512 MB servers.

## GitHub sources

- A sync costs two GitHub API calls: the commit the ref points to, and its file tree with each file's git blob SHA. File contents come from `raw.githubusercontent.com` pinned to the commit; each download is checked against its blob SHA.
- Comparing blob SHAs gives the exact change set: **added** files are indexed, **changed** files keep their document ID and get new chunks, **removed** files leave storage, Qdrant and PostgreSQL, **unchanged** files are not downloaded. Each file is committed on its own, so an interrupted sync resumes where it stopped.
- Live check: syncing the httpx docs from `1805ee0` to `e347fb5` changed exactly the 10 files GitHub's compare view lists; a resync of the same commit did nothing.
- **Automatic sync:** with `auto_sync` on, the background upkeep (every `MAINTENANCE_INTERVAL_S`, 300 s) syncs a source again once `AUTO_SYNC_INTERVAL_HOURS` (24) have passed since its last sync. The public site's free server sleeps when nobody uses it, so a due sync runs at the next wake-up (the first upkeep pass runs 30 s after start).
- Limits: public repositories only, `GITHUB_MAX_FILES` (500; 200 on the public site) files and `GITHUB_MAX_FILE_KB` (512) per file; binary, non-UTF-8 and empty files are skipped with a reason.

## Grounded answers

1. Hybrid search over the workspace (`ANSWER_SEARCH_MODE`, top `ANSWER_TOP_K` passages).
2. Evidence check: if the closest passage's cosine similarity is below `MIN_EVIDENCE_SCORE` (0.6), the answer is "insufficient evidence" and the model is not called. In the local check, covered questions scored 0.78–0.83 and unrelated ones 0.41–0.48.
3. The model (prompt `v2`) sees the passages as `<evidence id="E1">…</evidence>` (and, for a follow-up, the previous question and answer), is told to treat them as data, and replies in JSON: `{"insufficient_evidence": …, "claims": [{"text": …, "citations": [{"id": "E1", "quote": …}]}]}`.
4. The citation checker keeps a citation only if its ID was given to the model and its quote occurs in that passage (case, spacing, curly quotes, zero-width characters and `...` tolerated). Claims left without a citation, or adding a link no cited passage contains, are dropped.
5. If the model is off, unreachable, slow, or returns nothing verifiable, the answer falls back to quoted sentences (`status: "fallback"`): whole sentences (a wrapped line is not a sentence end), the best match first, further sentences only if they cover another part of the question or are the best one's context in the same paragraph. If most of the question's words are in none of the passages, the answer is "not enough evidence" instead.
6. Follow-ups: a question that starts like a continuation ("and…", "what about…"), is a bare topic ("part-timers?") or is short and refers back ("does that…") is searched together with the previous search text. A rule, not a model call, so it also works without a model.
7. Streaming: the reply is read as it is written; each claim object is checked as soon as it is complete and shown, while the whole reply is still checked and stored at the end.
8. Your own model: steps 1–3 run in `prepare`; the browser sends the prompt to the visitor's model; `complete` verifies the ticket's HMAC, expiry and owner, reloads exactly the ticket's passages with the workspace filter (a deleted or changed passage means the reply is not used), and runs steps 4–5 on the reply as if the server's own model had written it.
9. The answer is stored with its model, prompt version, search mode, latency, evidence score, passages considered and rejected citations. Conversations are private to the member who started them.

## Deployment

Everything runs on free plans ($0 a month). The browser talks to one origin; Vercel forwards `/api/*` to the API, so the session cookie is first-party.

| Piece | Service | Notes |
|---|---|---|
| Web app | Vercel | Static Vite build; `frontend/vercel.json` forwards `/api/*` to Render |
| API | Render, Docker (`backend/Dockerfile`, blueprint `render.yaml`) | 512 MB RAM: one worker, reranker off, small embedding batches, search models built into the image |
| Database | Neon PostgreSQL | Users, workspaces, documents, chunks, conversations |
| Uploaded files | A second Neon project | Table `stored_files` (Render's disk is wiped on every deploy); 50 MB per workspace; repository files are not stored |
| Vectors | Qdrant Cloud | One collection, filtered by workspace |
| Model | None on the server (`LLM_ENABLED=false`) | Answers are quoted, cited passages, or written by the visitor's own model in their browser ([how](#use-your-own-model)). Every free GPU host checked needs a card or a paid plan; `infra/modal/serve_qwen.py` serves Qwen3-4B on vLLM for anyone who can add one |
| Keep-alive | An external cron pinger, plus `.github/workflows/keepalive.yml` as a backup | Calls `/ready` every 10 minutes so the free services stay awake (GitHub throttles scheduled workflows on quiet repositories) |

**Deploy your own:**
1. Create the free accounts: Neon (two projects: app data and files), Qdrant Cloud, Render, Vercel, a Google OAuth client.
2. Render → New → **Blueprint** → this repository. Fill in the values `render.yaml` leaves empty (`DATABASE_URL`, `FILES_DATABASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`) in the dashboard. Use Neon's direct (not pooled) connection strings.
3. Vercel → import the repository with root directory `frontend`. Point the `/api` rewrite in `frontend/vercel.json` at your Render URL.
4. With the Vercel URL, set `GOOGLE_REDIRECT_URI` (`https://<app>.vercel.app/api/v1/auth/google/callback`), `POST_LOGIN_REDIRECT_URL` and `CORS_ORIGINS` on Render, and add the same origin and redirect URI to the Google OAuth client.
5. Point a free cron pinger at `https://<api>/ready` every 10 minutes (and/or set the repository variable `API_URL` for the GitHub workflow).
6. Check it: `/ready`, then the smoke test below, then seed the demo workspace.

**Smoke test** (upload → indexed → ask → every citation's quote is in its passage; a second account gets 404), with the session cookie of a signed-in browser (`ec_session`) kept in your shell only:

```powershell
cd backend
$env:SMOKE_SESSION = '<ec_session cookie>'
$env:SMOKE_SESSION_2 = '<cookie of a second account>'   # optional isolation check
python -m scripts.smoke https://<app>.vercel.app --expect fallback   # or --expect answered with a model
```

**Limits of the free setup.** The first request after the API has slept takes about a minute (the keep-alive avoids this). Uploads are capped at 4 MB because they pass through Vercel's proxy. `ANSWER_TOKEN_SECRET` is generated by Render; without it, a restart ends answer tickets in flight (the visitor asks again). Workspaces cannot be deleted yet, so the three workspaces an account may own are three for good.

## Tests

```bash
cd backend
pytest -q                          # unit + integration (integration skips without Postgres/Qdrant; no model needed)
pytest -q -m "not integration"     # unit only, nothing needs to be running
ruff check . && ruff format --check .
python -m scripts.secret_scan      # history + working tree
python -m scripts.injection_check  # live, needs the local model; writes eval/injection_results.json

cd ../frontend
npm run lint && npm run typecheck
npm test                           # Vitest + Testing Library, API mocked with MSW
npm run e2e                        # Playwright in the installed Chrome, against the real API and model
```

The end-to-end tests run the full flow (sign in → upload → indexed → ask → citation opens the passage), an off-topic question, the fallback with the model off (a second API on port 8001), history and members, and the own-model flow: the second API has no model, Chrome calls a local Ollama with Qwen3 (`E2E_BROWSER_MODEL_URL`, default `http://127.0.0.1:11435`), the answer is checked and stored, and the owner's cloud switch is tested. CI runs everything except the end-to-end tests and the live injection check, which need the models, and scans the full git history for secrets.

After changing the API, regenerate the frontend types: `python -m app.export_openapi ../frontend/openapi.json` (in `backend/`), then `npm run gen:api` (in `frontend/`). CI fails if either is out of date.

## Project layout

| Path | Contents |
|---|---|
| `backend/app/core` | Settings, logging, error format, request-ID middleware |
| `backend/app/db`, `backend/app/models.py` | SQLAlchemy, Alembic migrations, ORM models |
| `backend/app/api` | HTTP routes |
| `backend/app/auth`, `backend/app/workspaces` | Google Sign-In, sessions; workspace access control used by every workspace route |
| `backend/app/ingestion` | File checks, text extraction (PDF pages, Markdown headings, Word/PowerPoint/Excel), chunking |
| `backend/app/storage` | Original files (a local folder in development, a separate PostgreSQL database in production) |
| `backend/app/search` | Embeddings, BM25, reranker, the Qdrant store, background indexing, search modes |
| `backend/app/connectors` | GitHub client and source sync (diff by blob SHA) |
| `backend/app/answers` | Model client, prompt v2, citation checker, extractive fallback, follow-ups, streaming, answer pipeline, signed tickets for the visitor's own model (`client_model.py`) |
| `backend/eval` | Retrieval evaluation (questions, script, report, results), live injection results, README number generator |
| `backend/scripts` | Smoke test, demo seed, secret scan, live injection check |
| `backend/demo` | Demo workspace documents (fictional company) |
| `backend/tests` | Unit tests; `tests/integration` needs PostgreSQL and Qdrant; `tests/fixtures/injection` attack documents |
| `frontend/src` | API client and generated types, pages, components (chat, citation chips, evidence panel, sources, answer-model dialog, theme), `lib/browserModel.ts` (calls the visitor's model, previews verified claims) |
| `frontend/e2e` | Playwright end-to-end tests |
| `backend/Dockerfile`, `render.yaml`, `frontend/vercel.json` | Deployment |
| `infra/postgres`, `infra/modal` | Local test database setup; Qwen3 on vLLM for Modal |
