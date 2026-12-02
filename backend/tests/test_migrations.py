"""Alembic migration round-trip."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _run_alembic(database_url: str, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    env["SECRET_KEY"] = "migration-test-secret"
    env["ENVIRONMENT"] = "test"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )


def test_upgrade_creates_schema_and_downgrade_removes_it(tmp_path: Path):
    database = tmp_path / "migration.db"
    url = f"sqlite+aiosqlite:///{database.as_posix()}"

    upgrade = _run_alembic(url, "upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stderr

    connection = sqlite3.connect(database)
    tables = {
        row[0]
        for row in connection.execute("select name from sqlite_master where type='table'")
    }
    connection.close()
    assert {
        "users",
        "refresh_tokens",
        "providers",
        "provider_models",
        "conversations",
        "messages",
        "files",
        "agents",
        "audit_events",
        "alembic_version",
    } <= tables

    downgrade = _run_alembic(url, "downgrade", "base")
    assert downgrade.returncode == 0, downgrade.stderr

    connection = sqlite3.connect(database)
    tables = {
        row[0]
        for row in connection.execute("select name from sqlite_master where type='table'")
    }
    connection.close()
    assert "users" not in tables
