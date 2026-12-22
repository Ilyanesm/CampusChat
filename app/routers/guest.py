import json
from collections.abc import Iterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..bot.local_ai import OllamaError
from ..schemas import BotStatus, GuestQuestion, GuestReply

router = APIRouter(prefix="/api", tags=["Гостевой чат"])


@router.get("/ai/status", summary="Проверить режим бота")
async def status(request: Request) -> BotStatus:
    data = await run_in_threadpool(request.app.state.assistant.status)
    return BotStatus(**data)


@router.post(
    "/chat",
    summary="Задать вопрос без аккаунта",
    response_model=GuestReply,
    response_model_exclude_none=True,
)
async def guest_message(payload: GuestQuestion, request: Request) -> GuestReply | StreamingResponse:
    """При Accept: application/x-ndjson ответ поступает по частям."""
    assistant = request.app.state.assistant
    history = [item.model_dump() for item in payload.history]
    if "application/x-ndjson" not in request.headers.get("accept", ""):
        result = await run_in_threadpool(assistant.reply, payload.message, history)
        return GuestReply(**result)

    def stream() -> Iterator[str]:
        try:
            for event in assistant.events(payload.message, history):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except OllamaError as exc:
            # HTTP-заголовки уже отправлены. Ошибка завершает поток без записи в историю.
            yield json.dumps({"error": str(exc)}, ensure_ascii=False) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")
