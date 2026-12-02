# Security

## Implemented controls

### Authentication

- Argon2id password hashing (`passlib` + `argon2-cffi`); passwords are never logged or
  returned.
- Short-lived JWT access tokens (`ACCESS_TOKEN_EXPIRE_MINUTES`, default 30) with `sub`,
  `type`, `iat`, `exp` and `jti`; algorithm and secret come from the environment.
- Opaque refresh tokens (48 random bytes) stored only as SHA-256 hashes, rotated on every
  refresh; logout and password change revoke all sessions.
- Refresh cookie is `HttpOnly`, `SameSite=Lax`, scoped to `/auth`, and `Secure` in
  production or behind HTTPS.
- Refresh and logout require an allowed `Origin` when one is sent (CSRF defence alongside
  SameSite).
- Rate limits on signup, login, refresh, chat and password change (active in production;
  in-process sliding window).
- First account becomes admin; later accounts are created unapproved and cannot obtain a
  token until an administrator approves them. Disabled/unapproved accounts are rejected on
  every authenticated request.

### Authorization

- Every conversation, message, file and agent query is scoped to the authenticated user
  (admins additionally see workspace-wide files/agents in the documented places).
- Stream preparation verifies conversation ownership and that the selected model belongs to
  an **enabled** provider.
- Provider management, model discovery/toggles, user administration and all `/api/admin/*`
  routes require an administrator.
- Admin routes refuse self-demotion and self-disable.

### Secrets

- Provider API keys are encrypted at rest with Fernet using a dedicated key
  (`PROVIDER_CREDENTIAL_ENCRYPTION_KEY`, derived from `SECRET_KEY` only as a development
  fallback).
- Responses expose only `api_key_set` and a masked preview (`••••1234`).
- `.env*`, the legacy/development databases, uploads, backups and recovery snapshots are
  excluded from Git and Docker build contexts.
- Logs record method, path, status and duration; never bodies, headers or credentials.

### Files

- Uploads are written under a fixed directory with generated UUID names and sanitised
  display names; path traversal is rejected when resolving downloads.
- Size limit (`MAX_UPLOAD_SIZE_MB`, default 25) and empty-file rejection.
- No static directory mount. Downloads require a short-lived HMAC-signed URL issued by the
  API; tampered or expired tokens return 403.
- Per-user ownership for listing and deletion.

### Infrastructure

- Only Caddy publishes ports; PostgreSQL, Redis-free backend and nginx are internal.
- Backend container runs as UID 10001 (`sara`) with `no-new-privileges`.
- Caddy sets `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy`; nginx adds
  the same plus immutable asset caching and `no-store` on `index.html`.
- Production startup refuses the built-in development `SECRET_KEY`.

### Agents

- The only agent role (`file`) exposes an allow-list of read/base64 operations against the
  user's own uploads. There is no shell, filesystem write or arbitrary code execution.

## Threat model and limitations

SARA is designed for a private home server with fewer than 20 trusted users.

- **Access token storage:** the SPA keeps the access token in `localStorage` and the refresh
  token in an HttpOnly cookie. A cross-site scripting flaw could read the access token.
  React escapes rendered content and Markdown links open with `rel="noreferrer noopener"`,
  but there is no CSP header yet. Add a strict CSP at Caddy/nginx for higher assurance.
- **Refresh-token reuse:** rotation is implemented, but token families are not tracked; a
  stolen refresh token that is used first can still rotate. Sessions can be revoked by
  logout-all/password change.
- **Rate limiting** is per process. It is effective for a single backend container; a
  multi-replica deployment would need a shared store.
- **Provider credentials** are workspace-wide (administrators manage them), not per user.
- **File download URLs** are bearer capabilities for their TTL (24 h default). Anyone with
  the URL can fetch the file until it expires; do not paste them publicly.
- **Audit logging** covers administrative user changes and provider create/update/delete/
  discovery, not every read.
- **No email verification or password reset by email.** Administrators create accounts or
  approve registrations; password changes require the current password.
- **TLS** is delegated to Tailscale Serve or Caddy with a real domain. Plain HTTP on port 80
  is for loopback/LAN testing only; the session cookie is not `Secure` in that mode.

## Reporting and hardening checklist

1. Use long random values for `SECRET_KEY`, the credential-encryption key and the database
   password; keep them out of Git and chat.
2. Terminate TLS with Tailscale or Caddy + domain; set `PROD_CORS_ORIGINS` to the exact
   HTTPS origin.
3. Restrict host firewall access to 80/443 (Tailscale-only where possible).
4. Back up `.env.production` and the credential key separately and securely.
5. Review `docker compose ps` and backend logs after upgrades; keep images updated.
6. Treat the recovery snapshot and legacy SQLite database as sensitive and remove them once
   migration is confirmed.
