"""Import users, conversations and messages from the legacy SQLite database.

The source database is opened read-only. Provider credentials are NOT imported
because their encryption key was not recovered; re-enter those keys in the UI.
Refresh tokens are intentionally discarded.

Usage (from the repository root, with the backend dependencies installed):

    python scripts/import_sqlite.py \
        --source backend/sara_ai.db \
        --target postgresql+asyncpg://sara_user:...@localhost:5432/sara_ai

The target is created/updated in place. Existing rows with the same primary
keys are skipped, so the import can be retried safely.
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from core.database import Base  # noqa: E402
from models import Conversation, Message, User  # noqa: E402


def read_source(path: Path) -> dict:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type='table'"
            ).fetchall()
        }
        data = {"users": [], "conversations": [], "messages": []}
        for table in data:
            if table in tables:
                data[table] = [dict(row) for row in connection.execute(f"select * from {table}")]
        return data
    finally:
        connection.close()


def parse_dt(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


async def import_data(source: dict, target_url: str) -> None:
    engine = create_async_engine(target_url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    Session = async_sessionmaker(engine, expire_on_commit=False)
    imported = {"users": 0, "conversations": 0, "messages": 0}
    skipped = {"users": 0, "conversations": 0, "messages": 0}

    async with Session() as session:
        for row in source["users"]:
            existing = await session.get(User, row["id"])
            if existing:
                skipped["users"] += 1
                continue
            session.add(
                User(
                    id=row["id"],
                    email=row["email"],
                    email_lower=row.get("email_lower") or row["email"].lower(),
                    hashed_password=row["hashed_password"],
                    is_active=bool(row.get("is_active", True)),
                    is_disabled=bool(row.get("is_disabled", False)),
                    is_admin=bool(row.get("is_admin", False)),
                    is_approved=bool(row.get("is_approved", True)),
                    created_at=parse_dt(row.get("created_at")) or datetime.utcnow(),
                    updated_at=parse_dt(row.get("updated_at")) or datetime.utcnow(),
                )
            )
            imported["users"] += 1
        await session.flush()

        for row in source["conversations"]:
            existing = await session.get(Conversation, row["id"])
            if existing:
                skipped["conversations"] += 1
                continue
            session.add(
                Conversation(
                    id=row["id"],
                    user_id=row["user_id"],
                    title=row.get("title") or "New chat",
                    provider=row.get("provider"),
                    model=row.get("model"),
                    meta={},
                    last_message_at=parse_dt(row.get("last_message_at")),
                    created_at=parse_dt(row.get("created_at")) or datetime.utcnow(),
                    updated_at=parse_dt(row.get("updated_at")) or datetime.utcnow(),
                )
            )
            imported["conversations"] += 1
        await session.flush()

        for row in source["messages"]:
            existing = await session.get(Message, row["id"])
            if existing:
                skipped["messages"] += 1
                continue
            session.add(
                Message(
                    id=row["id"],
                    conversation_id=row["conversation_id"],
                    role=row["role"],
                    content=row.get("content") or "",
                    status=row.get("status") or "complete",
                    provider=row.get("provider"),
                    model=row.get("model"),
                    usage={},
                    finish_reason=row.get("finish_reason"),
                    error=row.get("error"),
                    latency_ms=row.get("latency_ms"),
                    meta={},
                    client_id=row.get("client_id"),
                    created_at=parse_dt(row.get("created_at")) or datetime.utcnow(),
                    updated_at=parse_dt(row.get("updated_at")) or datetime.utcnow(),
                )
            )
            imported["messages"] += 1

        await session.commit()

    await engine.dispose()
    print("Import complete.")
    for key in imported:
        print(f"  {key}: imported={imported[key]} skipped={skipped[key]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="backend/sara_ai.db")
    parser.add_argument("--target", required=True, help="SQLAlchemy async database URL")
    parser.add_argument("--dry-run", action="store_true", help="Read the source and report counts only")
    args = parser.parse_args()

    source_path = Path(args.source)
    if not source_path.exists():
        raise SystemExit(f"Source database not found: {source_path}")

    data = read_source(source_path)
    print(
        "Source counts: users=%d conversations=%d messages=%d"
        % (len(data["users"]), len(data["conversations"]), len(data["messages"]))
    )
    if args.dry_run:
        return
    asyncio.run(import_data(data, args.target))


if __name__ == "__main__":
    main()
