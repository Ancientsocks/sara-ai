# Architecture

## Runtime topology

```
Browser
  │  HTTPS (Tailscale Serve) or HTTP on the LAN
  ▼
Caddy  ── /auth/*, /api/*, /uploads/*, /healthz, /readyz, /docs* ──►  backend:8000 (FastAPI)
  │                                                                       │
  └── everything else ──► frontend:80 (nginx + static SPA)                ▼
                                                              PostgreSQL 16 (db:5432)
                                                              uploads volume (/uploads)
                                                              provider APIs (Ollama, etc.)
```

- Only Caddy publishes host ports (80/443). PostgreSQL, the backend and nginx are reachable
  only on the Compose network.
- The backend container runs as the unprivileged `sara` user and runs
  `alembic upgrade head` before uvicorn starts.
- Uploads live on the `uploads_data` volume and are read back through authenticated,
  signed URLs — never through a static directory mount.

## Backend modules

```
backend/
  main.py                  FastAPI app, lifespan, CORS, health; provider-independent startup
  core/
    config.py              pydantic-settings configuration
    database.py            async engine, session factory, portable GUID type
    security.py            Argon2id, JWT, refresh hashing, Fernet, signed URLs
    dependencies.py        bearer authentication, approval and admin guards
    rate_limit.py          in-process sliding-window limiter (production only)
    logging.py             log setup (no bodies or credentials)
  models/                  users, refresh tokens, providers, models, conversations,
                           messages, files, agents, audit events
  schemas/                 Pydantic request/response models
  api/v1/routes/           auth, conversations, chat, models, providers, files,
                           agents, admin
  services/                auth, provider, chat, file, agent execution, audit
  providers/               base adapter + ollama, openai_compatible, anthropic, google,
                           registry/catalog
  agents/                  base + file agent, registry
  alembic/                 async migration environment and initial revision
  tests/                   pytest suite (SQLite, ASGI transport)
```

## Data model

| Table | Purpose | Key relationships |
|---|---|---|
| `users` | Accounts, approval and role flags | 1–N conversations, refresh tokens, files |
| `refresh_tokens` | Hashed rotating refresh tokens | N–1 users, cascade delete |
| `providers` | Workspace-wide connections | 1–N provider_models |
| `provider_models` | Discovered models and enable flags | N–1 providers, unique (provider, model) |
| `conversations` | Chat threads owned by a user | N–1 users, 1–N messages |
| `messages` | User/assistant turns, status, usage, errors | N–1 conversations |
| `files` | Uploaded file metadata and owner | N–1 users |
| `agents` | Agent instances (type, prompt, capabilities) | N–1 users |
| `audit_events` | Sensitive admin/provider actions | actor → users (SET NULL) |

UUIDs are stored as native `uuid` on PostgreSQL and `CHAR(36)` on SQLite through a portable
type decorator. JSON columns store usage, capabilities, metadata and audit detail.

## Chat request flow

1. `POST /api/chat/stream` authenticates the bearer token and rate-limits per user.
2. `prepare_chat` verifies conversation ownership, resolves an **enabled** provider model
   (optionally constrained to a provider name), then:
   - edit: deletes the chosen user message and everything after it, inserts the edited text;
   - regenerate: deletes the chosen assistant message and everything after it;
   - normal: inserts the user message, de-duplicating on `client_message_id`;
   - truncates history to the last 40 non-empty, non-error turns;
   - inserts an assistant placeholder with status `streaming`;
   - titles a `New chat` from the first message.
3. The response is `text/event-stream`. Events, in order:
   `start` (message ids, provider, model) → `delta`* → `usage` → `finish` → `done`.
   Provider failures emit `error` then `done`.
4. The accumulated text, usage, finish reason, error and latency are written to the
   assistant row in a fresh session (also on client disconnect, where the row is marked
   `stopped`).

`stream: false` in the request produces a single `delta` with the complete response, so the
UI's "streaming off" preference does not lose content.

## Provider abstraction

`providers/base.py` defines `list_models()` and `stream_chat()` async iterators. Adapters:

- `ollama.py` — `/api/tags`, `/api/chat` NDJSON, real token counts.
- `openai_compatible.py` — `/models`, `/chat/completions` SSE; used by OpenAI and the
  OpenAI-compatible vendors plus `custom`.
- `anthropic.py` — `/models`, `/messages` with Anthropic SSE event types.
- `google.py` — `/models`, `:streamGenerateContent` with Gemini SSE.

`providers/registry.py` holds the catalog (base URLs, auth requirements, capabilities).
A connection's API key is encrypted with Fernet before storage; only a masked preview is
ever serialised.

## Frontend structure

```
frontend/src/
  App.tsx                  routes and session/guest/admin gates
  components/              AppShell, ChatMessage, Markdown, ModelPicker, SettingsNav, ui
  pages/                   Chat, Connections, Agents, Files, Settings, Login, Register,
                           Pending, Admin, NotFound
  stores/                  zustand auth, chat, preferences, UI/theme
  lib/                     api client, SSE parser, upload, types, formatting
```

TanStack Query caches providers, models, files, agents and admin data; Zustand holds the
session, conversations and local preferences. The API client retries once after refreshing
an expired access token through the HttpOnly refresh cookie.
