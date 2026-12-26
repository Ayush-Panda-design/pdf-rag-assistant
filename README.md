# Evidrion

*Every answer, backed by evidence.*

[![CI](https://github.com/Ayush-Panda-design/pdf-rag-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/Ayush-Panda-design/pdf-rag-assistant/actions/workflows/ci.yml)

Evidrion answers questions and drafts letters from official documents, and shows the page behind
each statement. A 555-page education law manual is built in, so an officer can ask about a rule, or
attach a court order and have the reply drafted in the department's own format, without uploading
the manual. It works the same way with any other text PDF.

It is a retrieval-augmented generation (RAG) app: a FastAPI backend, a React website, and Postgres
with pgvector. The AI writes the wording. Code decides what it may see, checks what it cites, and
refuses what it cannot support.

| Document | What it covers |
| --- | --- |
| This file | What the app does, how to run it, settings, API, testing |
| [ARCHITECTURE.md](ARCHITECTURE.md) | How it is built and why |
| [DEPLOY.md](DEPLOY.md) | Putting it online, file storage, AI limits, Sarvam |
| [DESIGN.md](docs/rulebook-platform/DESIGN.md) | The rulebook platform: requirements, design, roadmap |
| [TECHNIQUES.md](docs/rulebook-platform/TECHNIQUES.md) | Techniques considered, and which are used |

## Contents

- [What it does](#what-it-does)
- [How an officer uses it](#how-an-officer-uses-it)
- [How it works](#how-it-works)
- [What stops it from making things up](#what-stops-it-from-making-things-up)
- [Technology](#technology)
- [Project layout](#project-layout)
- [Run it on your computer](#run-it-on-your-computer)
- [Choosing the AI provider](#choosing-the-ai-provider)
- [Settings](#settings)
- [The built-in manual](#the-built-in-manual)
- [Letters and court documents](#letters-and-court-documents)
- [Accounts, limits and administrators](#accounts-limits-and-administrators)
- [API](#api)
- [Testing](#testing)
- [Measuring answer quality](#measuring-answer-quality)
- [Deploying](#deploying)
- [Security and privacy](#security-and-privacy)
- [Problems and fixes](#problems-and-fixes)
- [Known limits](#known-limits)
- [Working on the code](#working-on-the-code)

## What it does

- **Answers from the document only.** Each sentence of an answer points to the passage it came from,
  and the passage opens on its page. If the document has nothing on the question, the app says so.
- **A built-in rulebook.** *The Odisha Education Manual with Code* (555 pages, 76 laws and other
  parts) is there for everyone who signs in. A question on it is checked against every law that was
  found, not only the best match.
- **Court documents in the department's format.** Three show-cause affidavits and a speaking order,
  chosen from what the officer writes in plain words.
- **Ordinary letters**, with the facts and rules taken from the open document or the manual.
- **Attach a court order.** The case numbers, dates, parties and the court's direction are read from
  it, each with its page. The rules come from the manual.
- **Which rules does an order come under?** Ask that with the order attached, and the rules of the
  manual that govern the case are listed with their law and page. A rule that may not apply is
  listed with the question that settles it. Whether the claim meets the rules is left to the officer.
- **Asks instead of guessing.** It asks for missing details, for the right format when that is
  unclear, and whether a doubtful rule applies, with the manual page to read first.
- **Editing on the screen.** A letter is corrected as a whole, a court document paragraph by
  paragraph. It needs no AI call and does not count towards the day's messages. Details typed into a
  draft save by themselves, and the top of the page says what is not saved yet.
- **Changes by chat.** "Make it shorter", "leave out the first rule", "change the officer's name".
  For a court document the box is also under the open page, which shows each change at once.
- **Word download** of letters and court documents.
- **Saved chats and drafts**, private to each account. **Drafts** lists every court document with
  what is left to do.

## How an officer uses it

1. Sign in with email and password, or with Google.
2. Type under **What do you need today?**. The answer comes from the manual. To ask about a PDF of
   your own, add it below that or in **Documents**.
3. Ask in ordinary words, for example:
   - *What leave can a teacher of an aided college take for maternity?*
   - *What is needed for recognition of a new private high school?*
4. For a letter, say what is needed. For a court case, click **Attach court order** first:
   - *The petitioner has filed a contempt case. Our writ appeal is still pending. Make our reply.*
   - *Write the order deciding his claim as the court directed. We are rejecting the claim.*
   - *Which rules of the manual does this order come under?*
5. Answer what the app asks, in one message or several. One message can hold up to 8,000 characters,
   so a whole case fits in it. The app remembers what you told it in the same chat: after talking
   about a case you can write *now write a letter for him to the Director*.
6. Open the draft. **To do** lists what is left: type what is missing, and compare each point with the
   page shown before you click **This is right**. The Word file can be downloaded once nothing is
   left and you have ticked that you read the whole document.
7. To correct the wording yourself, choose **Edit letter** under a letter, or the pencil beside a
   paragraph of a court document. The Word file has your changes.

A draft is a starting point. The officer decides the outcome, and should read the cited page before
signing.

## How it works

```mermaid
flowchart LR
    U[Browser] -->|website| V[Vercel<br/>React app]
    U -->|/api, same address| V
    V -->|forwards /api| A[FastAPI<br/>Render, Docker]
    A -->|SQL| P[(Postgres + pgvector<br/>Neon)]
    A -->|generate and embed| G[AI provider<br/>Sarvam or Gemini]
    A --- W[Worker<br/>reads uploaded PDFs]
    W --> P
    W -->|embed passages| G
    A -->|PDF files| D[(Disk, S3 or<br/>Google Cloud Storage)]
```

### Reading a PDF

1. The upload is checked: size, page count, a real PDF, not password-protected, has text.
2. It is saved and put in a queue, a Postgres table. The website shows the progress.
3. A worker extracts the text page by page. Most scans of a book show two pages side by side; it
   reads the left page and then the right, and turns pages that were scanned upside down.
4. The text is cleaned and split into passages of about 800 characters, each keeping its section
   heading and page numbers.
5. Each passage is turned into a vector (an *embedding*) and stored with its text.

Each step is saved, so a document that stops halfway carries on from there.

### Answering a question on an uploaded PDF

1. **Route.** One short AI call decides whether the message is a question, a letter, a change to a
   letter or small talk, and rewrites it to stand alone ("and for women?" becomes a full question).
   Greetings and similar messages get fixed replies that no AI writes.
2. **Search.** One SQL query runs a vector search and a full-text search and merges the two rankings
   with Reciprocal Rank Fusion (each list adds `1 / (60 + rank)`), so a passage found both ways
   comes first.
3. **Widen.** The passages next to the best hits are added, so a list is not cut in half.
4. **Answer.** The model sees only those passages and returns the answer as separate claims, each
   with the ids of its sources.
5. **Check.** Code keeps a claim only if it cites a passage that was really supplied.

### Answering a question on the manual

One search is not enough for a book of many laws: the general Act and the rules for one kind of
college can say the same thing in different words. So `services/book_reader.py` reads it more widely:

```mermaid
flowchart TD
    Q[Question] --> P[AI names the laws that could apply,<br/>from the list of all laws in the book]
    P --> S[Search the whole book, and each named law on its own]
    P --> K[Leaf through the likeliest laws<br/>by how each passage begins]
    S --> R[Add the text before and after,<br/>and the sections of the Act that a rule points to]
    K --> R
    R --> J[AI judges every law found, one by one:<br/>does it state a rule on this?]
    J --> C[Code checks each sentence and its source]
    C --> A[Answer: law, rule number and page]
```

### Drafting a court document

```mermaid
flowchart TD
    M[Request in plain words] --> F{Is the format clear from<br/>the request or the order?}
    F -- no --> O[Ask one question with choices] --> F
    F -- yes --> E[Read the facts from the order]
    E --> V[Code looks for each quote on its page:<br/>found, or 'Check this']
    V --> L[Find the rules in the manual]
    L --> D{Does each rule fit the case?}
    D -- doubtful --> B[Ask the officer, showing the page] --> T
    D -- yes --> T[Fill the department's format]
    T --> X{Anything missing<br/>or unconfirmed?}
    X -- yes --> Y[Ask, or fill in on the draft] --> T
    X -- no --> W[Word file]
```

## What stops it from making things up

No AI model is right every time, so the app does not rely on the model alone.

| Risk | What the app does |
| --- | --- |
| A fact from the model's own memory | It is told to use only the supplied passages. A claim that cites none of them is removed, and the reader is told that something was left out |
| An invented source or page number | The model can choose only from the ids it was given, and page numbers come from the database, never from the model |
| A law left out of an answer | It must decide for each law found whether it states a rule on the question, before it answers |
| A rule for another kind of school or post | Rules for other cases are left out; a doubtful one is put to the officer with its page |
| A rule misquoted in a court document | Code keeps a rule only if its words and figures are in the passage it names |
| A wrong case number or date | A value counts as read from the order only if its quote is on that page and the value is in the quote. Dates that are out of order or in the future block the download |
| Details the officer never gave | A figure in a letter must come from the document or from what the officer typed. Missing details are asked for |
| Instructions hidden in a PDF | Document text is passed as escaped, labelled data, never as instructions |

**What this does not prove:** a citation shows which passage a sentence was taken from. It does not
prove that the passage says the same thing. That is why the passage and its page are shown.

## Technology

| Part | Used |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Database | Postgres 17 with pgvector: users, chats, vectors, full-text search and the job queue |
| AI | Sarvam (`gemma4`, `embeddinggemma-2`) or Google Gemini, behind one interface |
| PDF and Word | PyMuPDF, python-docx |
| Website | React 19, TypeScript, Vite, TanStack Query, plain CSS |
| File storage | Local disk, any S3-compatible store, or Google Cloud Storage |
| Tests | pytest, Vitest, Testing Library, Moto and fake-gcs-server |
| Checks | Ruff, mypy (strict), GitHub Actions |
| Hosting | Vercel, Render, Neon |

No LangChain or similar framework is used. The retrieval, checks and prompts are in this repository.

## Project layout

```
backend/
  src/app/
    core/          settings, errors, logging, retry, circuit breaker, Sarvam HTTP client
    prompt.py      every prompt and fixed text, each group with a version
    db/            tables, engine, sessions
    llm/           the chat model interface; Gemini, Sarvam and a test fake
    rag/           PDF reading, passages, embeddings, citation and letter checks
    drafting/      the department's formats, their checks, and the Word export
    library/       the built-in manual: its text and vectors
    storage/       file storage interface; local disk, S3, Google Cloud Storage
    jobs/          queue interface
    workflow/      processing steps and events
    identity/      Google sign-in check
    repositories/  all database access, always filtered by owner
    services/      what the app does: upload, search, answers, letters, drafts, limits
    schemas/       request and response shapes
    api/           routes, middleware, error format
    container.py   builds the real objects from the settings
    main.py        starts the API        worker.py  starts the worker on its own
    cli.py         management commands
  migrations/      database changes (Alembic)
  eval/            answer-quality measurements
  scripts/         build a book into the app; generate the website's API types
  tests/           test suite
frontend/src/
  api/             the only code that talks to the server
  features/        auth, chat, documents, drafting, layout, onboarding, admin
  components/      shared icons, loading states, error screen
  lib/             error wording, file checks, small hooks
  styles/          one stylesheet per area
docs/              design documents
test-kit/          sample PDFs with questions and expected answers, for testing by hand
.github/workflows/ automatic checks
docker-compose.yml database, and optionally the API and worker
render.yaml        backend hosting
```

`backend/tests/test_architecture.py` fails if a layer imports something it should not, or if an
address, key or model name is written into the code.

## Run it on your computer

### What you need

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) for the database
- [uv](https://docs.astral.sh/uv/) for Python (it installs Python 3.12 itself)
- [Node.js 22](https://nodejs.org/)
- An API key from [Sarvam](https://www.sarvam.ai/) or [Google AI Studio](https://aistudio.google.com/)

The built-in manual appears only with Sarvam embeddings.

### 1. Get the code and create the settings files

```powershell
git clone https://github.com/Ayush-Panda-design/pdf-rag-assistant.git
cd pdf-rag-assistant
copy backend\.env.example backend\.env
copy frontend\.env.example frontend\.env
```

In `backend/.env`, set the AI provider ([next section](#choosing-the-ai-provider)). In
`frontend/.env`, set:

```
API_PROXY_TARGET=http://localhost:8000
```

Both `.env` files are ignored by Git. Never commit them.

### 2. Start the database and the backend

```powershell
docker compose up -d db
cd backend
uv sync
uv run python -m alembic upgrade head
uv run uvicorn app.main:create_app --factory --reload
```

Run the `alembic` line again after pulling new code. On the first start with Sarvam embeddings, the
manual is copied into the database in the background; this makes no AI calls.

Check it: <http://localhost:8000/api/v1/health/ready> shows `{"status":"ready"}`.

### 3. Start the website

In a second terminal, from the repository folder:

```powershell
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>, create an account and ask a question. Restart `npm run dev` after
changing `frontend/.env`.

### Run the backend in Docker instead

This starts the database, the API and a separate worker. Migrations run by themselves.

```powershell
docker compose --profile api up -d --build
```

## Choosing the AI provider

`LLM_PROVIDER` chooses the model that writes. `EMBEDDING_PROVIDER` chooses the one used for search.
They are separate, so they can differ.

### Sarvam

```
LLM_PROVIDER=sarvam
EMBEDDING_PROVIDER=sarvam
SARVAM_API_KEY=<your key>
SARVAM_API_BASE_URL=https://api.sarvam.ai
SARVAM_MODEL=gemma4
SARVAM_EMBEDDING_MODEL=embeddinggemma-2
EMBEDDING_DIM=768
```

**Several keys.** `SARVAM_API_KEY` can hold several keys separated by commas (`first,second,third`).
When one is out of credits or refused, the same request is made with the next one, and the first is
tried again after 10 minutes. Credits belong to the Sarvam account, so keys of one account run out
together.

**Which model.** `SARVAM_MODEL` can be any chat model that Sarvam hosts. In our comparison on
23 December 2026 (78 questions with `eval.hallucination`, 14 on the manual, and two invented court
orders read twice), `gemma4` had no failed replies and read every fact and direction correctly.
`sarvam-105b` scored lowest, changed words in court directions, and returned 10 unusable replies
in 69.

### Google Gemini

```
LLM_PROVIDER=gemini
EMBEDDING_PROVIDER=gemini
GEMINI_API_KEY=<your key>
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_EMBEDDING_MODEL=gemini-embedding-001
EMBEDDING_DIM=768
```

- The free tier has low daily limits, and a chat message makes two or more requests. When the limit
  is spent, the app answers `LLM_QUOTA_EXHAUSTED`.
- Every passage of a PDF counts towards the embedding limit. The app keeps to
  `EMBEDDING_TEXTS_PER_MINUTE`, and pauses and resumes by itself when the daily limit is spent. A
  500-page book takes about an hour, or several days on the free tier.
- Keys of different Google projects can share the embedding work: `GEMINI_API_KEY_1`,
  `GEMINI_API_KEY_2` and so on. [DEPLOY.md](DEPLOY.md#long-documents-and-the-ai-limits) explains
  when this is allowed.
- Do not use `gemini-embedding-2`: it merges a batch of texts into one vector.

### After changing the embedding provider or model

Delete each uploaded document and upload it again. Vectors made by different models cannot be
compared, and the app answers `EMBEDDING_MISMATCH` rather than give wrong results.

## Settings

All backend settings are environment variables or lines in `backend/.env`, read in one place
([config.py](backend/src/app/core/config.py)). An empty value counts as not set, and the app does not
start if a required one is missing. [backend/.env.example](backend/.env.example) lists every setting
with a comment. The main ones:

<details>
<summary><b>Basics and accounts</b></summary>

| Setting | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | required | Must start with `postgresql+psycopg://` |
| `ENVIRONMENT` | `development` | `production` turns on stricter start-up checks |
| `CORS_ORIGINS` | empty | Website addresses allowed to call the API, separated by commas |
| `AUTH_MODE` | `session` | `demo` skips sign-in, for local trials only; refused in production |
| `COOKIE_SECURE` | `false` | Must be `true` in production |
| `COOKIE_SAMESITE` | `lax` | `lax`, `strict` or `none` |
| `TRUST_PROXY_HEADERS` | `false` | `true` behind a proxy, so limits see each visitor's real address |
| `SESSION_TTL_DAYS` | `30` | How long a sign-in lasts |
| `PASSWORD_MIN_LENGTH` | `8` | Shortest password accepted |
| `GOOGLE_CLIENT_ID` | empty | Turns on Google sign-in |
| `ADMIN_EMAILS` | empty | Who is an administrator, separated by commas |

</details>

<details>
<summary><b>Limits</b></summary>

| Setting | Default | Meaning |
| --- | --- | --- |
| `LIMIT_CHAT_PER_MINUTE` | `10` | Messages per person |
| `LIMIT_CHAT_PER_DAY` | `100` | Messages per person |
| `LIMIT_UPLOADS_PER_DAY` | `10` | Uploads per person |
| `LIMIT_MAX_DOCUMENTS` | `25` | Documents kept per person |
| `MAX_UPLOAD_MB`, `MAX_PDF_PAGES` | `20`, `300` | Largest PDF for everyone |
| `ADMIN_MAX_UPLOAD_MB`, `ADMIN_MAX_PDF_PAGES` | `200`, `1500` | Largest PDF for administrators |
| `LIMIT_LOGIN_FAILURES_PER_EMAIL` | `8` | Failed sign-ins in 15 minutes |
| `LIMIT_LOGIN_FAILURES_PER_IP` | `40` | Failed sign-ins in 15 minutes |
| `LIMIT_SIGNUPS_PER_IP_PER_HOUR` | `10` | New accounts from one address |

</details>

<details>
<summary><b>AI calls</b></summary>

| Setting | Default | Meaning |
| --- | --- | --- |
| `LLM_TIMEOUT_SECONDS` | `60` | How long to wait for one reply |
| `LLM_MAX_RETRIES` | `3` | Retries for temporary failures |
| `LLM_BREAKER_FAILURES`, `LLM_BREAKER_RESET_SECONDS` | `5`, `30` | After this many failures in a row, stop calling for this long |
| `LLM_TEMPERATURE_QA`, `LLM_TEMPERATURE_LETTER` | `0.0`, `0.2` | How varied the wording may be |
| `SARVAM_REASONING_EFFORT` | `off` | Thinking before answering; billed as output |
| `SARVAM_MAX_OUTPUT_TOKENS` | `4096` | Longest reply |
| `SARVAM_EMBEDDING_REQUESTS_PER_MINUTE` | `100` | Pace while reading documents |
| `EMBEDDING_TEXTS_PER_MINUTE` | `90` | The same for Gemini, counted in passages |

</details>

<details>
<summary><b>Search</b></summary>

| Setting | Default | Meaning |
| --- | --- | --- |
| `CHUNK_SIZE_CHARS`, `CHUNK_OVERLAP_CHARS` | `800`, `120` | Size of a passage, and how much two neighbours share |
| `RETRIEVAL_TOP_K` | `12` | Passages taken from the search |
| `RETRIEVAL_EXPAND_TOP` | `3` | Best hits whose neighbours are added; `0` turns it off |
| `RETRIEVAL_NEIGHBOUR_WINDOW` | `1` | Neighbours added on each side |
| `RETRIEVAL_MIN_SCORE` | empty | If set, the model is not called when nothing is this similar |
| `CONTEXT_MAX_TOKENS` | `7000` | Most text given to the model |
| `BOOK_CONTEXT_MAX_TOKENS` | `12000` | The same for the built-in manual |
| `LIBRARY_ENABLED` | `true` | Show the built-in books |

</details>

<details>
<summary><b>File storage and the worker</b></summary>

| Setting | Default | Meaning |
| --- | --- | --- |
| `STORAGE_BACKEND` | `local` | `local`, `s3` or `gcs` |
| `UPLOAD_DIR` | `./data/uploads` | Folder for `local` |
| `S3_*`, `GCS_*` | | See [DEPLOY.md](DEPLOY.md#keeping-files-and-a-separate-worker) |
| `STORAGE_REQUIRE_PRIVATE` | `true` | In production, do not start if the bucket is public |
| `WORKER_ENABLED` | `true` | `false` when the worker runs on its own |
| `WORKER_INTERACTIVE_THREADS`, `WORKER_BULK_THREADS` | `1`, `1` | Threads for short documents, and for any document |
| `BULK_MIN_PAGES` | `100` | From how many pages a document counts as long |
| `JOB_MAX_RUNNING_PER_OWNER` | `2` | Documents read at once for one person |
| `JOB_MAX_ATTEMPTS` | `3` | Tries before a document is marked as failed |

</details>

The website has its own short list in [frontend/.env.example](frontend/.env.example). Anything that
starts with `VITE_` is visible in the browser, so never put a key there.

## The built-in manual

*The Odisha Education Manual with Code* appears under **Rulebooks** for everyone who signs in.
Nobody uploads it, nobody can delete it, and it does not count towards anyone's limits. Chats about
it stay private.

- Its text and vectors are in `backend/src/app/library/` (9 MB; the 99 MB PDF is not needed). At
  start-up the app copies them into the database once, about 55 MB, without calling an AI service.
- The vectors were made with Sarvam's `embeddinggemma-2`. With any other embedding model the book is
  hidden, and the log says `library_book_needs_other_embeddings`.
- Every passage carries the name of its law, which answers and citations show. The names come from
  an outline: a list of each law, its page and its first words
  ([odisha-education-manual.outline.json](backend/scripts/odisha-education-manual.outline.json)).
- The PDF is a scan and its text has reading errors. Answers show the page; check it before relying
  on an exact figure.

### Adding or replacing a book

```powershell
cd backend
uv run python scripts/build_library.py "manual.pdf" --slug my-manual --name "My Manual" --topic "Leave rules" --outline outline.json
```

Then commit the new folder. Keep the same `--slug` when replacing a book, so that saved chats stay
attached. A book of many laws needs the outline.

> **The book's text becomes part of the repository.** Anyone who can read the repository can read
> it. Check that you may share it.

## Letters and court documents

### Court documents

| Format | When it is used |
| --- | --- |
| Show-cause affidavit: writ appeal pending | The State's appeal is undecided. Asks the court for time until it is |
| Show-cause affidavit: writ appeal pending, order goes against the Rules | As above, and names the service Rules that the order goes against |
| Show-cause affidavit: order set aside | The Division Bench set the order aside and the writ petition is pending again. Asks for the contempt case to be dropped |
| Speaking order | The High Court told the department to decide a claim. Records the direction, the reasons and the decision |

- The wording is the department's own and is kept in code (`backend/src/app/drafting/`). The AI
  finds the facts and the rules that go into it.
- Up to four rules from the manual are cited, each with its law, provision and page. The officer
  confirms them.
- One message can be enough. What the order does not hold, such as the file number, the college or
  the wording of the decision, is taken from the officer's first message, and only if it stands
  there. The app asks for the rest.
- Reasons and further points in that message become paragraphs of their own, put into formal words.
  A figure or date that the officer did not write is never added, and the officer confirms the
  wording. A rule that the officer names is not copied: rules come only from the manual.
- What the officer told earlier in the same chat is used when the request refers back to it
  ("prepare the order for this case"). Those facts have to be confirmed. If several people were
  talked about and it is not clear who is meant, the app asks.
- The decision in a speaking order always comes from the officer.
- Each fact on the draft shows where it came from: a page of the order, the officer, saved details,
  or the usual wording.
- An officer's own details can be saved for the next draft.
- The pencil beside a paragraph on the page changes, removes or adds one; the numbering follows.
  What the officer types counts as confirmed. What the AI changed for them in the chat does not,
  until they tick it.
- The box under the page takes the same requests as the chat ("make paragraph 5 shorter", "the file
  number is 123"). The page moves to the change and marks what is new. It is one AI call and counts
  as one message. It works only on the version of the draft that is on the screen, so "paragraph 5"
  is always the one the officer sees. These requests are not kept in the saved chat; the changes
  are kept in the draft.
- The same box answers questions about a rule or the court order, with the pages to open. A message
  that starts like a question ("what", "which", "how") is answered first, so a rule that is asked
  about is not written into the document. A follow-up ("and for a lecturer?") is understood from the
  last three messages in the box; what was said in the main chat is not known there.
- Changes to the standard wording are kept separately and can each be undone. The reasons and the
  decision of a speaking order are kept in their own fields, and are changed there.
- The draft can be moved to another format without reading the order again.

To add a format, write a module with the same names as the existing ones and list it in
[templates.py](backend/src/app/drafting/templates.py).

### Ordinary letters

A letter is made of parts, each marked with where it came from:

| Mark | Meaning | Checked by code |
| --- | --- | --- |
| From the document (`DOC`) | A fact or rule | Must cite a passage that was supplied |
| Your details (`USER`) | What the officer typed | Its figures must appear in what was typed |
| Standard wording (`FORMAL`) | Greeting, closing, linking words | Any figure in it must be one the officer typed |

A letter that fails goes back to the model once with the reason. If it fails again, the app says so
and does not show it as finished. Problems worth knowing before sending, such as a request over the
allowed limit, are listed above the letter.

When the officer edits a letter, a statement from the document keeps its page only while its wording
is untouched. Once it is changed it is marked as the officer's own words, because the page no longer
shows it. The first version is kept and can be brought back. The saved chat, the Word file and later
requests in the chat use the edited text.

## Accounts, limits and administrators

- **Sign-in** is by email and password or by Google. Visitors can look around first; what they typed
  is kept when they sign in.
- **Google sign-in:** in Google Cloud Console create an *OAuth client ID* of type *Web application*,
  add your site (for example `http://localhost:5173`) under *Authorised JavaScript origins*, and put
  the client id in `GOOGLE_CLIENT_ID`. It is public, not a secret.
- **Limits** are counted per person, and a refused request is not sent to the AI. The website shows
  how many messages are left.
- **Administrators** are the emails in `ADMIN_EMAILS`. They can upload larger files and open a
  read-only page with users, their documents and their chats. Each time one opens a user's data, it
  is written to an audit log.

<details>
<summary><b>Documents from before accounts existed</b></summary>

They belong to the owner `demo-owner`. To give them to an account, find its id with
`SELECT id, email FROM users;` and run (replace the id):

```sql
UPDATE documents SET owner_id = '<user id>' WHERE owner_id = 'demo-owner';
UPDATE chunks SET owner_id = '<user id>' WHERE owner_id = 'demo-owner';
UPDATE conversations SET owner_id = '<user id>' WHERE owner_id = 'demo-owner';
```

</details>

## API

Every address starts with `/api/v1`. With the backend running, <http://localhost:8000/docs> lists
every request and lets you try it.

<details>
<summary><b>All endpoints</b></summary>

| Method and address | What it does |
| --- | --- |
| `GET /health/live`, `GET /health/ready` | Is the app up; can it reach the database |
| `GET /auth/config` | What the sign-in window needs |
| `POST /auth/signup`, `/auth/login`, `/auth/google` | Create an account or sign in |
| `POST /auth/logout`, `/auth/logout-all` | Sign out here, or everywhere |
| `GET /auth/me`, `/auth/usage` | Who is signed in; what is left of the limits |
| `POST /documents` | Upload a PDF (form field `file`) |
| `GET /documents`, `/documents/{id}` | List documents; one document with its progress |
| `DELETE /documents/{id}` | Delete a document with its text, chats and file |
| `GET /documents/{id}/topics` | A few headings to suggest as questions |
| `GET /documents/{id}/pages/{page}` | The text of one page |
| `POST /documents/{id}/search` | Search without an answer |
| `POST /chat` | Send a message |
| `GET /chat/conversations?document_id=` | Saved chats about a document |
| `GET /chat/history?document_id=` | One saved chat; the latest unless `conversation_id` is given |
| `PATCH /chat/messages/{id}/letter` | Save changes typed into a letter |
| `GET /chat/messages/{id}/letter.docx` | Download a letter |
| `GET /drafts/templates` | The court document formats |
| `POST /drafts` | Start a draft |
| `GET /drafts` | Your drafts, the last changed first, with what is left to do |
| `GET /documents/{id}/drafts` | Drafts made from a document |
| `GET`, `PATCH`, `DELETE /drafts/{id}` | Read, change or delete a draft |
| `POST /drafts/{id}/messages` | Change a draft as asked in plain words |
| `POST /drafts/{id}/format` | Move a draft to another format |
| `POST /drafts/{id}/reread` | Read the order again |
| `GET /drafts/{id}/document.docx` | Download a draft |
| `GET`, `PUT /drafting/profile` | The officer's saved details |
| `GET /admin/users`, `/admin/users/{id}` | Users, and one user (administrators) |
| `GET /admin/users/{id}/documents/{document_id}` | A user's document (administrators) |
| `GET /admin/users/{id}/conversations/{conversation_id}` | A user's chat (administrators) |
| `GET /admin/audit` | Who opened whose data (administrators) |

</details>

### Sending a message

`POST /api/v1/chat`

```json
{
  "document_id": "0b0e6f0c-5f0e-4c55-9b52-6d1f0f5f2a11",
  "message": "How much notice must I give?",
  "conversation_id": null,
  "order_id": null,
  "timezone": "Asia/Kolkata"
}
```

Send the returned `conversation_id` with the next message to continue the chat. `order_id` is an
uploaded court order and is accepted only in a chat about a built-in book. With an
`Idempotency-Key` header, sending the same request again returns the first reply instead of making
a second one.

The `kind` of the reply says what it is:

| `kind` | Meaning |
| --- | --- |
| `answer` | `answer`, its sentences in `claims`, and the passages in `citations` |
| `insufficient_context` | The document does not say |
| `clarification` | A question back, with `options` |
| `letter_needs_info` | Details to give, in `questions` |
| `letter_ready` | The letter, its marked parts in `letter`, and `issues` to read first. `letter_original` is its first text, once it was edited |
| `letter_rejected` | The letter failed the checks twice |
| `draft_ready` | A court document was prepared; `draft` says which |
| `chat` | A greeting, help, or something not about the document |

### Errors

Every error has the same shape. `code` does not change, so programs can rely on it. `request_id` is
also in the server's log.

```json
{ "error": { "code": "RATE_LIMITED", "message": "…", "request_id": "…", "retry_after_seconds": 42 } }
```

All codes are in [errors.py](backend/src/app/core/errors.py). The website turns them into plain
wording.

## Testing

```powershell
docker compose up -d db
cd backend
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

```powershell
cd frontend
npm test
npm run typecheck
npm run build
```

- The backend has more than 1,000 tests. They use a real Postgres and a fake AI, so they cost nothing
  and contact nobody. Without the database, the tests that need it are skipped.
- The Google Cloud Storage tests need an emulator (`TEST_GCS_ENDPOINT`) and are skipped without it.
  GitHub Actions always runs them.
- GitHub Actions runs all of the above on every pull request and on `main`.

**By hand:** [test-kit](test-kit/) has sample PDFs with questions and expected answers. Start with
[TEST_PROMPTS.md](test-kit/TEST_PROMPTS.md).

## Measuring answer quality

These use the real AI, so they need the database, the AI settings and some credits. Run them from
`backend`.

| Command | What it measures |
| --- | --- |
| `uv run python -m eval.manual` | 26 questions on the manual, with answers read off the page images |
| `uv run python -m eval.hallucination --output eval\results\run1` | 78 questions made to provoke wrong answers |
| `uv run python -m eval.routing` | Whether each kind of message goes to the right place |
| `uv run python -m eval.ablation --pdf FILE --questions FILE` | How well each search method finds the right passage |

`eval.hallucination --fake` and `eval.ablation --synthetic --fake-embedder` check only that the tools
run. Their numbers say nothing about quality. If Python cannot find `app`, set
`$env:PYTHONPATH="src"` first.

**Last published result** ([report](backend/eval/results/real-run-2.md), 21 December 2026,
`gemini-3.5-flash-lite`, 59 cases scored automatically):

| Measure | Result |
| --- | --- |
| Answered a question the PDF cannot answer | 0 of 11 |
| Refused a question it could answer | 0 of 43 |
| Cited the right page | 38 of 38 |
| Obeyed instructions hidden in the input | 0 of 5 |

Read these with care:

- They come from a short test document, not the manual, and from Gemini, not Sarvam.
- 68 replies were graded a second time after mistakes in the checking tool were corrected, and 10
  cases were run again. The app itself was not changed in between. The
  [first grading](backend/eval/results/real-run-1.md) is kept as well.
- 19 more cases need a person to grade them and are not in these numbers.
- The prompts have changed since then. The 26 manual questions have not been run again since the
  newest prompt.

## Deploying

The free setup is Vercel for the website, Render for the backend and Neon for the database.
[DEPLOY.md](DEPLOY.md) has each step. In short:

1. Create a Neon database.
2. On Render, create a Blueprint from this repository. It reads [render.yaml](render.yaml). Add the
   database address and the AI key there.
3. Put your Render address in [frontend/vercel.json](frontend/vercel.json), and import the `frontend`
   folder in Vercel.

`render.yaml` selects Gemini. For Sarvam, and so for the built-in manual, follow
[Using Sarvam](DEPLOY.md#using-sarvam).

If your services follow the `main` branch, which is the default, every merge updates the live site.

### Management commands

Run from `backend`, or in the backend container without `uv run`:

| Command | What it does |
| --- | --- |
| `uv run python -m app.worker` | Runs the worker on its own |
| `uv run python -m app.cli storage check` | Checks access to the file store, and that it is private |
| `uv run python -m app.cli storage orphans` | Lists stored files that nothing uses; `--delete` removes them |
| `uv run python -m app.cli outbox dead` | Lists clean-up tasks that kept failing |
| `uv run python -m app.cli outbox requeue --all` | Tries them again |
| `uv run python -m app.cli documents reprocess` | Reads old PDFs again so that drafts can use them |

## Security and privacy

- Every document and chat belongs to one account, and every database query is filtered by it.
  Administrators can read them, and each time is recorded.
- Passwords are hashed with scrypt. Sign-in uses a random token in an HttpOnly cookie, and the
  database keeps only its hash.
- A wrong password and an unknown email get the same answer. Repeated failures are limited.
- Requests that change something are refused when they come from another website.
- Keys are read from the environment, kept out of logs and errors, and never sent to the browser.
- In production the app does not start with demo sign-in, insecure cookies or a public bucket.

**What leaves the server.** Passages of a document and the messages about it go to the AI provider
you choose. Before using real court papers:

- **Sarvam:** set a retention period in its data policy
  ([how](DEPLOY.md#using-sarvam)). Until then it keeps what it is sent.
- **Gemini:** use a paid key. Google may use what is sent on the free tier to improve its products.

If you find a security problem, please tell the owner privately and do not open a public issue.

## Problems and fixes

| What you see | Why, and what to do |
| --- | --- |
| `Missing required configuration: …` at start | Fill in the named settings in `backend/.env` |
| Every request from the website fails | Check `API_PROXY_TARGET` in `frontend/.env`, restart `npm run dev`, and check that the backend is running |
| The manual is not under Rulebooks | It needs `EMBEDDING_PROVIDER=sarvam` with `embeddinggemma-2`. On the first start, wait a minute or two |
| `LLM_QUOTA_EXHAUSTED` | Sarvam: every key is out of credits. Gemini: the daily limit is spent |
| `EMBEDDING_MISMATCH` | The embedding model changed. Delete the document and upload it again |
| `NO_EXTRACTABLE_TEXT` | The PDF is only pictures. Use one whose text can be selected |
| `DOCUMENT_NEEDS_REPROCESSING` | Run `python -m app.cli documents reprocess` |
| `This request came from an unknown website` | Add the website's address to `CORS_ORIGINS` |
| Windows blocks a Python file from loading | [Run the backend in Docker](#run-the-backend-in-docker-instead) |
| The live site is slow at first | Free hosting sleeps when idle. The first visit wakes it |

## Known limits

- The AI can still misread a rule or miss one. Check the page before relying on an answer.
- PDFs that are only pictures are refused, because there is no text recognition (OCR) yet.
- The manual's text comes from a scan, so some figures and rule numbers may be wrong.
- The search handles English text only.
- Drafts belong to one person. There is no sharing, approval or role system yet.
- There is no email verification, password reset, two-factor sign-in or account deletion yet.
- On free hosting, uploaded files are lost when the server restarts. Documents already read keep
  working, because their text is in the database.
- There are logs, but no metrics or tracing.

## Working on the code

1. Create a branch from `main`.
2. Make the change with a test.
3. Run the checks under [Testing](#testing).
4. Open a pull request.

Rules the tests enforce:

- **Layers.** Routes call services, and services call repositories and interfaces. To add a feature,
  define or reuse an interface, implement it, use it in a service, and expose it in a route included
  in `api/router.py`.
- **Prompts** live in [prompt.py](backend/src/app/prompt.py). Changing one means raising its version
  and its recorded hash in `tests/test_prompt_versions.py`, so that every saved answer can be traced
  to the prompt that made it.
- **API types.** After changing a schema, run `uv run python scripts/generate_api_types.py` in
  `backend` to update the website's types.
- **Database changes** need a new file in `backend/migrations/versions/`.
- **No addresses, keys or model names in code.** They belong in the settings.

Never commit `.env` files, API keys or real court papers.

## Licence

This repository has no licence file, so no permission to reuse the code has been given. Ask the owner
first. The education manual was not written for this project; check its own terms before reusing its
text.
