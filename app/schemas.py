from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


UtcTimestamp = Annotated[datetime, AfterValidator(as_utc)]
Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=3,
        max_length=32,
        pattern=r"^[A-Za-z0-9_.-]+$",
    ),
]
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
MessageText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username = Field(examples=["student01"])
    password: Password = Field(repr=False, json_schema_extra={"format": "password"})

    @field_validator("password")
    @classmethod
    def password_must_have_visible_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Пароль не может состоять только из пробелов.")
        return value


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: Username


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserRead


class SessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: UtcTimestamp
    title: str = "Новый диалог"


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: UUID
    text: MessageText = Field(examples=["Где заказать справку?"])


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: UUID
    sender: Literal["user", "bot"]
    text: str
    source: str | None = None
    sources: list[dict[str, str]] | None = None
    created_at: UtcTimestamp


class MessageExchange(BaseModel):
    user_message: MessageRead
    bot_message: MessageRead


class ChatHistory(BaseModel):
    session_id: UUID
    messages: list[MessageRead]


class ContextItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=2000)


class GuestQuestion(BaseModel):
    message: MessageText = Field(examples=["Где заказать справку?"])
    history: list[ContextItem] = Field(default_factory=list, max_length=16)


class GuestReply(BaseModel):
    reply: str
    source: Literal["model", "template"]
    sources: list[dict[str, str]] | None = None


class BotStatus(BaseModel):
    mode: Literal["ai", "template"]
    model: str | None
    enabled: bool
    state: Literal["ready", "connecting", "warming", "manual", "unavailable", "missing_model"]


class ErrorResponse(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    field: str
    message: str


class ValidationResponse(ErrorResponse):
    issues: list[ValidationIssue]
