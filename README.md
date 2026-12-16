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

- Multi-user accounts with open registration (no admin approval needed), Argon2id
  hashing, JWT access tokens and rotating HttpOnly refresh cookies.
- Provider management with encrypted credentials, connectivity tests, truthful model
  discovery and per-model enable/disable.
- Persistent conversations and messages in PostgreSQL, with SSE streaming, stop,
  regenerate, edit-and-resend, delete and search.
- Authenticated file uploads (per-user), signed download URLs and size/type checks.
- Safe file agents: inspect uploads, list files, encode/decode base64, build multimodal
  payloads. No shell or arbitrary-code execution.
- Admin dashboard: users, disabling, role changes, workspace counts.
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

The first account created becomes the administrator; every later account is active
immediately with no approval step. Open **Connections → Add connection**, choose **NVIDIA NIM** (or another
hosted provider), paste your API key, run **Test connection** and **Discover models**, then
select a model in Chat. The workspace starts with zero provider connections; nothing is
seeded or contacted at startup.

## Live voice (real-time speech to speech)

**Live** in the chat header starts a real-time voice conversation on Gemini Live.
The browser streams 16 kHz PCM to the backend, the backend relays it to Google,
and 24 kHz PCM comes back and plays at once. SARA answers while the model is
still generating, and your voice interrupts her through the provider's voice
activity detection.

1. Get a free key at <https://aistudio.google.com/apikey>.
2. Either add it in **Connections → Add connection → Google Gemini**, or set
   `GEMINI_API_KEY` in `backend/.env`.
3. Optional settings in `backend/.env`:

```bash
LIVE_VOICE_ENABLED=true
LIVE_VOICE_MODEL=gemini-3.8-live
LIVE_VOICE_FALLBACK_MODELS=gemini-3.8-live-extended-thinking
LIVE_VOICE_NAME=Aoede          # female prebuilt voice
LIVE_VOICE_LANGUAGE=en-US
LIVE_VOICE_MAX_MINUTES=15
```

The key stays on the server. The browser gets a one-time ticket, never the key.
Use Chrome or Edge, allow the microphone, and use headphones if SARA interrupts
herself: speaker echo can look like your voice. The older **Voice** button still
uses the browser's Web Speech API and needs no key.

### Free tier and privacy

- **Cost:** Gemini 3.8 Live shows "Free of charge" for input and output on the
  free tier. SARA never switches to a paid API by itself. When the free quota
  runs out, the session shows a rate-limit message and stops.
- **Limits:** Google does not publish per-model free limits. Open
  <https://aistudio.google.com/rate-limit> to see the RPM, TPM and RPD of your
  own project. Daily quotas reset at midnight Pacific time.
- **Data use:** on the free tier Google says your requests are "used to improve
  our products". The paid tier is not. Do not speak private data in a free-tier
  session if that matters to you.
- **Model lifetime:** `gemini-3.8-live` and `gemini-3.8-live-extended-thinking`
  are GA. `gemini-live-2.5-flash-native-audio` retires on 13 December 2026.
- **Region:** the Gemini API is not available in every country. Check the
  available-regions page for your Google account.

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

## Public multi-user platform

SARA AI is now a public, multi-user app. Each user signs in with their own Google
account (or email and password), gets a private workspace, and connects their own
AI provider keys.

> **Local development/testing phase:** email + password sign-in only. The Google
> button is hidden by default (`GOOGLE_SIGNIN_ENABLED=false`). The Google OAuth
> code stays in the project; set `GOOGLE_SIGNIN_ENABLED=true` and fill in the
> Google credentials below to show the button again. No Google Client ID or
> Client Secret is needed while the switch is false.

### Google sign-in setup

1. In Google Cloud Console, create (or pick) a project.
2. Open **APIs & Services → OAuth consent screen**. Choose **External**, fill in the
   app name, support email and developer email, and publish the app when ready.
   Add the scope `openid`, `email`, `profile`.
3. Open **APIs & Services → Credentials → Create credentials → OAuth client ID →
   Web application**.
4. Add an **Authorised redirect URI**: `https://<your-domain>/auth/google/callback`
   (for local development: `http://127.0.0.1:8000/auth/google/callback`).
5. Set these backend environment variables:
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `PUBLIC_BASE_URL` (the public URL of the backend, or the single Render service)
   - `FRONTEND_URL` (the React app origin; same as `PUBLIC_BASE_URL` when the backend
     serves the built frontend)
   - `CORS_ORIGINS` must contain `FRONTEND_URL`

The server verifies every Google ID token: RS256 signature against Google's JWKS,
issuer, audience, expiry, the one-time state, the nonce, and `email_verified`. A
fake or unverified Gmail address is rejected. Google-only accounts have no usable
password until they set one.

### Production environment variables

```
ENVIRONMENT=production
SECRET_KEY=<long random value>
DATABASE_URL=<PostgreSQL URL>
GOOGLE_CLIENT_ID=<from Google Cloud Console>
GOOGLE_CLIENT_SECRET=<from Google Cloud Console>
PUBLIC_BASE_URL=https://<your-domain>
FRONTEND_URL=https://<your-domain>
CORS_ORIGINS=https://<your-domain>
COOKIE_SECURE=true
PROVIDER_CREDENTIAL_ENCRYPTION_KEY=<Fernet key or long passphrase>
UPLOAD_DIR=/uploads
MAX_UPLOAD_SIZE_MB=25
RATE_LIMIT_ENABLED=true
ALLOW_LOCAL_PROVIDERS=false
```

- Registration is public: new accounts can sign in at once. No approval step exists.
- Local/private-network providers (Ollama on the server host) are refused in
  production unless `ALLOW_LOCAL_PROVIDERS=true`. Users connect hosted providers
  with their own keys.
- Each provider connection belongs to one user. Keys are encrypted at rest and
  never returned in an API response or written to logs.
- Uploaded files are private. A download needs a valid signed link, a signed-in
  session and file ownership. The frontend downloads files with the bearer token.
- Run `alembic upgrade head` before starting the backend. Migration
  `0005_public_platform` adds Google identity fields, per-user providers and OAuth
  state, and assigns existing connections to the first administrator.
- Google-only accounts can add a password later in **Settings → Password → Set a
  password**. This needs the signed-in session, rotates every refresh token and
  requires the browser origin to be allowed. Password accounts linked to Google
  have their old password disabled, because sign-up never proved email ownership.
- The Google sign-in flow is bound to the starting browser with a short-lived
  `sara_oauth_state` cookie (login-CSRF protection). After Google sign-in,
  users land on the frontend route `/oauth/callback`; the backend Google
  redirect URI stays `/auth/google/callback`.

### Render deployment checklist

The local project contains `docker/Dockerfile.render`: one container that builds
 the React app, serves it from FastAPI (`FRONTEND_DIST=/app/static`) and runs
`alembic upgrade head` before uvicorn on `$PORT`. Settings to set in Render:

| Setting | Value |
|---|---|
| Build | Docker, Dockerfile path `docker/Dockerfile.render`, context `.` |
| Health check path | `/healthz` |
| `ENVIRONMENT` | `production` |
| `SECRET_KEY` | long random value |
| `DATABASE_URL` | Render PostgreSQL / Neon URL (never SQLite) |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | from Google Cloud Console |
| `PUBLIC_BASE_URL` | `https://<service>.onrender.com` |
| `FRONTEND_URL` | same as `PUBLIC_BASE_URL` |
| `CORS_ORIGINS` | same as `PUBLIC_BASE_URL` (needed for origin checks) |
| `COOKIE_SECURE` | `true` |
| `PROVIDER_CREDENTIAL_ENCRYPTION_KEY` | Fernet key or long passphrase |
| `ALLOW_LOCAL_PROVIDERS` | `false` |
| `UPLOAD_DIR` | `/uploads` |
| `GEMINI_API_KEY`, `LIVE_VOICE_*` | optional; users can also add their own Google key |

Google Cloud Console must list `https://<service>.onrender.com/auth/google/callback`
 as an authorised redirect URI for the OAuth client.

- **File persistence:** mount a Render persistent disk at `/uploads`. Without
  it, uploaded files are lost on every deploy or restart.
- **Database backups:** enable Render PostgreSQL backups, or schedule
  `pg_dump` yourself. Do not rely on the local SQLite file.
- **Rate limits:** the limiter is in-process. It works for one instance. Several
  instances need a shared limiter or sticky sessions.
- **HTTPS:** Render terminates TLS and sends `X-Forwarded-Proto: https`; the
  start command already passes `--proxy-headers`. Refresh cookies are `Secure`
  and `SameSite=Lax`.
- Run `alembic upgrade head` once against the production database (the container
  does this on start) and keep the encryption key stable. Changing `SECRET_KEY`
  or `PROVIDER_CREDENTIAL_ENCRYPTION_KEY` logs everyone out and makes stored
  provider keys unreadable.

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
