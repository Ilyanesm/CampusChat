from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from ..db import Database
from ..models import User
from ..schemas import Credentials, ErrorResponse, TokenResponse, UserRead
from ..security import (
    AppSettings,
    create_access_token,
    dummy_password_hash,
    password_hasher,
    unauthorized,
)

router = APIRouter(prefix="/auth", tags=["Аккаунт"])


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="Зарегистрировать пользователя",
    responses={409: {"model": ErrorResponse, "description": "Логин уже занят."}},
)
async def register(payload: Credentials, db: Database) -> UserRead:
    password_hash = await run_in_threadpool(password_hasher.hash, payload.password)
    user = User(username=payload.username, password_hash=password_hash)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        if await db.scalar(select(User.id).where(User.username == payload.username)):
            raise HTTPException(409, "Этот логин уже занят.") from error
        raise
    return UserRead.model_validate(user)


@router.post(
    "/login",
    summary="Войти и получить JWT",
    responses={401: {"model": ErrorResponse, "description": "Неверные учётные данные."}},
)
async def login(payload: Credentials, db: Database, settings: AppSettings) -> TokenResponse:
    user = await db.scalar(select(User).where(User.username == payload.username))
    stored_hash = user.password_hash if user else dummy_password_hash
    password_matches = await run_in_threadpool(
        password_hasher.verify, payload.password, stored_hash
    )
    if user is None or not password_matches:
        raise unauthorized("Неверный логин или пароль.")

    return TokenResponse(
        access_token=create_access_token(user.id, settings),
        expires_in=settings.access_token_minutes * 60,
        user=UserRead.model_validate(user),
    )
