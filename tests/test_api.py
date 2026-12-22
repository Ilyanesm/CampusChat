import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import jwt
import pytest
from conftest import TEST_PASSWORD, register_and_login
from fastapi.testclient import TestClient

from app.bot.templates import DEFAULT_ANSWER
from app.config import Settings
from app.security import ISSUER


def test_registration_hashes_password_and_rejects_duplicate(
    client: TestClient, tmp_path: Path
) -> None:
    credentials = {"username": " Student01 ", "password": TEST_PASSWORD}
    registered = client.post("/auth/register", json=credentials)
    assert registered.status_code == 201
    assert registered.json().keys() == {"id", "username"}
    assert registered.json()["username"] == "student01"
    with closing(sqlite3.connect(tmp_path / "test.db")) as connection:
        (password_hash,) = connection.execute(
            "SELECT password_hash FROM users WHERE username = ?", ("student01",)
        ).fetchone()
    assert password_hash.startswith("$argon2id$")
    assert TEST_PASSWORD not in password_hash
    assert client.post("/auth/register", json=credentials).status_code == 409
    assert client.post("/auth/login", json=credentials).status_code == 200
    credentials["password"] = "wrong-password"
    assert client.post("/auth/login", json=credentials).status_code == 401


def test_create_session(client: TestClient, auth_headers: dict[str, str]) -> None:
    response = client.post("/chat/session", headers=auth_headers)
    assert response.status_code == 201
    data = response.json()
    assert UUID(data["id"]).version == 4
    assert datetime.fromisoformat(data["created_at"]).tzinfo == UTC
    assert data["title"] == "Новый диалог"
    assert client.get("/chat/sessions", headers=auth_headers).json() == [data]


def test_send_message_saves_both_messages(
    client: TestClient, auth_headers: dict[str, str], session_id: str, tmp_path: Path
) -> None:
    response = client.post(
        "/chat/message",
        headers=auth_headers,
        json={"session_id": session_id, "text": "  Где заказать справку?  "},
    )
    assert response.status_code == 200
    user_message = response.json()["user_message"]
    bot_message = response.json()["bot_message"]
    assert user_message["text"] == "Где заказать справку?"
    assert "Форма для заказа справок" in bot_message["text"]
    assert bot_message["source"] == "template"
    assert bot_message["sources"]
    assert user_message["id"] < bot_message["id"]

    with closing(sqlite3.connect(tmp_path / "test.db")) as connection:
        saved = connection.execute(
            "SELECT sender, text FROM messages WHERE session_id = ? ORDER BY id",
            (UUID(session_id).hex,),
        ).fetchall()
    assert saved == [("user", user_message["text"]), ("bot", bot_message["text"])]
    sessions = client.get("/chat/sessions", headers=auth_headers).json()
    assert sessions[0]["title"] == user_message["text"]


def test_history_preserves_order_and_uses_fallback(
    client: TestClient, auth_headers: dict[str, str], session_id: str
) -> None:
    exchanges = []
    for text in ("Как прикрепить задание?", "Что такое фиолетовый космос?"):
        response = client.post(
            "/chat/message",
            headers=auth_headers,
            json={"session_id": session_id, "text": text},
        )
        assert response.status_code == 200
        exchanges.append(response.json())

    expected = []
    for exchange in exchanges:
        expected.extend([exchange["user_message"], exchange["bot_message"]])
    history = client.get(f"/chat/history/{session_id}", headers=auth_headers)
    assert history.status_code == 200
    assert history.json() == {"session_id": session_id, "messages": expected}
    assert expected[-1]["text"] == DEFAULT_ANSWER

    second_id = client.post("/chat/session", headers=auth_headers).json()["id"]
    assert client.get(f"/chat/history/{second_id}", headers=auth_headers).json() == {
        "session_id": second_id,
        "messages": [],
    }


def test_foreign_session_is_inaccessible(
    client: TestClient, auth_headers: dict[str, str], session_id: str
) -> None:
    outsider = register_and_login(client, "student02")
    assert client.get("/chat/sessions", headers=outsider).json() == []
    foreign = client.get(f"/chat/history/{session_id}", headers=outsider)
    missing = client.get(f"/chat/history/{uuid4()}", headers=outsider)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    write = client.post(
        "/chat/message", headers=outsider, json={"session_id": session_id, "text": "Привет"}
    )
    assert write.status_code == 404
    assert client.get(f"/chat/history/{session_id}", headers=auth_headers).json()["messages"] == []


@pytest.mark.parametrize("text", ["", " \n\t ", "я" * 501])
def test_invalid_message_text(
    client: TestClient, auth_headers: dict[str, str], session_id: str, text: str
) -> None:
    response = client.post(
        "/chat/message", headers=auth_headers, json={"session_id": session_id, "text": text}
    )
    assert response.status_code == 422
    assert response.json()["issues"][0]["field"] == "text"


def test_invalid_session_id(client: TestClient, auth_headers: dict[str, str]) -> None:
    history = client.get("/chat/history/invalid", headers=auth_headers)
    assert history.status_code == 422
    assert history.json()["issues"][0]["field"] == "session_id"
    message = client.post(
        "/chat/message", headers=auth_headers, json={"session_id": "invalid", "text": "Привет"}
    )
    assert message.status_code == 422
    assert message.json()["issues"][0]["field"] == "session_id"


def test_authentication_required(client: TestClient, settings: Settings) -> None:
    now = datetime.now(UTC)
    expired_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "iss": ISSUER,
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    for headers in (
        {},
        {"Authorization": "Bearer invalid"},
        {"Authorization": f"Bearer {expired_token}"},
    ):
        response = client.get("/chat/sessions", headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_pair_rolls_back_if_bot_message_cannot_be_saved(
    client: TestClient,
    auth_headers: dict[str, str],
    session_id: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with closing(sqlite3.connect(tmp_path / "test.db")) as connection, connection:
        connection.execute(
            """CREATE TRIGGER reject_bot BEFORE INSERT ON messages
               WHEN NEW.sender = 'bot' BEGIN
                   SELECT RAISE(ABORT, 'test insert failure');
               END"""
        )

    submitted = "Текст, который не должен попасть в журнал"
    response = client.post(
        "/chat/message", headers=auth_headers, json={"session_id": session_id, "text": submitted}
    )
    assert response.status_code == 500
    assert "POST /chat/message -> 500" in caplog.text
    assert submitted not in caplog.text
    assert client.get(f"/chat/history/{session_id}", headers=auth_headers).json()["messages"] == []


def test_private_history_clear(client, auth_headers, session_id):
    def send(text):
        result = client.post(
            "/chat/message", headers=auth_headers, json={"session_id": session_id, "text": text}
        )
        assert result.status_code == 200
        return result.json()["bot_message"]

    send("Где заказать справку?")
    second = send("А сколько ждать?")
    assert "14 рабочих дней" in second["text"]
    path = f"/chat/history/{session_id}"
    outsider = register_and_login(client, "outsider")
    assert client.delete(path, headers=outsider).status_code == 404
    assert client.get(path, headers=auth_headers).json()["messages"][-1] == second
    assert client.delete(path, headers=auth_headers).status_code == 200
    assert client.get(path, headers=auth_headers).json()["messages"] == []


def test_ai_without_ollama_does_not_store_a_template(client, monkeypatch, auth_headers, session_id):
    import socket

    from app.bot import local_ai
    from app.bot.assistant import Assistant

    with socket.socket() as blocked:
        blocked.bind(("127.0.0.1", 0))
        monkeypatch.setattr(local_ai, "OLLAMA_PORT", blocked.getsockname()[1])
        client.app.state.assistant = Assistant()
        assert client.get("/api/ai/status").json()["state"] == "unavailable"
        assert client.get("/chat/sessions", headers=auth_headers).json() == []
        assert client.get(f"/chat/history/{session_id}", headers=auth_headers).status_code == 404
        session_id = client.post("/chat/session", headers=auth_headers).json()["id"]
        result = client.post(
            "/chat/message",
            headers=auth_headers,
            json={"text": "Контакты учебной части", "session_id": session_id},
        )
        assert result.status_code in (502, 503, 504)
        assert "Ollama" in result.json()["detail"]
        assert (
            client.get(f"/chat/history/{session_id}", headers=auth_headers).json()["messages"] == []
        )


def test_templates_skip_ai_and_cover_old_topics(client, monkeypatch):
    def forbidden(*args):
        raise AssertionError("В ручном режиме не должно быть запросов к Ollama")

    monkeypatch.setattr("app.bot.local_ai._open_response", forbidden)
    monkeypatch.setattr("app.bot.assistant.connect", forbidden)
    client.app.state.assistant.start()
    assert client.get("/api/ai/status").json()["mode"] == "template"
    for question in ["Расписание", "Личный кабинет", "Справка", "Практика", "Контакты", "Зачёт"]:
        answer = client.post("/api/chat", json={"message": question}).json()
        assert answer["source"] == "template"
        assert answer["reply"] != DEFAULT_ANSWER
    assert (
        client.post("/api/chat", json={"message": "Придумай стих"}).json()["reply"]
        == DEFAULT_ANSWER
    )
