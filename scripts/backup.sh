#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
if [[ -f ".env.production" ]]; then
    COMPOSE_ENV_ARGS=(--env-file .env.production)
else
    COMPOSE_ENV_ARGS=()
fi
BACKUP_ROOT="${BACKUP_ROOT:-backups/prod}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
POSTGRES_DB="${POSTGRES_DB:-sara_ai}"
POSTGRES_USER="${POSTGRES_USER:-sara_user}"
KEY_FILE="${BACKUP_ENCRYPTION_KEY_FILE:-.backup_encryption_key}"

if [[ ! -f "$KEY_FILE" ]]; then
    echo "ERROR: backup encryption key file '$KEY_FILE' not found." >&2
    echo "Create it with: openssl rand -base64 48 > $KEY_FILE && chmod 600 $KEY_FILE" >&2
    exit 1
fi

timestamp="$(date -u +%Y%m%d_%H%M%S)"
backup_dir="$BACKUP_ROOT/$timestamp"
mkdir -p "$backup_dir"

echo "Backing up PostgreSQL to $backup_dir/database.dump"
docker compose "${COMPOSE_ENV_ARGS[@]}" -f "$COMPOSE_FILE" exec -T db \
    pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges \
    > "$backup_dir/database.dump"

echo "Backing up uploads to $backup_dir/uploads.tar.gz"
docker compose "${COMPOSE_ENV_ARGS[@]}" -f "$COMPOSE_FILE" exec -T backend \
    tar -czf - -C // uploads \
    > "$backup_dir/uploads.tar.gz"

if [[ -f ".env.production" ]]; then
    echo "Backing up encrypted secrets to $backup_dir/secrets.tar.gz.enc"
    tar -czf - .env.production \
        | openssl enc -aes-256-cbc -pbkdf2 -salt \
            -pass "file:$KEY_FILE" \
            -out "$backup_dir/secrets.tar.gz.enc"
else
    echo "WARNING: .env.production not found; skipping secrets backup." >&2
fi

(
    cd "$backup_dir"
    sha256sum database.dump uploads.tar.gz > manifest.sha256
    if [[ -f secrets.tar.gz.enc ]]; then
        sha256sum secrets.tar.gz.enc >> manifest.sha256
    fi
)

cat > "$backup_dir/README.txt" <<EOF
SARA AI production backup
Created: $timestamp (UTC)
Database: $POSTGRES_DB
Contents:
  - database.dump        PostgreSQL custom-format dump
  - uploads.tar.gz       /uploads volume
  - secrets.tar.gz.enc   Encrypted .env.production (optional)
  - manifest.sha256      SHA-256 checksums
Restore with: scripts/restore.sh $backup_dir
EOF

# Retention: remove backup directories older than RETENTION_DAYS days.
find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION_DAYS" -exec rm -rf {} +

echo "Backup complete: $backup_dir"