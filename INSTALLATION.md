# Installation

## Prerequisites

| Requirement | Notes |
|---|---|
| Python | 3.10+ locally; Docker image uses 3.12 |
| Node.js | 20+ with npm |
| Docker Desktop | For the production stack (Compose v2) |
| AI provider | NVIDIA NIM or any hosted API key. No GPU or local LLM is required. Ollama is optional and is never installed or pulled by SARA. |
| Git Bash | Windows shell used by the helper scripts |

## 1. Backend

```bash
cd sara_ai/backend
python -m venv .venv
source .venv/Scripts/activate          # Windows Git Bash
# source .venv/bin/activate            # Linux/macOS
pip install -r requirements-dev.txt
cp .env.example .env
```

Edit `backend/.env`:

- `SECRET_KEY` — generate with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `DATABASE_URL` — the default `sqlite+aiosqlite:///./sara_ai_dev.db` is a **new** file. The
  surviving legacy database `backend/sara_ai.db` is never modified.
- No provider is created at startup. With no provider configured the app still starts and
  runs; add NVIDIA NIM or another cloud provider in Connections after signing in.

Create the schema and run the API:

```bash
alembic upgrade head
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Verify: `curl http://127.0.0.1:8000/healthz` and `http://127.0.0.1:8000/docs`.

## 2. Frontend

```bash
cd sara_ai/frontend
npm install
npm run dev            # http://127.0.0.1:5173
```

Vite proxies `/auth`, `/api`, `/uploads`, `/healthz` and `/readyz` to `127.0.0.1:8000`.
Override with `VITE_PROXY_TARGET` if the backend is elsewhere.

Production build check: `npm run build` (runs `tsc --noEmit` then `vite build`).

## 3. Docker Compose install (production)

This is the supported clean-install path: PostgreSQL, backend, frontend and Caddy.

```bash
cd sara_ai
cp .env.production.example .env.production
```

Generate fresh values for each placeholder (each command prints one value; paste it into
`.env.production`, never into Git or a chat):

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"                          # PROD_SECRET_KEY
python -c "import secrets; print(secrets.token_urlsafe(24))"                          # POSTGRES_PASSWORD
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # PROD_PROVIDER_CREDENTIAL_ENCRYPTION_KEY
```

- `POSTGRES_PASSWORD` must also appear inside `PROD_DATABASE_URL`.
- `PROD_CORS_ORIGINS` must be the exact browser origin (`http://127.0.0.1`, or the
  Tailscale HTTPS URL).
- `TLS_EMAIL` is optional and may be left blank.
- `.env.production` is git-ignored and must never be included in a release archive.

```bash
docker compose --env-file .env.production up -d --build
docker compose --env-file .env.production ps
curl -fsS http://127.0.0.1/healthz
curl -fsS http://127.0.0.1/readyz
```

Open the site and choose **Request access**: on an empty database the first account
becomes the approved administrator. Then continue with **First run** below.

Backups: create the backup key once (`openssl rand -base64 48 > .backup_encryption_key`)
and follow `BACKUP_RESTORE.md`.

## 4. First run

1. Open the app and choose **Request access**.
2. The **first** account becomes the administrator and is approved automatically.
3. Subsequent registrations return `pending_approval`; approve them in **Admin → Users**.
4. Go to **Connections → Add connection**:
   - Cloud (recommended): Provider `NVIDIA NIM` (base URL
     `https://integrate.api.nvidia.com/v1`), paste your NVIDIA API key.
   - Local and optional: choose `Ollama (local)` only if you already run Ollama with models.
5. Press **Test connection**. A green result means the endpoint really answered with a
   real completion, not merely that it listed models.
6. Open **Discover models**. A newly discovered model is marked **unverified**; discovery
   alone never marks a model as working.
7. Press **Verify availability**. Each model receives a real completion:
   - **available** — a real reply was returned and the model appears in Chat.
   - **unverified** — the check was inconclusive (timeout, rate limit or empty reply).
   - **unavailable** — the provider definitively rejected the model; it stays listed for
     reference but is hidden from Chat.
   Use the filter buttons to show only available models.
8. Return to Chat, pick a model in the picker, and send a message.

NVIDIA's API exposes no price or free-tier metadata. “Available” is therefore proof that
your key can complete a request with that model, not a claim about billing. Some listed
models are account-restricted, embedding-only, or temporarily overloaded.

## 5. Ollama notes (optional)

SARA never installs Ollama, starts it, pulls models, or creates an Ollama connection on its
own. This section applies only if you already run Ollama and want to use those models.

When the backend runs in Docker on Windows/macOS, `localhost` is the container, not the
host. In the connection's Base URL use `http://host.docker.internal:11434`. On Linux, use
the Docker bridge address or add an explicit host-gateway mapping. Discovery asks the
running instance for its existing models; it does not download any.

## 6. Recovering legacy data

The surviving SQLite database can be inspected or imported without modification:

```bash
python scripts/import_sqlite.py --source backend/sara_ai.db --dry-run
python scripts/import_sqlite.py \
  --source backend/sara_ai.db \
  --target postgresql+asyncpg://sara_user:PASSWORD@127.0.0.1:5432/sara_ai
```

Users, conversations and messages are copied. Provider credentials cannot be decrypted
(the original key was lost), so re-enter those API keys in the UI. Refresh tokens are
intentionally not imported. Existing primary keys are skipped, so the import is retryable.
