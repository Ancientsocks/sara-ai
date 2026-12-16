# Development

## Environment

```bash
cd backend
python -m venv .venv
source .venv/Scripts/activate
pip install -r requirements-dev.txt
cp .env.example .env
alembic upgrade head
uvicorn main:app --reload --host 127.0.0.1 --port 8000

cd ../frontend
npm install
npm run dev
```

The backend reads `.env` from its working directory. Settings are cached at import time, so
restart uvicorn after changing environment variables.

## Database workflow

```bash
cd backend
alembic current
alembic upgrade head
alembic revision --autogenerate -m "describe change"
alembic downgrade -1          # only against a disposable database
```

- PostgreSQL is the production database; SQLite is for development and tests.
- `core/database.py` provides a portable `GUID` type so the same models work on both.
- Never point development migrations at the surviving `backend/sara_ai.db` or at a
  production database you cannot recreate.

## Tests

```bash
cd backend
.venv/Scripts/python -m pytest -q                  # full suite
.venv/Scripts/python -m pytest tests/test_chat.py -q
.venv/Scripts/python -m pytest -m integration -q   # requires live Ollama
```

The suite uses a throw-away SQLite file in the system temp directory and httpx's ASGI
transport. It covers:

- bootstrap admin, open registration, disabled accounts, refresh rotation, logout, CSRF
  origin rejection, password change;
- conversation CRUD and cross-user isolation;
- provider catalog, credential encryption/masking, admin-only management;
- real Ollama connectivity and model discovery (skipped if Ollama is unreachable);
- SSE start/delta/usage/finish/done, persistence, duplicate client ids, regenerate, edit,
  non-streaming mode, provider errors;
- uploads, signed downloads, tampered tokens, size limits, per-user privacy;
- agents CRUD, file operations and ownership;
- admin stats, user updates and self-protection;
- Alembic upgrade and downgrade.

Frontend checks:

```bash
cd frontend
npm run typecheck
npm run build
```

## Adding a provider

1. Implement `list_models()` and `stream_chat()` in `backend/providers/`.
2. Add a `ProviderSpec` to `PROVIDERS_SPECS` in `providers/registry.py` with base URL,
   format and capabilities.
3. The catalog, connection form and protocol selection update automatically.
4. Add a test using a fake adapter; only add live tests for services you can actually reach.

Do not hardcode model lists. Discovery must come from the provider response, and
`run_connection_test` must only report success after a real HTTP response.

## Adding an agent

Implement `BaseAgent` in `backend/agents/base.py`, register it in `_AGENTS`, and keep the
tool surface explicit and allow-listed. Do not add shell, filesystem-write or arbitrary
code execution tools.

## Conventions

- Async SQLAlchemy everywhere; never perform lazy relationship loads inside response
  serialisation (use `selectinload`).
- Ownership checks live in the route/service that loads the row, not only in the UI.
- Provider and admin failures are reported with safe messages; detailed exceptions are
  logged server-side without credentials.
- Keep the frontend API contract in `frontend/src/lib/types.ts` in sync with
  `backend/schemas/__init__.py`.
