#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <backup_dir> [--dry-run]" >&2
    exit 2
fi

backup_dir="$1"
dry_run="${2:-}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
if [[ -f ".env.production" ]]; then
    COMPOSE_ENV_ARGS=(--env-file .env.production)
else
    COMPOSE_ENV_ARGS=()
fi
POSTGRES_DB="${POSTGRES_DB:-sara_ai}"
POSTGRES_USER="${POSTGRES_USER:-sara_user}"
KEY_FILE="${BACKUP_ENCRYPTION_KEY_FILE:-.backup_encryption_key}"

if [[ ! -d "$backup_dir" ]]; then
    echo "ERROR: backup directory not found: $backup_dir" >&2
    exit 1
fi

run() {
    if [[ "$dry_run" == "--dry-run" ]]; then
        printf 'DRY-RUN: %s\n' "$*"
    else
        "$@"
    fi
}

echo "Verifying checksums"
if [[ "$dry_run" != "--dry-run" ]]; then
    (cd "$backup_dir" && sha256sum -c manifest.sha256)
fi

echo "Restoring PostgreSQL from $backup_dir/database.dump"
run docker compose "${COMPOSE_ENV_ARGS[@]}" -f "$COMPOSE_FILE" exec -T db \
    pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists \
    < "$backup_dir/database.dump"

echo "Restoring uploads from $backup_dir/uploads.tar.gz"
run docker compose "${COMPOSE_ENV_ARGS[@]}" -f "$COMPOSE_FILE" exec -T backend \
    tar -xzf - -C // \
    < "$backup_dir/uploads.tar.gz"

if [[ -f "$backup_dir/secrets.tar.gz.enc" ]]; then
    if [[ ! -f "$KEY_FILE" ]]; then
        echo "ERROR: encrypted secrets present but key file '$KEY_FILE' is missing." >&2
        exit 1
    fi
    echo "Restoring encrypted secrets"
    if [[ "$dry_run" == "--dry-run" ]]; then
        echo "DRY-RUN: openssl dec + tar extract .env.production"
    else
        openssl enc -d -aes-256-cbc -pbkdf2 \
            -in "$backup_dir/secrets.tar.gz.enc" \
            -pass "file:$KEY_FILE" \
        | tar -xzf -
    fi
fi

echo "Restore complete."