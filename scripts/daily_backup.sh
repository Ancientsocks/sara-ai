#!/usr/bin/env bash
set -euo pipefail
PROJECT_DIR="/c/Users/sam/Downloads/ai adventure/sara_ai"
cd "$PROJECT_DIR"
export BACKUP_ROOT="$PROJECT_DIR/backups/prod"
export RETENTION_DAYS=14
mkdir -p "$BACKUP_ROOT"
bash scripts/backup.sh >> "$BACKUP_ROOT/backup.log" 2>&1