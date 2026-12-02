# SARA AI

**Your private AI. Your workspace.**

SARA AI is a self-hosted, multi-user AI workspace. It is provider-independent: connect a
local Ollama instance, an OpenAI-compatible endpoint, or a hosted provider (OpenAI, NVIDIA
NIM, OpenRouter, Groq, Together, Cerebras, DeepSeek, Mistral, Anthropic, Google Gemini).
Models are always discovered from the endpoint — the application never ships a fake model
list or a fake "connection successful" state. A cloud provider such as NVIDIA NIM is enough:
no local GPU, local LLM or Ollama installation is required. Ollama is optional, and SARA
never installs it, pulls models for it, or creates a connection to it automatically.

> **Recovery note:** the backend source, Docker directory and frontend build configuration
> were lost in a failed folder move. The surviving frontend source, SQLite database,
> backup scripts and Caddy/compose configuration were preserved in a timestamped
> `recovery_snapshot_*` directory, and the missing pieces were rebuilt from the frontend's
> API contract and the surviving schema. See [PROJECT_STATUS.md](PROJECT_STATUS.md).

## Features

- Multi-user accounts with admin approval, Argon2id hashing, JWT access tokens and rotating
  HttpOnly refresh cookies.
- Provider management with encrypted credentials, connectivity tests, truthful model
  discovery and per-model enable/disable.
- Persistent conversations and messages in PostgreSQL, with SSE streaming, stop,
  regenerate, edit-and-resend, delete and search.
- Authenticated file uploads (per-user), signed download URLs and size/type checks.
- Safe file agents: inspect uploads, list files, encode/decode base64, build multimodal
  payloads. No shell or arbitrary-code execution.
- Admin dashboard: users, approvals, disabling, role changes, workspace counts.
- React 18 + TypeScript + Vite + Tailwind interface with dark/light themes and a responsive
  layout.
- Docker Compose deployment with PostgreSQL, non-root backend, nginx frontend and Caddy in
  front. Internal services publish no host ports.

## Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12 in Docker, FastAPI, SQLAlchemy 2 async, Alembic, Pydantic v2 |
| Database | PostgreSQL 16 (production), SQLite (development and tests) |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, React Router, TanStack Query, Zustand |
| Proxy | Caddy 2 (SSE-friendly, TLS-ready) |
| Deployment | Docker Compose, persistent volumes |

## Quick start (development)

Prerequisites: Python 3.10+ (3.12 recommended), Node.js 20+, npm. Ollama is **not**
required; a hosted provider such as NVIDIA NIM works on its own.

```bash
# Backend
cd backend
python -m venv .venv
source .venv/Scripts/activate        # Windows Git Bash; use .venv/bin/activate on Linux
pip install -r requirements-dev.txt
cp .env.example .env                 # set SECRET_KEY
alembic upgrade head
uvicorn main:app --reload --port 8000

# Frontend (second terminal)
cd frontend
npm install
npm run dev                          # http://127.0.0.1:5173
```

The first account created becomes the administrator; later accounts require approval in
**Admin → Users**. Open **Connections → Add connection**, choose **NVIDIA NIM** (or another
hosted provider), paste your API key, run **Test connection** and **Discover models**, then
select a model in Chat. The workspace starts with zero provider connections; nothing is
seeded or contacted at startup.

## Production (Docker Compose)

```bash
cp .env.production.example .env.production
# Edit every placeholder: POSTGRES_PASSWORD, PROD_DATABASE_URL, PROD_SECRET_KEY,
# PROD_PROVIDER_CREDENTIAL_ENCRYPTION_KEY and PROD_CORS_ORIGINS.
docker compose --env-file .env.production up -d --build
docker compose --env-file .env.production ps
```

Then open `http://127.0.0.1` (or your Tailscale HTTPS URL). See
[DEPLOYMENT.md](DEPLOYMENT.md) and [TAILSCALE_SETUP.md](TAILSCALE_SETUP.md).

## Tests

```bash
cd backend
.venv/Scripts/python -m pytest -q          # optional live Ollama test skips when absent
cd ../frontend
npm run build                              # TypeScript check + production bundle
```

## Documentation

| Document | Contents |
|---|---|
| [PROJECT_STATUS.md](PROJECT_STATUS.md) | Recovery report, what works, verification matrix, known issues |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Components, data model, request and streaming flows |
| [INSTALLATION.md](INSTALLATION.md) | Detailed setup, first-run and provider onboarding |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Local workflow, migrations, tests, conventions |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Production compose, secrets, operations |
| [SECURITY.md](SECURITY.md) | Controls, threat model and limitations |
| [BACKUP_RESTORE.md](BACKUP_RESTORE.md) | Daily backups, encryption key, restore drill |
| [TAILSCALE_SETUP.md](TAILSCALE_SETUP.md) | Private HTTPS access without a domain |
| [PROVIDERS.md](PROVIDERS.md) | Provider matrix, discovery and credential handling |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | Common failures and fixes |
