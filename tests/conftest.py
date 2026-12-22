from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.bot.assistant import Assistant
from app.config import Settings
from app.main import create_app

PROJECT_DIR = Path(__file__).resolve().parents[1]
TEST_PASSWORD = "Example-test-password"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}",
        jwt_secret="only-for-isolated-tests-a-32-byte-test-key",
    )


@pytest.fixture
def migration_config(settings: Settings) -> Config:
    config = Config(str(PROJECT_DIR / "alembic.ini"))
    config.attributes["database_url"] = settings.database_url
    config.attributes["configure_logging"] = False
    return config


@pytest.fixture
def client(settings: Settings, migration_config: Config) -> Iterator[TestClient]:
    command.upgrade(migration_config, "head")
    with TestClient(create_app(settings, Assistant(templates_only=True))) as test_client:
        yield test_client


def register_and_login(client: TestClient, username: str) -> dict[str, str]:
    credentials = {"username": username, "password": TEST_PASSWORD}
    assert client.post("/auth/register", json=credentials).status_code == 201
    response = client.post("/auth/login", json=credentials)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def auth_headers(client: TestClient) -> dict[str, str]:
    return register_and_login(client, "student01")


@pytest.fixture
def session_id(client: TestClient, auth_headers: dict[str, str]) -> str:
    response = client.post("/chat/session", headers=auth_headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]
