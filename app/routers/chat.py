from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ..db import Database
from ..models import Message, Session
from ..schemas import (
    ChatHistory,
    ErrorResponse,
    MessageCreate,
    MessageExchange,
    MessageRead,
    SessionRead,
)
from ..security import CurrentUser

router = APIRouter(
    prefix="/chat",
    tags=["Диалоги"],
    responses={401: {"model": ErrorResponse, "description": "Требуется вход в аккаунт."}},
)
session_not_found = {
    404: {"model": ErrorResponse, "description": "Диалог не найден или недоступен."}
}


async def require_owned_session(
    session_id: UUID, user_id: UUID, db: AsyncSession, mode: str
) -> None:
    owned_id = await db.scalar(
        select(Session.id).where(
            Session.id == session_id, Session.user_id == user_id, Session.mode == mode
        )
    )
    if owned_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Диалог не найден.")


@router.post("/session", status_code=status.HTTP_201_CREATED, summary="Создать новый диалог")
async def create_session(user: CurrentUser, db: Database, request: Request) -> SessionRead:
    session = Session(user_id=user.id, mode=request.app.state.assistant.mode)
    db.add(session)
    await db.commit()
    return SessionRead.model_validate(session)


@router.get("/sessions", summary="Получить список своих диалогов")
async def list_sessions(user: CurrentUser, db: Database, request: Request) -> list[SessionRead]:
    first_message = (
        select(Message.text)
        .where(Message.session_id == Session.id, Message.sender == "user")
        .order_by(Message.id)
        .limit(1)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Session, first_message)
        .where(Session.user_id == user.id, Session.mode == request.app.state.assistant.mode)
        .order_by(Session.created_at.desc(), Session.id.desc())
    )
    sessions = []
    for session, text in rows:
        item = SessionRead.model_validate(session)
        if text:
            title = " ".join(text.split())
            item.title = title if len(title) <= 56 else title[:55].rstrip() + "…"
        sessions.append(item)
    return sessions


async def recent_history(db: AsyncSession, session_id: UUID) -> list[dict[str, str]]:
    """Последние четыре пары реплик в порядке разговора."""
    recent = await db.scalars(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.id.desc())
        .limit(8)
    )
    return [
        {
            "role": "user" if message.sender == "user" else "assistant",
            "content": message.text,
        }
        for message in reversed(recent.all())
    ]


@router.post(
    "/message",
    summary="Отправить сообщение и получить ответ бота",
    responses=session_not_found,
)
async def send_message(
    payload: MessageCreate, user: CurrentUser, db: Database, request: Request
) -> MessageExchange:
    assistant = request.app.state.assistant
    await require_owned_session(payload.session_id, user.id, db, assistant.mode)
    history = await recent_history(db, payload.session_id)

    # Завершаем чтение до обращения к боту, чтобы не держать соединение с БД.
    await db.commit()
    answer = await run_in_threadpool(assistant.reply, payload.text, history)

    # Пока бот отвечал, диалог мог стать недоступен. Сохраняем обе реплики вместе.
    await require_owned_session(payload.session_id, user.id, db, assistant.mode)
    user_message = Message(session_id=payload.session_id, sender="user", text=payload.text)
    bot_message = Message(
        session_id=payload.session_id,
        sender="bot",
        text=answer["reply"],
        source=answer["source"],
        sources=answer.get("sources", []),
    )
    db.add_all([user_message, bot_message])
    await db.commit()

    return MessageExchange(
        user_message=MessageRead.model_validate(user_message),
        bot_message=MessageRead.model_validate(bot_message),
    )


@router.get("/history/{session_id}", summary="Открыть историю диалога", responses=session_not_found)
async def get_history(
    session_id: UUID, user: CurrentUser, db: Database, request: Request
) -> ChatHistory:
    await require_owned_session(session_id, user.id, db, request.app.state.assistant.mode)
    messages = await db.scalars(
        select(Message).where(Message.session_id == session_id).order_by(Message.id)
    )
    return ChatHistory(
        session_id=session_id,
        messages=[MessageRead.model_validate(message) for message in messages],
    )


@router.delete("/history/{session_id}", summary="Очистить диалог", responses=session_not_found)
async def clear_history(
    session_id: UUID, user: CurrentUser, db: Database, request: Request
) -> ChatHistory:
    await require_owned_session(session_id, user.id, db, request.app.state.assistant.mode)
    await db.execute(delete(Message).where(Message.session_id == session_id))
    await db.commit()
    return ChatHistory(session_id=session_id, messages=[])
