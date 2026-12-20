import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.middleware.base import RequestResponseEndpoint

from app.local_ai import OllamaError

from .assistant import Assistant
from .config import Settings
from .db import make_engine
from .routers import auth, chat, guest
from .schemas import ErrorResponse, ValidationIssue, ValidationResponse

STATIC_DIR = Path(__file__).resolve().with_name("static")
OPENAPI_URL = "/openapi.json"
logger = logging.getLogger("campus_support")

FIELD_ERRORS = {
    "username": "Логин должен содержать от 3 до 32 латинских букв, цифр или символов . _ -",
    "password": "Введите пароль от 8 до 128 символов. Одних пробелов недостаточно.",
    "text": "Введите сообщение от 1 до 500 символов.",
    "message": "Введите сообщение от 1 до 500 символов.",
    "session_id": "Укажите корректный UUID диалога.",
}


async def handle_validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
    issues = []
    for item in error.errors():
        field = str(item["loc"][-1])
        if item["type"] == "extra_forbidden":
            message = "Поле не предусмотрено схемой запроса."
        elif item["type"] == "json_invalid":
            field, message = "body", "Тело запроса должно быть корректным JSON."
        else:
            message = FIELD_ERRORS.get(field, "Проверьте значение поля.")
        issues.append(ValidationIssue(field=field, message=message))
    content = ValidationResponse(detail="Проверьте поля запроса.", issues=issues)
    return JSONResponse(status_code=422, content=content.model_dump())


async def log_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    started_at = perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        route = getattr(request.scope.get("route"), "path", "unknown")
        logger.exception("%s %s failed", request.method, route)
        response = JSONResponse(
            status_code=500,
            content={"detail": "Внутренняя ошибка сервера. Попробуйте позже."},
        )

    if request.url.path.startswith(("/auth/", "/chat/", "/api/", "/campus/")):
        response.headers["Cache-Control"] = "no-store"
    if request.url.path.startswith("/campus/") and request.url.path.endswith(".js"):
        response.headers["Content-Type"] = "text/javascript; charset=utf-8"
    route = getattr(request.scope.get("route"), "path", request.url.path)
    level = logging.WARNING if response.status_code >= 400 else logging.INFO
    logger.log(
        level,
        "%s %s -> %d (%.1f ms)",
        request.method,
        route,
        response.status_code,
        (perf_counter() - started_at) * 1000,
    )
    return response


def create_app(settings: Settings | None = None, assistant: Assistant | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.setLevel(settings.log_level)
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title="Кампус · API",
        version="1.0.0",
        openapi_url=OPENAPI_URL,
        docs_url=None,
        redoc_url=None,
        description=(
            "Чат поддержки студентов MAXITET. Войдите через `POST /auth/login`. "
            "В окне **Authorize** укажите полученный `access_token`."
        ),
        lifespan=lifespan,
        responses={
            422: {"model": ValidationResponse, "description": "Ошибка валидации запроса."},
            500: {"model": ErrorResponse, "description": "Внутренняя ошибка сервера."},
        },
    )
    app.state.settings = settings
    app.state.assistant = assistant or Assistant()
    app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)

    @app.exception_handler(OllamaError)
    async def ai_error(_request: Request, error: OllamaError) -> JSONResponse:
        logger.warning("ИИ не ответил. %s", error)
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.middleware("http")(log_request)
    app.include_router(auth.router)
    app.include_router(chat.router)
    app.include_router(guest.router)
    app.mount(
        "/campus",
        StaticFiles(directory=STATIC_DIR.parent.parent / "public", html=True),
        name="campus",
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> RedirectResponse:
        return RedirectResponse("/campus/")

    @app.get("/docs", include_in_schema=False)
    async def swagger_documentation() -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url=OPENAPI_URL,
            title=app.title,
            swagger_js_url="/static/swagger/swagger-ui-bundle.js",
            swagger_css_url="/static/swagger/swagger-ui.css",
            swagger_favicon_url="/static/swagger/favicon-32x32.png",
            swagger_ui_parameters={"validatorUrl": None},
        )

    return app
