# Backup and restore

## What a backup contains

`scripts/backup.sh` creates `backups/prod/<UTC timestamp>/` with:

| File | Contents |
|---|---|
| `database.dump` | PostgreSQL custom-format dump (`pg_dump --format=custom`) |
| `uploads.tar.gz` | the `/uploads` volume |
| `secrets.tar.gz.enc` | `.env.production`, AES-256 encrypted with the backup key |
| `manifest.sha256` | checksums for every artefact |
| `README.txt` | timestamp, database name and restore pointer |

Retention is 14 days by default (`RETENTION_DAYS`). Existing backups are never overwritten:
each run gets a new timestamp directory.

## One-time: create the encryption key

The key is deliberately **not** stored in the backup or in Git.

```bash
cd sara_ai
openssl rand -base64 48 > .backup_encryption_key
chmod 600 .backup_encryption_key
```

Store a copy somewhere safe and separate (password manager, offline media). Without it,
`secrets.tar.gz.enc` cannot be restored. All other backup parts remain usable.

## Run a backup manually

The stack must be running (the script uses `docker compose exec`).

```bash
cd sara_ai
BACKUP_ROOT=backups/prod bash scripts/backup.sh
```

The script exits non-zero on any failure and writes output to the caller's log. The daily
wrapper appends to `backups/prod/backup.log`:

```bash
bash scripts/daily_backup.sh
```

## Schedule

A Windows Task Scheduler task named `SARA-AI-Daily-Backup` runs daily at 02:00 with
interactive logon (required for Docker Desktop). Check or re-register it:

```powershell
schtasks /Query /TN SARA-AI-Daily-Backup
# Elevated PowerShell, from sara_ai:
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install_backup_task.ps1
```

Because it requires the interactive session, the machine must be logged in and Docker
Desktop running at 02:00. Confirm the next morning:

```bash
tail -40 backups/prod/backup.log
ls -1 backups/prod
```

## Restore

> Restoring replaces the current database and uploads. Take a fresh backup first.

```bash
cd sara_ai
bash scripts/restore.sh backups/prod/20261202_020000 --dry-run   # inspect commands
bash scripts/restore.sh backups/prod/20261202_020000             # execute
```

The script verifies `manifest.sha256`, runs `pg_restore --clean --if-exists`, extracts
uploads into `/`, and decrypts `.env.production` if present. Restart afterwards:

```bash
docker compose --env-file .env.production up -d
```

## Restore drill (recommended quarterly)

1. Run a backup.
2. Record row counts: `docker compose exec -T db psql -U sara_user -d sara_ai -c "select count(*) from users;"`.
3. Restore into a disposable Compose project or a separate database, not production.
4. Verify counts, sign in, and open a conversation and a file.
5. Delete the disposable environment.

## Offsite copies

Copy completed timestamp directories to another disk or encrypted cloud storage. Include
`.backup_encryption_key` only in a separately protected location. Never upload unencrypted
`secrets.tar.gz.enc` alongside its key.
