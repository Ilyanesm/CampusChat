"""Запуск сайта и обновление схемы базы при старте."""

import argparse
import os
import webbrowser
from pathlib import Path
from threading import Timer

import uvicorn
from alembic import command
from alembic.config import Config

from app.bot.assistant import Assistant
from app.bot.local_ai import MODEL_NAME, MODELS
from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parent


def migrate(settings: Settings) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = settings.database_url
    config.attributes["configure_logging"] = False
    command.upgrade(config, "head")


def main() -> None:
    parser = argparse.ArgumentParser(description="Кампус · поддержка студентов MAXITET")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--open", action="store_true", help="Открыть чат в браузере")
    parser.add_argument("--model", choices=MODELS, default=MODEL_NAME)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ai", action="store_true", help="Только локальная Qwen")
    mode.add_argument("--templates", action="store_true", help="Только шаблоны")
    args = parser.parse_args()
    os.chdir(ROOT)
    settings = Settings()
    migrate(settings)
    assistant = Assistant(args.model, args.templates)
    app = create_app(settings, assistant)
    url = f"http://127.0.0.1:{args.port}/campus/"
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=args.port,
        log_config=None,
        access_log=False,
        loop="asyncio",
        http="h11",
        ws="none",
    )
    try:
        listener = config.bind_socket()
    except SystemExit as error:
        print(
            f"Не удалось открыть порт {args.port}. Если порт уже занят, "
            "закройте другое окно сервера и повторите запуск.",
            flush=True,
        )
        raise SystemExit(1) from error
    with listener as sock:
        print(f"Кампус запущен. Откройте {url}\nДля остановки нажмите Ctrl+C.", flush=True)
        assistant.start()
        if args.open:
            Timer(0.7, webbrowser.open, args=(url,)).start()
        try:
            uvicorn.Server(config).run(sockets=[sock])
        except KeyboardInterrupt:
            print("Сервер остановлен.")


if __name__ == "__main__":
    main()
