# Evidrion architecture

Evidrion answers questions and drafts letters from a PDF, using only what the PDF says.
This document explains how it is built and why. For setup and API details, see
[README.md](README.md) and [DEPLOY.md](DEPLOY.md).

## 1. What the design has to satisfy

| Requirement | How it is met |
| --- | --- |
| Answers and letters come only from the uploaded PDF | Retrieval-augmented generation (RAG), with citations checked in code, not trusted from the model (section 6) |
| Scalable backend | Stateless API, a job queue in Postgres, and interfaces for the model, storage and queue (section 9) |
| Modern chat UI | React 19 and TypeScript single-page app (section 7) |
| No hardcoded hosts or keys | One `.env` file read in one place; a test fails the build if a host, key or model name appears in the source (section 8) |
| Prompts kept separate | Every prompt and fixed user-facing text lives in `backend/src/app/prompt.py` |
| Clean, production-style structure | Layered backend with import rules enforced by a test, migrations, health checks, CI (sections 3, 10, 11) |

## 2. System overview

```mermaid
flowchart LR
    U[Browser] -->|HTML, JS, CSS| V[Vercel<br/>static React app]
    U -->|/api/* same origin| V
    V -->|rewrite /api/*| A[FastAPI API<br/>Render, Docker]
    A -->|SQL| P[(Postgres + pgvector<br/>Neon)]
    A -->|generate and embed| G[Gemini API]
    A --- W[Ingestion worker<br/>threads in the API, or its own service]
    W -->|claim jobs| P
    W -->|embed chunks| G
    A -->|PDF files| D[(File storage<br/>local disk, S3-compatible or GCS)]
    W -->|read PDFs, checkpoints| D
```

- The browser only ever talks to one origin. Vercel forwards `/api/*` to the backend, so the
  session cookie is a plain same-site cookie and no cross-site cookie settings are needed.
- Postgres holds everything durable: users, sessions, documents, chunks with their vectors, jobs,
  conversations, messages and rate-limit events. There is no separate vector database, cache or
  queue service to run.
- The AI provider is reached through two interfaces (`LLMClient`, `Embedder`). Gemini is the only
  provider implemented.

## 3. Backend layers

```
backend/src/app/
  core/          settings, errors, logging, request context, retry,     imports nothing else
                 circuit breaker
  prompt.py      every prompt and fixed user-facing text                imports nothing else
  db/            engine, session factory, table definitions             -> core
  llm/           LLMClient interface, Gemini client, test fake          -> core
  rag/           PDF loader, cleaner, chunker, embedder, citations,     -> core
                 letter checks (all pure logic and interfaces)
  storage/       FileStorage interface; local disk, S3-compatible, GCS   -> core
  jobs/          JobQueue interface                                     -> core
  workflow/      outbox event contract, job step definitions            -> core
  repositories/  all database access, always filtered by owner          -> core, db, rag, jobs,
                                                                           workflow
  identity/      Google ID-token verification                           -> core, services
  schemas/       request and response models                            -> core
  services/      use cases: ingestion, search, Q&A, letters, chat,      -> core, llm, rag, storage,
                 auth, usage limits, document management, outbox           jobs, workflow, repositories,
                 relay, idempotent requests                                 prompt, schemas
  api/           routes, middleware, error envelope                     -> core, services, schemas
  container.py   builds the real objects from settings (composition root)
  main.py        creates the app, starts the worker threads (WORKER_ENABLED=true)
  worker.py      the worker as its own process: python -m app.worker
  cli.py         management commands (outbox dead letters)
```

Routes call services, services call repositories and interfaces, and nothing points the other way.
`backend/tests/test_architecture.py` reads the imports of every module and fails if a layer imports
something it is not allowed to. A second test fails if a URL, API key or model name appears in
`src/app` outside the settings file. These two tests are why the structure stays clean as the
code grows.

Why this shape: the parts most likely to change (the AI provider, the file store, the queue) sit
behind small interfaces, so replacing one means writing one new file and changing one line in
`container.py`. Everything that decides behaviour (services, `rag/`) never imports a vendor library.

## 4. Upload and processing

```mermaid
sequenceDiagram
    participant B as Browser
    participant API as API
    participant DB as Postgres
    participant W as Worker
    participant G as Gemini

    B->>API: POST /documents (PDF)
    API->>API: check size, type, limits
    API->>DB: save document (processing) and queue a job
    API-->>B: 202 with document id
    loop every few seconds
        B->>API: GET /documents/{id}
    end
    W->>DB: claim next job (FOR UPDATE SKIP LOCKED)
    W->>W: extract text, clean, split into chunks
    W->>G: embed chunks in batches
    W->>DB: replace chunks and vectors, mark document ready
    API-->>B: status ready
```

- **Validation first.** The upload is streamed to disk while it is checked (size cap, `%PDF-`
  header), then opened before anything is stored: the page count, encryption and a sample of
  pages for text, so a 500-page manual is not extracted inside the request. Encrypted, image-only
  or text-less, empty, fake and over-long files are refused with a clear message. Limits are per
  person: 20 MB and 300 pages by default, 200 MB and 1,500 pages for administrators, who upload
  the rulebooks; `/auth/me` tells the frontend which applies. The same file uploaded twice is
  recognised and reopened.
- **Backpressure.** The upload reply says how many documents are queued ahead of it. Above
  `JOB_QUEUE_MAX` waiting jobs, uploads are refused with `503 QUEUE_FULL` and `Retry-After`
  before anything is stored, so nothing waits an unknown time.
- **Chunking.** Pages are cleaned and split into chunks of about 800 characters with 120 overlap,
  keeping the section heading and page numbers with each chunk, so every passage can be cited.
- **The queue is a table.** Workers claim jobs with `FOR UPDATE SKIP LOCKED`, so several workers can
  run without taking the same job. A job that fails for a temporary reason (the provider is busy) is
  returned to the queue up to three attempts. A job left "running" by a crashed worker is
  recovered. Processing is safe to repeat, because chunk replacement is idempotent. A running job
  refreshes its claim (a heartbeat every quarter of `JOB_STALE_SECONDS`), so a long document is
  never taken from a live worker. If heartbeats stop getting through and the job is claimed
  again, the attempt number acts as a fencing token: every job and step write by the old
  worker matches no row and it stops (`job_lost`), and its checkpoints go under its own
  attempt (`jobs/<job>/<attempt>/<step>.json`), which nothing reads.
- **Lanes.** Interactive threads take only documents below `BULK_MIN_PAGES` (100); bulk threads
  take any, oldest first. A long rulebook therefore never holds up a short upload. A person with
  `JOB_MAX_RUNNING_PER_OWNER` jobs running is skipped until one finishes, so one batch of uploads
  cannot take every thread. The API and the worker each have their own connection pool.
- **Checkpointed steps.** Extracting, chunking and embedding each save their output
  (`job_steps`, files under `jobs/<job id>/`), so a retried or recovered job resumes at the step
  that failed instead of starting over; the checkpoints are deleted when the job ends. Storing the
  chunks, marking the document ready and writing a `document_ready` event to the outbox happen in
  one transaction.
- **Long documents on a limited AI key.** Gemini counts each chunk as a request. Sending is paced
  below the per-minute limit (`core/pacing.py`), and a refused batch waits as long as Google
  asks. A document with more chunks than one batch is embedded in parts, each its own step
  (`embed_000030`), saved as it finishes. When the daily quota is spent the job is paused
  (`jobs.available_at`), other documents go ahead, and it later resumes from the last part.
  Failed tries are counted since a part was last saved, so a job that keeps moving is not given
  up on; one with no progress for `JOB_QUOTA_GIVE_UP_DAYS` fails. The document's `progress` shows
  the percentage and whether it is paused. Resuming after a restart needs storage that outlives
  the process, so not a host's temporary disk.
- **Several Google projects can share the embedding work** (`rag/gemini_keys.py`), with numbered
  keys. Each key counts as its own project unless `GEMINI_PROJECT_<n>` groups them. `GeminiKeyManager` takes turns between projects and keeps
  pace, cooldowns and counts per project, since Google's quotas belong to the project, not the key.
  A 429 moves on to another project only if it names a project quota; otherwise Google may be
  short of capacity, so it waits. A refused key (401, 403, or Gemini's 400 "API key not valid")
  is set aside for ten minutes and logged as an error; any other 400 fails at once; 5xx and timeouts
  retry with backoff. Only when no project is left does the document pause. This state is in
  memory: each process has its own, and after a restart Google's answers rebuild it. Logs:
  `embedding_request`, `embedding_request_failed`, `embedding_project_cooldown`,
  `embedding_key_rejected`, `ingestion_progress`.
- **Embedding model is recorded** on each document. A question against a document embedded with a
  different model or size is refused (`409 EMBEDDING_MISMATCH`), because vectors from different
  models cannot be compared.

## 5. Answering a message

Every chat message takes one path, decided by a small routing step.

```mermaid
flowchart TD
    M[Message] --> S{Obvious phrase?<br/>hi, thanks, can you read my files}
    S -- yes --> F[Fixed reply, no model call]
    S -- no --> R[Router call<br/>intent + standalone question]
    R --> I{Intent}
    I -- small talk, help, complaint,<br/>manipulation attempt --> F2[Fixed reply from prompt.py<br/>filled with real file names and limits]
    I -- question --> Q[Q&A pipeline]
    I -- letter or letter edit --> L[Letter pipeline]
    I -- off topic --> Q
    Q --> OUT[Saved and returned]
    L --> OUT
    F --> OUT
    F2 --> OUT
```

Two rules matter here. When the router is unsure it says "question", so a real question is always
searched and never brushed off. And replies that are not about the document are fixed text written in
`prompt.py`, so a model never writes them and cannot put an invented fact in them.

### Question pipeline

1. **Retrieve.** One SQL query runs a pgvector cosine search (HNSW index) and a Postgres full-text
   search, and merges the two rankings with Reciprocal Rank Fusion. A passage found by both beats one
   found by only one, with no need to compare scores on different scales. Every query is filtered by
   `document_id` and `owner_id`.
2. **Expand.** The chunks next to the best hits are added, in document order, so a section split over
   several chunks comes back whole.
3. **Gate.** If nothing is similar enough, the model is not called and the reply is the fixed refusal.
4. **Generate.** The model sees only the retrieved chunks, each in a labelled block, with the document
   text escaped so it cannot close a block or add a fake one. It returns structured output: the facts
   asked for, the source for each, and the answer as a list of claims (one per sentence or list item),
   each with its own source ids. The schema sent to the provider lists the supplied ids as an enum, so
   the model cannot write any other id.
5. **Verify.** Code checks each claim on its own: a fact claim is kept only if it cites a source that
   was really supplied, and "not stated" claims may not carry figures. Invented ids are dropped, page
   numbers come from our own records, removed sentences are reported under the answer, and an answer
   with no supported fact becomes the refusal. This proves each sentence points at a supplied passage,
   not that the passage says the same; the page shows the passage after each sentence so the reader
   can check. Multi-part questions are answered for the parts the PDF states and report the rest as
   not stated.

### Letter pipeline

The model drafts the letter in tagged segments: `DOC` (a fact from the document, with a citation),
`USER` (something the user typed) and `FORMAL` (greeting and wording). Code then enforces the tags:
a `DOC` segment must cite a source that was supplied, a letter needs at least one `DOC` segment, and
any number in a `USER` or `FORMAL` segment must appear in what the user typed. A draft that fails is
sent back to the model once with the reason. If it fails again it is shown as not finished, never as
a letter. Missing details are asked for, never invented.

Every turn stores the model, the prompt version, token counts and timings per stage.

### Drafting a court document from an order

For formats the department files often, the letter pipeline is not enough: the wording must be
the department's own, every fact checkable, and a wrong date never reach the court. The first
such format is the show-cause affidavit in a contempt case with the writ appeal pending.

1. The officer opens a ready PDF (the court's order) and starts a draft. The model reads the
   order's pages once (`draft-extract-v1`, the pages wrapped in `<page>` tags as data) and may
   only copy facts: case numbers, the order date, the petitioner, the relief, the operative
   paragraphs, each with its page and the words it came from.
2. `app.drafting` checks every proposal against the stored page text (`document_pages`): a fact
   is marked as read from the order only if its quote is on that page and its value is in the
   quote. Otherwise it is marked "check this", as is every paraphrase. Nothing is inferred.
3. The officer fills in what the order cannot say (the writ appeal, the deponent; saved to an
   officer profile for next time) and confirms what is doubtful. Each save carries the draft's
   revision, so a second window cannot overwrite it silently.
4. The template's checks run on every view: missing or unconfirmed facts, dates out of order
   and dates in the future block the download; others warn. The wording comes from the template,
   with the verification clause counting its own paragraphs.
5. The Word file is rendered from the same layout blocks the preview shows, in the samples'
   layout. It has no author in its properties and its name carries only the case number.

The model call is recorded in `generations` against the draft (`draft_id`), like a chat's.

## 6. Data model

| Table | Holds |
| --- | --- |
| `users`, `auth_sessions` | accounts (password hash or Google id) and hashed session tokens |
| `documents` | one row per PDF: owner, file name, status, page count, embedding model and size |
| `chunks` | text, section, pages, the vector (HNSW index) and a full-text column (index) |
| `jobs` | the processing queue: status, attempts, timings, progress, when a paused job may resume |
| `conversations`, `messages` | saved chats; each message keeps its full reply as JSON so a chat reopens exactly as it was |
| `rate_events` | one row per limited action, used for sliding-window limits |
| `admin_audit` | one row each time an administrator opens a user's data |
| `job_steps` | one row per finished or failed step of a job, with where its output is saved |
| `outbox`, `outbox_consumed` | events written in the same transaction as the change they report, and each consumer's record of the events it applied |
| `idempotency_keys` | the first result of a chat POST sent with an `Idempotency-Key`, returned for repeats for 24 hours |
| `generations` | one row per model call: model, prompt version, hashes of the prompt and schema, chunks retrieved, output, tokens, latency; deleted with its conversation |
| `prompt_registry` | every prompt version, prompt hash and schema hash combination ever sent |
| `document_pages` | each PDF's text, page by page, so a draft's quotes can be checked against it |
| `drafts` | a court document being drafted: its template and version, the facts with where each came from, a revision number, when it was downloaded |
| `officer_profiles` | the deponent details an officer saved, and when the age was recorded |

Schema changes go through Alembic migrations (eight so far). Every table that holds user content has
an `owner_id`, and every repository method takes it, so a query cannot be written without it.

## 7. Frontend

React 19 and TypeScript (strict), built with Vite, data fetching and caching with TanStack Query.

- `api/` is the only code that talks to the server: a typed fetch client plus one hook per endpoint.
- `features/` holds one folder per area: auth, layout, documents, chat, onboarding.
- `config.ts` is the only reader of build-time settings.
- Styles are plain CSS, one file per area, with shared colours and spacing as variables.
- The app handles waiting states (skeletons, an animated "Reading…" banner, a waiting animation per
  reply), errors with a retry button, and phone layouts. Motion respects `prefers-reduced-motion`.

## 8. Configuration, secrets and prompts

- All settings come from environment variables, parsed and validated once in `core/config.py`.
  There is a single `.env` file locally and the host's environment variables in production. Only
  `.env.example` files are committed.
- Settings that must be consistent are checked at start-up. For example, production refuses to start
  with demo auth or with cookies that are not marked secure.
- Prompts and fixed texts are in `prompt.py`, each family with a version string
  (for example `intent-v5`) that is saved with every message and every `generations` row, so a change
  in behaviour can be traced to a prompt change. `tests/test_prompt_versions.py` pins a hash of each
  prompt and its output schema, so editing either without bumping the version fails the tests.

## 9. How it scales, and where it does not yet

| Concern | Today | Path forward |
| --- | --- | --- |
| API instances | Stateless: sessions, limits and jobs live in Postgres, so more copies can run behind a load balancer | Add instances |
| Background work | Worker threads inside the API process on the free deploy; `python -m app.worker` runs them as their own service (in `docker-compose.yml`) | Run more worker copies; claiming uses `SKIP LOCKED`. Separate OCR pools come with scanned documents |
| Queue | Postgres table | Implement the `JobQueue` interface on Redis or SQS if volume demands it |
| File storage | Local disk by default; `STORAGE_BACKEND=s3` uses any S3-compatible store (S3, R2, B2, MinIO) and `STORAGE_BACKEND=gcs` Google Cloud Storage (Google's client, resumable uploads, the service's own identity on Google Cloud). One store per deployment; both stream in parts, with timeouts and bounded retries. A deleted document's file is removed through the outbox, so a store outage cannot leave it behind; a periodic sweep removes anything else unreferenced | Required once the API and worker run on different machines. Setup, permissions and lifecycle rules: DEPLOY.md |
| Vector search | pgvector with an HNSW index, in the same database | Fine into the millions of chunks. A dedicated vector store would be one new retriever |
| AI provider | Gemini for both generation and embeddings | The interfaces allow others. A Claude generation client and local embeddings are declared in settings but not implemented |
| Rate limits | Postgres sliding window | Move to Redis if limit checks become a hot path |

## 10. Security and privacy

- Passwords use scrypt. Sessions are random tokens stored hashed, delivered in HttpOnly cookies.
  Google sign-in verifies the ID token against the configured client id.
- Requests that change data must come from the site's own origin or an allowed origin.
- Limits per user: messages per minute and per day, uploads per day, number of documents. Login
  failures are limited per email and per address.
- Every document, chat and file access is checked against the owner, in the data layer.
- Document text is treated as data. It is escaped inside prompts, and a PDF that says "ignore your
  rules" has no effect on the rules.
- No secrets in the repository: `.gitignore` blocks every `.env` file except the `.env.example`
  templates, and a test fails the build if a key or host appears in application code.
- Not included yet: content moderation, personal-data redaction, email verification and password reset.

## 11. Reliability, observability and delivery

- **Health.** `/health/live` says the process is up; `/health/ready` also checks the database.
- **Logs.** Structured JSON, with a request id on every line, returned to the client as
  `X-Request-ID` and shown with errors so a support report can be traced.
- **Errors.** One error envelope with stable codes. Provider problems (busy, timeout, bad key) are
  separate codes with retry hints, and temporary ones are retried with backoff. After five
  failed model calls in a row a circuit breaker fails new calls at once for 30 seconds, then lets
  one trial through, so an outage does not make every request wait out its own timeout.
- **Repeated requests.** The frontend sends an `Idempotency-Key` with each chat message and
  resends it with the same key if the connection drops; the server answers a repeat with the first
  reply (no second model call or charge), or `409` with `Retry-After` while the first is running.
- **Outbox.** Events are delivered at least once by a relay in the worker; each consumer records
  the events it applied, so a redelivery does nothing. Dead letters are listed and requeued with
  `python -m app.cli outbox dead` and `outbox requeue`.
- **Storage consistency.** Storage failures are typed (`StorageUnavailable`, carrying only the
  provider's error code): uploads answer 503 and store no records, processing jobs are retried.
  Deleting a document writes a `document_deleted` event in the same transaction; its consumer
  removes the file and retries while the store is down. An upload whose transaction fails
  removes the file it stored. A sweep (`STORAGE_RECONCILE_HOURS`, or `python -m app.cli storage
  orphans`) removes old objects nothing refers to, and refuses when most files would go. In
  production the API and worker refuse to start on a publicly readable bucket
  (`python -m app.cli storage check`).
- **Per-stage timings** are logged for ingestion and for every chat turn.
- **CI.** On every pull request: lint, format check, type check and the full backend test suite against
  a real Postgres with pgvector; then the frontend type check, tests and production build.
- **Deploy.** Docker image for the API, `render.yaml` describing the service, and Vercel for the
  frontend, all on free tiers (see [DEPLOY.md](DEPLOY.md)).

## 12. Testing approach

- Backend tests run against a real Postgres, with the AI provider replaced by a fake, so the
  pipeline is tested end to end without network calls or cost.
- Architecture tests enforce the layer rules and the no-hardcoding rule.
- The frontend's API types are generated from the backend's schemas
  (`backend/scripts/generate_api_types.py`); a test fails if they are out of date.
- An evaluation set (`backend/eval/`) measures retrieval quality and message routing against the live
  model on demand.
- Frontend tests use a fake backend and cover upload, chat, sign-in, limits and error states.

## 13. Known limitations

- The free hosting sleeps when idle, so the first request after a quiet period is slow.
- On the free deploy uploaded PDFs sit on the server's disk and are lost on restart (set
  `STORAGE_BACKEND=s3` to keep them). Their extracted text, vectors and chats are kept in Postgres,
  so documents that finished processing keep working.
- The free Gemini tier has low limits and may use submitted content. Use non-confidential files.
- Only English full-text search is configured.
- Drafting has one format so far, reads only PDFs with a text layer (not scans), and keeps
  drafts per user (no sharing or approval yet).
- No metrics or tracing, only logs.
