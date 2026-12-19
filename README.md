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
