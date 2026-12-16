# Deployment

## What runs

| Service | Image | Exposure |
|---|---|---|
| `caddy` | caddy:2.8-alpine | host ports 80 and 443 only |
| `frontend` | built nginx image | internal :80 |
| `backend` | built Python 3.12 image | internal :8000 |
| `db` | postgres:16-alpine | internal :5432 |

Persistent volumes: `postgres_data`, `uploads_data`, `caddy_data`, `caddy_config`.

## 1. Prepare secrets

```bash
cd sara_ai
cp .env.production.example .env.production
chmod 600 .env.production
```

Generate values (do not reuse the examples):

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"     # POSTGRES_PASSWORD
python -c "import secrets; print(secrets.token_urlsafe(48))"     # PROD_SECRET_KEY
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Set:

- `POSTGRES_PASSWORD` and the same password inside `PROD_DATABASE_URL`.
- `PROD_SECRET_KEY` — a long random value. Production startup refuses the development
  default.
- `PROD_PROVIDER_CREDENTIAL_ENCRYPTION_KEY` — required; used to encrypt provider API keys.
  **Back this value up.** Without it, stored provider keys cannot be decrypted.
- `PROD_CORS_ORIGINS` — the exact browser origin (scheme + host + port), e.g.
  `https://sara-pc.tail1234.ts.net` or `http://127.0.0.1`.

Compose fails closed if `PROD_DATABASE_URL`, `PROD_SECRET_KEY`,
`PROD_PROVIDER_CREDENTIAL_ENCRYPTION_KEY`, `PROD_CORS_ORIGINS` or `POSTGRES_PASSWORD` is
missing.

## 2. Build and start

```bash
docker compose --env-file .env.production config --quiet
docker compose --env-file .env.production build
docker compose --env-file .env.production up -d
docker compose --env-file .env.production ps
```

The backend entrypoint runs `alembic upgrade head` before uvicorn. First start therefore
creates the schema automatically; no manual migration step is required.

Check readiness:

```bash
curl -fsS http://127.0.0.1/healthz
curl -fsS http://127.0.0.1/readyz
docker compose --env-file .env.production logs --tail=50 backend
```

Open `http://127.0.0.1` and create the administrator account. Later accounts are active at once.
No AI provider is created or contacted at startup: add NVIDIA NIM (or another hosted
provider) under **Connections** and run discovery. Ollama is optional.

## 3. HTTPS options

**Tailscale Serve (recommended, no domain):** keep `CADDY_SITE_ADDRESS=:80` and let
Tailscale terminate TLS. See [TAILSCALE_SETUP.md](TAILSCALE_SETUP.md).

**Public domain:** point an A/AAAA record at the host, forward 80/443, then set
`CADDY_SITE_ADDRESS=sara.example.com` and `TLS_EMAIL=you@example.com`. Caddy obtains and
renews certificates automatically. Update `PROD_CORS_ORIGINS` to the HTTPS origin and
restart Caddy and backend.

## 4. Operations

```bash
# Status and logs
docker compose --env-file .env.production ps
docker compose --env-file .env.production logs -f backend

# Restart after changing .env.production
docker compose --env-file .env.production up -d

# Update code
git pull            # if a repository exists
docker compose --env-file .env.production build
docker compose --env-file .env.production up -d

# Stop (data and volumes retained)
docker compose --env-file .env.production down

# Stop and remove volumes — DESTRUCTIVE, never without a verified backup
docker compose --env-file .env.production down -v
```

Resource limits are defined per service (backend 1 CPU / 1 GB, db 1 CPU / 1 GB). For a
home server with fewer than 20 users these are comfortable starting points.

## 5. Verification checklist

- `docker compose ps` shows backend and db healthy.
- `/healthz` and `/readyz` return 200 through Caddy.
- Signup creates the first admin; a second signup is pending until approved.
- Connections page can add, test, enable/disable, discover and remove a cloud provider
  such as NVIDIA NIM. Ollama is not required for any of these checks.
- A chat message streams tokens and survives a page reload.
- Non-admin users see only their own conversations, files and agents.
- Backups run and a restore drill passes ([BACKUP_RESTORE.md](BACKUP_RESTORE.md)).
