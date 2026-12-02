# Troubleshooting

## The UI says it cannot reach the backend

- Development: confirm uvicorn is on `127.0.0.1:8000`; Vite proxies `/api`, `/auth` and
  `/uploads` there.
- Docker: `docker compose --env-file .env.production ps` and
  `curl -fsS http://127.0.0.1/healthz`. If Caddy returns 502, inspect
  `docker compose logs backend`.

## `/readyz` returns 503

The backend cannot query PostgreSQL. Check `docker compose logs db`; the usual cause is a
password mismatch between `POSTGRES_PASSWORD` and `PROD_DATABASE_URL`, or a database volume
created with different credentials. Fix the env values before removing any volume.

## Migrations did not run

The backend image runs `alembic upgrade head` on start. Confirm in
`docker compose logs backend`, and run it manually if needed:

```bash
docker compose --env-file .env.production exec backend alembic current
docker compose --env-file .env.production exec backend alembic upgrade head
```

## No models in the picker

1. Connections → select the provider → **Test connection**.
2. If it succeeds, **Discover models**.
3. Confirm the provider and the individual models are enabled. `/api/models` only includes
   enabled models from enabled providers.

## Ollama unreachable from Docker

`localhost` inside the container is the container. On Docker Desktop use
`http://host.docker.internal:11434`. On Linux use the bridge gateway or
`extra_hosts: ["host.docker.internal:host-gateway"]`. Verify from the host with
`curl http://127.0.0.1:11434/api/tags`.

## Sign-in works but refresh fails with 403

The request `Origin` is not in `CORS_ORIGINS`. Set `PROD_CORS_ORIGINS` to the exact origin
(scheme, host and port) and restart. For Tailscale this is the `https://…ts.net` URL.

## Cookies are not persisted

Production cookies are `Secure`. Use HTTPS (Tailscale or a domain). Plain `http://` on a
non-loopback address will not store the refresh cookie.

## Uploads return 413

The file exceeds `MAX_UPLOAD_SIZE_MB` (default 25). Raise it in `.env.production` and
restart the backend; also consider the reverse proxy's request-body limits.

## A download link returns 403

Signed URLs expire (24 hours by default). Reload the Files page to obtain a fresh link.

## Streaming stalls behind a proxy

Caddy is configured with `flush_interval -1` for `/api/*`. If another proxy is added, disable
response buffering for `/api/chat/stream`. The backend also sends `X-Accel-Buffering: no`.

## Frontend build fails

```bash
cd frontend
rm -rf node_modules package-lock.json
npm install
npm run build
```

The build runs `tsc --noEmit` first; fix type errors rather than skipping the check. If
esbuild's postinstall was skipped by a package-script policy, run
`npm rebuild esbuild`.

## Tests fail with `MissingGreenlet`

A relationship was lazily loaded during response serialisation. Load it explicitly with
`selectinload` in the query (see `api/v1/routes/conversations.py`). Do not disable async
checks.

## Backup fails immediately

`scripts/backup.sh` requires:

- the stack to be running (`docker compose exec` is used);
- `.backup_encryption_key` to exist (`openssl rand -base64 48 > .backup_encryption_key`);
- a valid `.env.production` (or no `--env-file` arguments are used).

Read `backups/prod/backup.log`; the script exits non-zero on any failure.
