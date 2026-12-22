"""Проверки на временной SQLite с настоящими миграциями Alembic."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient


def test_migrations_match_models(migration_config: Config) -> None:
    command.upgrade(migration_config, "head")
    command.check(migration_config)


def test_mode_rollback_preserves_messages(
    client: TestClient,
    auth_headers: dict[str, str],
    session_id: str,
    migration_config: Config,
    tmp_path: Path,
) -> None:
    result = client.post(
        "/chat/message",
        headers=auth_headers,
        json={"session_id": session_id, "text": "Расписание"},
    )
    assert result.status_code == 200
    path = f"/chat/history/{session_id}"
    before = client.get(path, headers=auth_headers).json()
    assert len(before["messages"]) == 2

    command.downgrade(migration_config, "deb3a2ad53d0")
    with closing(sqlite3.connect(tmp_path / "test.db")) as db:
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []

    command.upgrade(migration_config, "head")
    assert client.get(path, headers=auth_headers).json() == before


@pytest.mark.parametrize(
    ("revision", "old_id"),
    [
        ("b1d9e2c88203", "20261203_0001"),
        ("deb3a2ad53d0", "20261214_0002"),
        ("3b80e713073c", "20261214_0003"),
    ],
)
def test_upgrade_from_old_version(
    migration_config: Config, tmp_path: Path, revision: str, old_id: str
) -> None:
    command.upgrade(migration_config, revision)
    with closing(sqlite3.connect(tmp_path / "test.db")) as db:
        with db:
            db.execute("UPDATE alembic_version SET version_num = ?", (old_id,))
            db.execute("INSERT INTO users VALUES ('u', 'student01', 'test_hash')")
        command.upgrade(migration_config, "head")
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("3b80e713073c",)
        assert db.execute("SELECT username FROM users").fetchall() == [("student01",)]
    command.check(migration_config)
