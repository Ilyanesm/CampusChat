"""Подключение к локальной Ollama при старте версии с ИИ."""

import logging
import os
import shutil
import subprocess
from pathlib import Path
from time import monotonic, sleep

from app import local_ai

logger = logging.getLogger(__name__)


def find_ollama() -> str | None:
    if os.name == "nt":
        for key, subdir in [("LOCALAPPDATA", "Programs/Ollama"), ("ProgramFiles", "Ollama")]:
            if root := os.getenv(key):
                exe = Path(root) / subdir / "ollama.exe"
                if exe.is_file():
                    return str(exe)
    # Ищем в системном PATH, исключая папку проекта.
    for folder in os.get_exec_path():
        if not folder or not os.path.isabs(folder) or Path(folder).resolve() == Path.cwd():
            continue
        name = "ollama.exe" if os.name == "nt" else "ollama"
        if exe := shutil.which(str(Path(folder) / name)):
            return exe
    return None


def connect(model: str) -> str:
    """Если сервис уже работает, не запускаем второй экземпляр."""
    state = local_ai.model_state(model)
    if state != "unavailable":
        return state
    exe = find_ollama()
    if not exe:
        logger.warning("Ollama не найдена. Откройте её из меню «Пуск».")
        return state
    address = local_ai.endpoint()
    logger.info("Запускаю Ollama на %s", address)
    try:
        process = subprocess.Popen(
            [exe, "serve"],
            env={**os.environ, "OLLAMA_HOST": address},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except OSError as exc:
        logger.warning("Не удалось запустить Ollama. %s", exc)
        return "unavailable"

    deadline = monotonic() + 22
    while monotonic() < deadline:
        sleep(0.5)
        state = local_ai.model_state(model)
        if state != "unavailable":
            return state
        if process.poll() is not None:
            logger.warning("ollama serve завершился с кодом %s", process.returncode)
            break
    return "unavailable"
