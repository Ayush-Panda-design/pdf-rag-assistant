# PDF RAG

Chat with a PDF: answers and letters generated strictly from the uploaded document.

## Layout

```
backend/src/app/
  core/          config, errors, logging, request context   (imports nothing else)
  prompt.py      every prompt and fixed user-facing text    (imports nothing else)
  db/            engine and session factory
  llm/           LLMClient protocol (Gemini, Claude, fakes)
  rag/           loader, chunker, embedder, retriever protocols
  storage/       FileStorage protocol
  jobs/          JobQueue protocol
  repositories/  data access, always filtered by owner_id
  services/      use cases: ingestion, Q&A, letters
  api/           routes, middleware, error envelope
  main.py        composition root (create_app)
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

## Ingestion and retrieval

1. `POST /api/v1/documents` (multipart `file`) uploads a PDF. Poll `GET /api/v1/documents/{id}`
   until `status` is `ready`.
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

Every turn is saved with the model, prompt version, token counts and latency. Each question is
answered on its own: earlier turns in a conversation are stored but not yet sent to the model.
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
