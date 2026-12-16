# SARA AI — Project Status

**Date:** 2026-12-02
**State:** Recovered, rebuilt, tested, and running locally in Docker (Tailscale HTTPS pending user hostname).

## 1. Recovery summary

A failed move to a new folder deleted the backend application source, the `docker/` directory,
the frontend build configuration and several top-level files. Before any change, the
surviving data was copied to `recovery_snapshot_20261202_025449/` (backend directory with the
legacy SQLite database, frontend `src`, uploads, backups, scripts, compose, Caddyfile,
production env template).

Searches performed: all project folders, archives (`zip/7z/tar/rar`), Git repositories and
history, Alembic files, Python sources and alternate copies. **No recoverable copy of the
SARA backend source existed.** The unrelated `ai-adventure` application was found and left
untouched.

### Recovered (original, preserved)

- `frontend/src/**` — all React pages, components, stores and libraries.
- `backend/sara_ai.db` — legacy SQLite database (3 users, 1 provider, 4 models, 0 conversations). Never modified.
- `scripts/backup.sh`, `scripts/restore.sh`, `scripts/daily_backup.sh`, `scripts/install_backup_task.ps1`.
- `Caddyfile` (extended with docs routes), `.env.production.example` (rewritten after loss).
- Empty `uploads/`, `backups/` history and the registered Windows backup task.

### Reconstructed

- Entire backend: `main.py`, `core/`, `models/`, `schemas/`, `api/v1/`, `services/`,
  `providers/`, `agents/`, `alembic/`, `tests/`, requirements, `.env.example`.
- `docker/Dockerfile.backend`, `docker/Dockerfile.frontend`, `docker/nginx.conf`.
- Frontend build scaffolding: `package.json`, `package-lock.json`, `tsconfig.json`,
  `vite.config.ts`, `tailwind.config.js`, `postcss.config.js`, `index.html`.
- `scripts/import_sqlite.py`, `scripts/smoke_test.py`.
- Documentation set and ignore files.
- Backend fixes required to match the surviving frontend contract: `conversation_id` and
  `stream` are now sent with chat requests; password-change UI added; duplicate-conversation
  race fixed; text corrected where it claimed data was browser-only or uploads were shared.

## 2. Verification matrix

| Check | Command | Result |
|---|---|---|
| Backend test suite | `cd backend && .venv/Scripts/python -m pytest -q` | **40 passed** (62.66 s final run) |
| Migration upgrade | `alembic upgrade head` | PASS (SQLite, schema + `alembic_version`) |
| Migration round-trip test | included in pytest | PASS (upgrade and downgrade to base) |
| Frontend typecheck + build | `cd frontend && npm run build` | PASS — 2110 modules, `dist` produced |
| Compose validation | `docker compose --env-file .env.production config --quiet` | PASS |
| Caddy validation | `docker run … caddy validate` | `Valid configuration` |
| Docker images | `docker compose build` | PASS — backend 321 MB, frontend 74.6 MB |
| Stack health | `docker compose up -d --wait` | PASS — backend, frontend, db, caddy healthy |
| End-to-end smoke (fresh DB) | `python scripts/smoke_test.py --base-url http://127.0.0.1:8081` | **9/9 passed** (cloud-only, no provider seeded) |
| End-to-end smoke (configured DB) | `python scripts/smoke_test.py --base-url http://127.0.0.1` | **8 passed** (provider/chat skipped: NVIDIA is configured, not Ollama) |
| NVIDIA NIM integration | `python scripts/nvidia_integration_test.py` against `scripts/mock_nvidia_server.py` | **41/41 passed** — auth, discovery, streaming, switching, CRUD, masking |
| Live Ollama test | inside pytest and smoke test | PASS — `/api/tags`, discovery, real completion |
| Backup | `BACKUP_ROOT=backups/prod bash scripts/backup.sh` | PASS — dump, uploads, encrypted secrets, checksums |
| Restore | `bash scripts/restore.sh <dir>` | PASS — counts 2/1/2 → truncated 0 → restored 2/1/2 |
| Daily wrapper | `bash scripts/daily_backup.sh` | PASS — appends to `backups/prod/backup.log` |
| Scheduled task | `schtasks /Query /TN SARA-AI-Daily-Backup` | Ready, next run 03/12/2026 02:00, interactive |
| Browser UI (desktop) | Chromium at `http://127.0.0.1` | PASS — register, chat page, model picker, streaming, Markdown |
| Browser UI (mobile 390×844) | resized viewport | PASS — drawer navigation, no sidebar overflow |

## 3. Backend functionality

- Auth: signup with first-user admin bootstrap, open registration (no approval), login, rotating refresh
  cookies, logout (revokes sessions), `/auth/me`, password change, disabled-account rejection,
  Origin check, production rate limits.
- Conversations: create, list (with search parameter), detail, rename/model change, delete,
  message delete, ownership enforcement, automatic titles.
- Chat: SSE with `start`/`delta`/`usage`/`finish`/`done`/`error`, cancel persistence
  (`stopped`), regenerate, edit-and-resend, duplicate `client_message_id` protection,
  non-streaming mode, per-message usage/latency/error.
- Providers: catalog of 12 types, create/edit/delete, enable/default, encrypted keys, masked
  previews, connection test (optionally with a real completion), discovery/upsert, per-model
  enable/disable, global enabled-model registry.
- Files: upload with size/empty checks, safe names, per-user listing, delete, signed download
  URLs with expiry and tamper rejection.
- Agents: persisted per user, type registry (`file`), CRUD, execution with allow-listed
  `get_file_info`, `list_files`, `encode_base64`, `decode_base64`, `multimodal`.
- Admin: live stats, user list, approve, disable/enable, promote/demote, self-protection,
  audit events for admin and provider actions.
- Ops: `/healthz`, `/readyz`, `/docs`, `/openapi.json`, request timing logs without secrets.

## 4. Database

Tables: `users`, `refresh_tokens`, `providers`, `provider_models`, `conversations`,
`messages`, `files`, `agents`, `audit_events`. Portable UUIDs (native on PostgreSQL,
CHAR(36) on SQLite), JSON metadata, foreign keys with cascade/SET NULL, unique indexes on
email, refresh-token hash, provider name, (provider, model) and stored filename.

The legacy SQLite database is untouched. `scripts/import_sqlite.py` imports users,
conversations and messages read-only and skips existing ids; provider credentials must be
re-entered because the original encryption key was lost.

## 5. Providers actually tested

| Provider | Status |
|---|---|
| Ollama | Optional; **integration tested** against `127.0.0.1:11434` (discovery + real chat). Never seeded, installed or pulled. |
| NVIDIA NIM | **Live integration verified** with a real API key — Bearer auth, `/v1/models` discovery of 30 models, encrypted key storage, masking, connection test with a real completion, per-model verification (12 available, 4 unverified, 14 unavailable), model enable/disable, removal, and real chat streaming. |
| OpenAI, OpenRouter, Groq, Together, Cerebras, DeepSeek, Mistral | Implemented (OpenAI-compatible adapter); **awaiting credentials** |
| Anthropic | Implemented; **awaiting API key** |
| Google Gemini | Implemented; **awaiting API key** |
| Custom OpenAI-compatible | Implemented; exercised through the local Ollama endpoint |

No fake model lists or fake successful tests exist. Failures are surfaced verbatim.

## 6. Ollama note (optional)

Ollama is not required. The application starts with zero provider connections, never
installs or starts Ollama, never pulls a model, and never creates an Ollama connection at
startup. A cloud provider such as NVIDIA NIM is sufficient and is the default onboarding
path. If you already run Ollama, add it manually in Connections; discovery only reads the
models that are already installed.

On this host ~3.6 GiB RAM is free, so 7B models return HTTP 500 ("requires more system
memory") — the app reports and persists that error correctly. `smollm2:135m` was installed
for the earlier live test. Connection tests automatically pick the smallest non-embedding
model when a size hint is present in the model ID.

## 7. Deployment readiness

- `docker compose --env-file .env.production up -d` runs the full stack; backend executes
  migrations at start.
- Only Caddy exposes ports 80/443. Backend runs as UID 10001.
- A real local `.env.production` was generated with strong random values (not printed) and
  a Fernet credential key; `.backup_encryption_key` was generated for encrypted secret
  backups. Both are git-ignored.
- Local access verified at `http://127.0.0.1` (health, docs, SPA, auth, streaming, uploads).
- The database currently has **0 users**, 1 provider (`nvidia-nim`, NVIDIA NIM) and
  30 discovered models (12 available, 4 unverified, 14 unavailable), ready for the owner to
  register the first administrator.
- `PROD_CORS_ORIGINS` is `http://127.0.0.1`. Change it to the Tailscale HTTPS origin and
  restart before using that URL.

## 8. Not completed / external prerequisites

- **Tailscale HTTPS activation** — needs the machine's exact MagicDNS name
  (`tailscale status --json`). Then set `PROD_CORS_ORIGINS` and run
  `tailscale serve --bg --https=443 http://127.0.0.1:80`. Configuration and docs are ready.
- **Live tests for paid providers** — no credentials were available and none were invented.
- **Email delivery / self-service password reset** — not implemented; passwords are changed
  from Settings with the current password, and admins manage accounts.
- **Public domain + automatic Caddy TLS** — prepared but not configured (no domain).
- **CSP header** — recommended hardening; not added.
- **Strict multi-replica concerns** — rate limiting is in-process.

## 9. Start commands

```bash
cd "C:/Users/sam/Downloads/ai adventure/sara_ai"
docker compose --env-file .env.production up -d        # start
curl -fsS http://127.0.0.1/healthz                     # liveness
curl -fsS http://127.0.0.1/readyz                      # database readiness
docker compose --env-file .env.production ps           # status
docker compose --env-file .env.production logs -f backend
```

Development:

```bash
cd backend && source .venv/Scripts/activate && alembic upgrade head && uvicorn main:app --reload
cd frontend && npm run dev
```

Open `http://127.0.0.1`, register the first account (it becomes administrator), then use
**Connections → Discover models**.

## 10. Known issues

- 7B Ollama models cannot load on this host's current free memory; the failure is reported,
  not hidden.
- The frontend bundle is ~691 kB (207 kB gzip); Vite warns about chunk size.
- The access token is stored in `localStorage`; add a strict CSP before exposing the service
  to untrusted users.
- Two backup sets exist under `backups/prod/` from the restore drill and the daily wrapper;
  they contain the smoke-test accounts and can be deleted once no longer needed.
- An earlier scheduled backup run (before the key existed) logged a failure; subsequent
  runs succeed and the log now shows a complete backup.

## 11. Release verification — 2026-12-02

### Temporary test account cleanup
- `live.admin@example.com` is **not present** in the current database (0 users). No
  deletion was performed; the provider and its 30 models remain.
- The database is left with 0 users so the first real registration becomes the
  administrator. Provider credentials remain encrypted and usable.

### NVIDIA model availability
- Exact provider model IDs are preserved.
- Each model carries `verification_status`: `available`, `unverified`, or `unavailable`,
  plus `verified_at` and `verification_message`. Discovery alone sets `unverified`.
- Statuses are set only by a real completion call (`POST .../verify-availability`).
- Unavailable and unverified models are excluded from the chat model list; the
  Connections UI can filter by status.

### Provider UI (verified end to end in a browser)
- Add connection, API key entry, encrypted save, credential masking (`••••` preview),
  connection test with a real completion, discovery, model enable/disable, and removal
  all work. Credentials are never returned or logged.

### Fresh installation (verified)
- Docker Compose starts; PostgreSQL initializes at migration `0002_model_verification`.
- Frontend loads, backend is healthy (`/healthz`, `/readyz`).
- First administrator registration works on an empty database.
- NVIDIA provider can be configured from the UI.
- Real chat and SSE streaming work.
- No Ollama installation or model download is required.

### Security and data protection
- Existing provider data and uploads preserved (0 users at release).
- Backup/restore scripts verified (dump, uploads, encrypted secrets, checksums, dry-run).
- `.env.production` is git-ignored and docker-ignored; release includes
  `.env.production.example` only.
- Secret generation documented in `INSTALLATION.md` (secret key, Postgres password,
  Fernet credential key).
- `.gitignore` and `.dockerignore` exclude `.env*` (except examples), backups, uploads,
  `.backup_encryption_key`, `.runtime`, databases and node modules.

### Final checks
- Backend tests: 40 passed.
- Frontend build: PASS (TypeScript + Vite).
- Docker Compose validation: PASS.
- End-to-end smoke: 9/9 passed (fresh DB).
- No temporary API keys or test credentials in the repository.
