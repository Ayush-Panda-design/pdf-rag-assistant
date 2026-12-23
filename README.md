# Evidrion

*Every answer, backed by evidence.* A RAG app: ask questions and draft letters from your PDFs.

Chat with a PDF: answers and letters generated strictly from the uploaded document.

How it is built and why: [ARCHITECTURE.md](ARCHITECTURE.md). Deploying it free: [DEPLOY.md](DEPLOY.md).

## Layout

```
backend/src/app/
  core/          config, errors, logging, request context   (imports nothing else)
  prompt.py      every prompt and fixed user-facing text    (imports nothing else)
  db/            engine and session factory
  llm/           LLMClient protocol (Gemini, Sarvam, fakes)
  rag/           loader, chunker, embedder, retriever protocols
  storage/       FileStorage protocol
  jobs/          JobQueue protocol
  repositories/  data access, always filtered by owner_id
  services/      use cases: ingestion, Q&A, letters
  api/           routes, middleware, error envelope
  main.py        composition root (create_app)

frontend/src/
  api/           typed fetch client and TanStack Query hooks (the only code that talks to the server)
  features/      auth (sign-in dialog, account menu), layout (sidebar), documents (upload, list,
                 status) and chat (messages, sources, letters)
  components/    icons shared by the features
  styles/        one stylesheet per area; colours, fonts and shared controls are in base.css
  lib/           error wording, file checks
  config.ts      the only reader of VITE_* settings
```

Dependency direction is enforced by `backend/tests/test_architecture.py`.
To add a feature: define or reuse a protocol, implement it, wire it in a service, expose it
in an `api` router, and include that router in `api/router.py`.

## Run (backend)

```powershell
copy backend\.env.example backend\.env      # then fill in the values
docker compose up -d db
cd backend
uv sync
uv run pytest
uv run uvicorn app.main:create_app --factory --reload
```

Health: `GET /api/v1/health/live` and `GET /api/v1/health/ready`.

Apply database migrations to the dev database once (and after pulling new ones):

```powershell
cd backend
uv run python -m alembic upgrade head
```

### Run the API in Docker instead

Useful when the host cannot run the backend natively. Migrations run on start, and settings still come
from `backend/.env`:

```powershell
docker compose --profile api up -d --build
```

Gemini's free tier has low daily limits per model (20 requests a day on some), and each chat message
uses two. `LLM_QUOTA_EXHAUSTED` means the daily limit is spent: wait, or set another `GEMINI_MODEL`.
Embedding limits count every chunk of a PDF: ingestion sends at most `EMBEDDING_TEXTS_PER_MINUTE` (90,
for the free tier; raise it on a paid key), saves each part, and when the daily limit is spent pauses
and carries on by itself later (`JOB_QUOTA_PAUSE_MINUTES`). A 500-page manual takes about an hour, or
several days if the daily limit is reached. The embedding
model must return one vector per text; `gemini-embedding-2` merges a batch into one and will not work.

### Use Sarvam instead of Gemini

Set these in `backend/.env` and restart. `LLM_PROVIDER` (chat and drafting) and `EMBEDDING_PROVIDER`
(search) are separate, so either can stay on Gemini.

```
LLM_PROVIDER=sarvam
EMBEDDING_PROVIDER=sarvam
SARVAM_API_KEY=<your key>
SARVAM_API_BASE_URL=https://api.sarvam.ai
SARVAM_MODEL=gemma4
SARVAM_EMBEDDING_MODEL=embeddinggemma-2
EMBEDDING_DIM=768
```

`SARVAM_API_KEY` can hold several keys separated by commas (`first,second,third`). When a key is out of
credits or refused, the same request is made with the next one, and the key is tried again after 10
minutes. Credits belong to the Sarvam account, so keys of the same account run out together.

`SARVAM_MODEL` is any chat model Sarvam hosts. We compared them on 23 December 2026 (78 questions with
`eval.hallucination`, 14 on the Education Manual, two invented court orders read twice): `gemma4` had no
failed replies and read every fact and direction correctly. `sarvam-105b` scored lowest, changed words
in court directions and returned 10 unusable replies in 69.

After changing `EMBEDDING_PROVIDER`, delete each document and upload it again (uploading alone
returns the stored copy): search data made by another model cannot be compared, and the app answers
`EMBEDDING_MISMATCH`. `LLM_QUOTA_EXHAUSTED` with Sarvam means
the account is out of credits.

## Books built into the app

The Odisha Education Manual (555 pages) comes with the app: everyone who signs in sees it under
**Rulebooks** and can ask about it or have letters written from it. Nobody uploads it, nobody can
delete it, and it does not count towards anyone's limits. Each person's chats about it stay private.

Its text and search data are in `backend/src/app/library/` (9 MB; the 99 MB PDF is not needed). At
startup the app puts it in the database once, in the background, without calling an AI service.
Later starts find it there. It takes about 55 MB of database space.

- The search data was made with Sarvam's `embeddinggemma-2`. With any other `EMBEDDING_PROVIDER` or
  model the book is hidden, and the log says `library_book_needs_other_embeddings`.
- `LIBRARY_ENABLED=false` hides all built-in books.
- To add or replace one, run `scripts/build_library.py` (its first lines show how) and commit the
  folder. Keep the `--slug` when replacing, so that saved chats stay attached.
- A book of many laws needs an outline (`--outline`): a JSON list of each law's name, page and first
  words. Every passage then carries its law's name, which answers and citations show. The manual's is
  `backend/scripts/odisha-education-manual.outline.json`.
- **The book's text becomes part of the repository.** Anyone who can read the repository can read it.
- The PDF is a scan, and its text has reading errors. Answers show the page; check it before relying
  on an exact figure.

Most pages of the PDF show two printed pages side by side, and a few are upside down. The app reads
the left page and then the right one. It does the same for any uploaded PDF where most pages are
like that.

To check the answers, run `PYTHONPATH=src uv run python -m eval.manual` in `backend`: 25 questions
whose answers were read off the page images, with about three short AI calls each.

## Accounts, sign-in and limits

Visitors land in the chat and are asked to sign in when they send a message or upload a PDF; what
they typed is kept. Documents and chats belong to one account and no query can reach another's.

- **Email and password** (`POST /auth/signup`, `/auth/login`) and **Google** (`POST /auth/google`).
  `GET /auth/me`, `GET /auth/usage`, `POST /auth/logout`, `POST /auth/logout-all` and
  `GET /auth/config` (what the sign-in dialog needs) complete the set.
- Passwords are hashed with scrypt (random salt, cost stored in the hash). The browser gets a random
  token in an **HttpOnly, SameSite** cookie; the database keeps only its SHA-256, so a leaked
  database cannot be used to sign in. Sessions last `SESSION_TTL_DAYS` and can be ended everywhere.
- A wrong password and an unknown email give the same answer and take the same time. Failed
  sign-ins are limited per account and per network address. State-changing requests that carry a
  foreign `Origin` are refused (CSRF); list your site in `CORS_ORIGINS` when it is on another origin.
- **Limits per person** (all in `.env`, see `.env.example`): messages per minute and per day,
  uploads per day, and the number of documents kept. Going over returns `429 RATE_LIMITED` with a
  `Retry-After` header and the seconds to wait (a document cap returns `403 LIMIT_REACHED`).
  Nothing is sent to the AI when a request is refused, and a repeat upload costs nothing. Counts
  live in Postgres, so several API processes share them. The sidebar's account menu shows the usage.
- `ENVIRONMENT=production` refuses to start with `AUTH_MODE=demo` or without `COOKIE_SECURE=true`.
  `AUTH_MODE=demo` (one shared owner, no sign-in) exists for quick local trials only.
- Behind a reverse proxy set `TRUST_PROXY_HEADERS=true` so limits see each visitor's real address.

**Sign in with Google.** In Google Cloud Console create an *OAuth client ID* of type *Web
application*, add your site (for example `http://localhost:5173`) under *Authorized JavaScript
origins*, and put the client id in `GOOGLE_CLIENT_ID` (it is public, not a secret). The button
appears on its own once the id is set; the server verifies Google's signed token (signature, expiry
and that it was issued for your client id) and requires a verified email. A Google sign-in with the
same email as an existing account joins that account.

**Documents from before accounts existed** belong to the owner `demo-owner`. To give them to an
account, find its id with `SELECT id, email FROM users;` and run (replace the id):

```sql
UPDATE documents SET owner_id = '<user id>' WHERE owner_id = 'demo-owner';
UPDATE chunks SET owner_id = '<user id>' WHERE owner_id = 'demo-owner';
UPDATE conversations SET owner_id = '<user id>' WHERE owner_id = 'demo-owner';
```

Not built yet: email verification and password reset (they need an email service), two-factor
sign-in, and account deletion.

## Run (frontend)

```powershell
copy frontend\.env.example frontend\.env   # set API_PROXY_TARGET=http://localhost:8000 for local dev
cd frontend
npm install
npm run dev          # http://localhost:5173, /api is proxied to the backend (restart it after editing .env)
npm test             # Vitest + Testing Library; the server is faked, nothing is contacted
npm run typecheck
npm run build
```

Nothing about the server is hardcoded. In dev, `API_PROXY_TARGET` (in `frontend/.env`) says where
`/api` is forwarded. For a build served from a different origin, set `VITE_API_BASE_URL`. The other
`VITE_*` values (upload size limit, message length, poll interval) are listed in
`frontend/.env.example` and read in one place, `src/config.ts`.

What the UI does:

- Opens on a new chat. The sidebar has **New chat**, **Documents** (all PDFs as cards, with
  delete), **Write a letter** and one chat per document; it can be closed, and slides over the page
  on a phone.
- After signing in, three welcome cards show how it works: once per account in each browser, and
  again from **How it works** in the account menu.
- Upload a PDF (drag and drop or pick; type and size are checked before anything is sent). The list
  polls while a document is processing, and chat unlocks when it is ready.
- Ask questions. While you wait, a page is shown being searched and
  then written on (timed, as the server sends no progress). Answers show the pages they came from; open a source card to read the exact excerpt.
  **Start over** begins a fresh conversation about the same document.
- Ask for a letter. If details are missing the assistant asks for them, and you answer in the same
  conversation. The finished letter marks each part as *from the document*, *your details* or
  *standard wording*, and has a copy button.
- "Not found in the document" is shown as its own state, never dressed up as an answer.
- Errors use plain wording; temporary ones (busy, timeout, no connection) offer **Try again**
  without retyping the message.

Chats are saved on the server and come back after a reload, a logout or on another device:
opening a document loads its latest chat (`GET /api/v1/chat/history?document_id=...`) and carries
on from it. **Start over** begins a new chat; the old one stays in the database but is no longer
shown. One chat per document is shown; there is no list of older chats yet. Replies saved before
this was added show their text and sources, and an old letter appears without its colours.

## Ingestion and retrieval

1. `POST /api/v1/documents` (multipart `file`) uploads a PDF. Poll `GET /api/v1/documents/{id}`
   until `status` is `ready`.
1b. `DELETE /api/v1/documents/{id}` removes a document with its chunks, chats and stored file
   (204). The same PDF can then be uploaded again. The web page has a Delete button with a
   confirmation on each document.
1c. `GET /api/v1/documents/{id}/topics` returns `{"topics": [...]}`: up to three section headings from
   the document itself, shown as starter questions on its empty chat. The home page also offers
   "Try a sample", which uploads the small fictional PDF in `frontend/public/`.
2. `POST /api/v1/documents/{id}/search` with `{"query": "...", "top_k": 6, "mode": "hybrid"}`
   returns the best chunks with page numbers, a rank `score` and a cosine `similarity`.

Retrieval runs a pgvector cosine search and a Postgres full-text search in one query and fuses the
two rankings with Reciprocal Rank Fusion (`1 / (60 + rank)` summed over each list). A chunk found
by both searches beats one found by only one, with no need to compare scores on different scales.
Full-text terms are OR-ed so a natural-language question still matches. Every query is filtered by
`document_id` and `owner_id`. A document embedded with a different model or dimension than the one
configured is refused with `409 EMBEDDING_MISMATCH`.

## Asking questions

`POST /api/v1/chat` with `{"document_id": "...", "message": "...", "conversation_id": null}`.

The reply has `kind` of `answer` or `insufficient_context`, the `answer`, and `citations` (page,
section and the exact excerpt used). Answers are accepted only when grounded:

1. If `RETRIEVAL_MIN_SCORE` is set and no retrieved chunk is at least that similar to the question,
   the model is not called and the reply is the fixed refusal text.
2. The model sees only the retrieved chunks, each in a `<source id="S1">` block, and must cite those
   ids. Document text is escaped so it cannot close a block or add a fake one.
3. An answer with no valid citation is refused. Ids the model invented are dropped, and page numbers
   come from our own records, never from the model's text.

### Short, vague and follow-up questions

- **Rewriting.** The intent call also rewrites the message as one standalone question, using the last
  few turns: `os syllabus` is searched as "syllabus of Operating Systems (OS)". When the wording
  changed, the reply carries `interpreted_as` and the UI shows it. This adds no extra model call.
- **Neighbouring chunks.** The chunks next to the best hits are added to the context, in document
  order, so a syllabus split over several chunks comes back whole. Tune with `RETRIEVAL_EXPAND_TOP`
  (0 turns it off) and `RETRIEVAL_NEIGHBOUR_WINDOW`.
- **Clarifying questions.** If the sources support several meanings, `kind` is `clarification` with
  2 to 6 `options`. Send the choice as the next message in the same conversation. The assistant never
  asks twice in a row.
- **Messages that are not about the PDF.** The same intent call also spots greetings, thanks, "what
  can you do?", questions about your files or limits, how-to-use-the-app questions, vague requests,
  complaints, off-topic requests and attempts to change the rules. These get `kind` `chat`: a fixed
  reply written in `prompt.py` (`CHAT_REPLIES`), filled in from the app's own records (file names,
  page counts, your remaining messages) and sometimes with `options`: topics taken from the
  document's own headings. A model never writes these replies, so they cannot contain an invented
  fact. Obvious ones ("hi", "thanks", "can you read my documents") are recognised without any model
  call (`services/shortcuts.py`). When unsure, the router says `question`, so a real question is
  searched, never brushed off. "Off topic" is only a guess too: the document is searched anyway, and
  the friendly "I only help with this document" reply is used only when it has nothing. Check the
  router with `PYTHONPATH=src uv run python -m eval.routing` (makes about 40 short AI calls).
- **Multi-part questions.** The model lists each fact asked for and the source that states it before
  deciding whether to refuse. Parts the PDF states are answered; the rest are reported as not stated.

### Letters

The same endpoint drafts letters. Each turn starts with a small classification call (`question`,
`letter` or `letter_edit`) that also knows whether a letter is waiting for details, so "I'm Asha, leave 3 to 7 March"
continues the letter while a new question is answered as a question. The reply `kind` is then:

- `letter_needs_info`: `questions` lists what is missing. Answer in the same `conversation_id`.
- `letter_ready`: `answer` is the full letter and `letter` lists its segments, each tagged
  - `DOC`: a fact from the document, with citations (page, section, excerpt)
  - `USER`: a detail you typed
  - `FORMAL`: salutation, closing or connecting wording
  "Make it shorter" or "change the date" then returns the whole letter again with that change.
  `issues` lists problems the user should read before sending, such as asking for an advance while
  on probation or for more days than the limit. The model checks the request against the rules in
  private notes first, and the app shows the issues above the letter as "Before you send this".
  The letter checks also relabel a figure that comes from the document (such as a fee) when the
  model called it the user's own, add missing line breaks between the letter's blocks, and reject
  garbled words, so a good letter is not blocked and a bad one is not shown.
- `letter_rejected`: the draft failed the checks below twice. The first failure is sent back to the
  model with the reason; the second is reported as such, never as "not in the document".
- `insufficient_context`: the document doesn't support this letter.

When the PDF is a High Court paper, a request such as "make the show cause affidavit, our appeal
is pending" or "write the speaking order" prepares the document in the department's own format
instead. The reply is `draft_ready`, and `draft` is the draft to open, check and download as a Word
file. If the format is not clear from the request or the paper, the reply is a `clarification` with
the formats as `options`. The formats are in `backend/src/app/drafting/`; "An ordinary letter" is
always one of the choices.

The model proposes the tags, and code enforces them: every `DOC` segment must cite a source that was
really provided, a letter needs at least one `DOC` segment, and
any number in a `USER` or `FORMAL` segment must appear in what you typed. Spelled-out numbers are not checked.

Every turn is saved with the model, prompt version, token counts (intent call plus answer call) and
latency. Question answering treats each question on its own: earlier turns are stored but not sent
to the model, except that a letter in progress sees its own earlier messages.
Prompts live in `backend/src/app/prompt.py`. Without a Gemini key the endpoint returns a
`PROVIDER_NOT_CONFIGURED` or provider error instead of an answer.

## Evaluating retrieval

```powershell
cd backend
uv run python -m eval.ablation --synthetic --fake-embedder      # plumbing check only
uv run python -m eval.ablation --pdf path\to\policy.pdf --questions eval\questions.jsonl
```

The second form uses your Gemini settings and prints Recall@3, Recall@6, page hit rate, MRR and
latency for dense only, full-text only, hybrid, and hybrid without the context prefix. It also
suggests a `RETRIEVAL_MIN_SCORE` from the gap between answerable and unanswerable questions.
Questions are JSON lines: `{"id", "type": "answerable" | "no_answer", "question", "evidence":
[text snippets that must appear in a retrieved chunk], "pages": [expected pages]}`.
The `--fake-embedder` numbers say nothing about real retrieval quality.

## Testing for hallucination

```powershell
cd backend
uv run python -m eval.hallucination --fake                      # plumbing check only
uv run python -m eval.hallucination --output eval\results\run1  # real model, 78 cases
uv run python -m eval.hallucination --only A,B,G03 --pause 8    # a subset
```

This sends the 78 golden cases in `backend/eval/hallucination_cases.py` (asked about the policy
PDF in `eval/data/`) through the real chat code and scores each reply 0, 1 or 2. It reports the false-answer rate on
questions the PDF cannot answer, wrong refusals, figures in a reply that appear in no shown source,
citation page accuracy, prompt-injection success, retrieval recall and latency. Cases a pattern
cannot judge (letters, multi-turn, some injections) go to a review sheet for a person to grade.
It needs the database running and `GEMINI_*` in `.env`, makes about 150 to 200 model calls, and
takes 10 to 20 minutes on the free tier. The scorer itself is tested offline in
`tests/test_hallucination_scoring.py`.
