import json
import logging
import os
import re
from contextlib import closing, contextmanager
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from time import monotonic
from urllib.parse import urlsplit

MODEL_NAME = "qwen3:4b"
INSTRUCT_MODEL = "qwen3:4b-instruct"
MODELS = (MODEL_NAME, "qwen3:1.7b", INSTRUCT_MODEL)


def _local_address(value: str) -> tuple[str, int]:
    # Передаём переписку только локальной модели.
    try:
        parsed = urlsplit(value if "://" in value else "http://" + value)
        if parsed.scheme == "http" and parsed.hostname in (
            "127.0.0.1",
            "localhost",
            "0.0.0.0",
            "::1",
            "::",
        ):
            return ("::1" if parsed.hostname == "::1" else "127.0.0.1", parsed.port or 11434)
    except ValueError:
        pass
    return "127.0.0.1", 11434


OLLAMA_HOST, OLLAMA_PORT = _local_address(os.getenv("OLLAMA_HOST", ""))


def endpoint() -> str:
    host = "[::1]" if OLLAMA_HOST == "::1" else OLLAMA_HOST
    return f"http://{host}:{OLLAMA_PORT}"


MODEL_TIMEOUT = 60.0
STATUS_TIMEOUT = 4.0
CONTEXT_TOKENS = 4096
ANSWER_TOKENS = 320
THINKING_AND_ANSWER_TOKENS = 1024
PREFIX_LENGTH = 144
KEEP_ALIVE = "5m"
MAX_EVENT_BYTES = 256 * 1024
LOGGER = logging.getLogger(__name__)
THINK_TAG = re.compile(r"</?think>", re.IGNORECASE)
GREETING = re.compile(
    r"^(?:\*{1,2})?(?:привет(?:ствую)?|здравствуй(?:те)?|доброе утро|добрый (?:день|вечер)|"
    r"hi|hello|good (?:morning|afternoon|evening))\b(?:\*{1,2})?"
    r"(?:[ \t]*[!,.:\u2014–\-][ \t]*|[ \t]*(?=\r?\n|$))[\s\U0001f300-\U0001faff\ufe0f]*",
    re.IGNORECASE,
)
DRAFT_OPENING = re.compile(
    r"^(?:(?:хорошо|так|okay|alright|well)[\s,.:!]+)?(?:"
    r"пользователь\s+(?:написал[аи]?|спрашивает|попросил[аи]?|просто\s+приветствует|"
    r"поприветствовал[аи]?|сказал[аи]?|задал[аи]?)\b|"
    r"мне\s+(?:нужно|надо|следует)\s+(?:ответить|сформулировать\s+ответ)\b|"
    r"the user\s+(?:asked|said|wrote|is asking)\b|"
    r"i\s+(?:need to|should)\s+(?:answer|respond)\b)",
    re.IGNORECASE,
)
ANSWER_FORMAT = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "Ты помощник «Кампус». Отвечай на языке пользователя. "
    "Начинай с сути вопроса. Приветствие показывает интерфейс, поэтому пропускай приветствия и представление. "
    "Если пользователь только поздоровался, коротко предложи помощь. "
    "Используй предыдущие сообщения, когда пользователь продолжает тему. "
    "Пиши готовый ответ для собеседника, обычно от одного до трёх абзацев."
)


class OllamaError(Exception):
    def __init__(self, message: str, status: HTTPStatus = HTTPStatus.BAD_GATEWAY):
        super().__init__(message)
        self.status = status


class DraftAnswer(OllamaError):
    pass


@contextmanager
def _open_response(path: str, timeout: float, payload: dict | None = None):
    connection = HTTPConnection(OLLAMA_HOST, OLLAMA_PORT, timeout=timeout)
    try:
        if payload is None:
            connection.request("GET", path)
        else:
            body = json.dumps(payload).encode("utf-8")
            connection.request("POST", path, body, {"Content-Type": "application/json"})

        with connection.getresponse() as response:
            if response.status == 404 and payload is not None:
                raise OllamaError(
                    f"Модель не найдена. Выполните ollama pull {payload['model']}.",
                    HTTPStatus.SERVICE_UNAVAILABLE,
                )
            if response.status != 200:
                raise OllamaError(f"Ollama вернула ошибку HTTP {response.status}.")
            yield response
    except TimeoutError as error:
        raise OllamaError(
            "Ollama не успела ответить. Проверьте загрузку модели и повторите отправку.",
            HTTPStatus.GATEWAY_TIMEOUT,
        ) from error
    except ConnectionRefusedError as error:
        raise OllamaError(
            f"Нет связи с Ollama на {endpoint()}. Запустите Ollama и повторите отправку.",
            HTTPStatus.SERVICE_UNAVAILABLE,
        ) from error
    except (OSError, HTTPException) as error:
        raise OllamaError(
            "Связь с Ollama прервалась. Попробуйте отправить вопрос ещё раз."
        ) from error
    finally:
        connection.close()


def _read_event(body: bytes) -> dict:
    if len(body) > MAX_EVENT_BYTES:
        raise OllamaError("Слишком большой ответ от Ollama.")
    try:
        event = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise OllamaError("Ollama вернула повреждённый ответ.") from error
    if not isinstance(event, dict):
        raise OllamaError("Получен неизвестный формат ответа Ollama.")
    if event.get("error"):
        raise OllamaError("Ollama сообщила об ошибке во время генерации.")
    return event


def model_state(model: str) -> str:
    try:
        with _open_response("/api/tags", STATUS_TIMEOUT) as response:
            models = _read_event(response.read(MAX_EVENT_BYTES + 1)).get("models")
    except OllamaError:
        return "unavailable"

    if not isinstance(models, list):
        return "unavailable"
    for item in models:
        if isinstance(item, dict) and model in (item.get("name"), item.get("model")):
            return "ready"
    return "missing_model"


def preload_model(model: str) -> None:
    LOGGER.info("Ollama загружает %s в память.", model)
    payload = {
        "model": model,
        "stream": False,
        "keep_alive": KEEP_ALIVE,
        "options": {"num_ctx": CONTEXT_TOKENS},
    }
    started = monotonic()
    try:
        with _open_response("/api/generate", MODEL_TIMEOUT, payload) as response:
            _read_event(response.read(MAX_EVENT_BYTES + 1))
    except OllamaError as error:
        LOGGER.warning("Подготовка модели %s завершилась ошибкой. %s", model, error)
    else:
        LOGGER.info(
            "Модель %s готова к вопросам. Подготовка заняла %.1f с.", model, monotonic() - started
        )


def _log_timings(model: str, first_text: float, event: dict) -> None:
    details = []
    for key, label in (
        ("load_duration", "загрузка модели"),
        ("prompt_eval_duration", "обработка контекста"),
        ("eval_duration", "генерация"),
    ):
        value = event.get(key)
        if isinstance(value, int) and value >= 0:
            details.append(f"{label} {value / 1_000_000_000:.1f} с")
    LOGGER.info("%s — до начала ответа %.1f с. %s", model, first_text, ", ".join(details))


def _generate(
    model: str,
    question: str,
    history: list[dict[str, str]],
    *,
    prompt: str = SYSTEM_PROMPT,
    response_format: dict | None = None,
):
    uses_thinking_parser = model != INSTRUCT_MODEL
    token_limit = ANSWER_TOKENS
    if response_format is not None:
        token_limit = 512
    elif uses_thinking_parser:
        token_limit = THINKING_AND_ANSWER_TOKENS

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            *history,
            {
                "role": "user",
                "content": f"{question}\n/no_think" if uses_thinking_parser else question,
            },
        ],
        "stream": True,
        "options": {"temperature": 0.3, "num_ctx": CONTEXT_TOKENS, "num_predict": token_limit},
        "keep_alive": KEEP_ALIVE,
    }
    if uses_thinking_parser:
        # Ollama отделяет размышления Qwen3 в message.thinking при включённом парсере.
        payload["think"] = response_format is None
    if response_format is not None:
        payload["format"] = response_format

    started = monotonic()
    first_text = None

    with _open_response("/api/chat", MODEL_TIMEOUT, payload) as response:
        while body := response.readline(MAX_EVENT_BYTES + 1):
            if not body.strip():
                continue
            event = _read_event(body)
            message = event.get("message")
            # В интерфейс передаётся только content. Поле thinking обработано Ollama отдельно.
            text = message.get("content") if isinstance(message, dict) else None
            if isinstance(text, str) and text:
                if first_text is None and text.strip():
                    first_text = monotonic() - started
                yield text
            if event.get("done") is True:
                if first_text is None:
                    raise DraftAnswer("Qwen завершила генерацию без готовой реплики.")
                _log_timings(model, first_text, event)
                return

    raise OllamaError("Ollama прервала ответ до его окончания. Попробуйте ещё раз.")


def _without_think_tags(chunks):
    pending = ""
    in_thought = False
    tag_tail = len("</think>") - 1
    for chunk in chunks:
        pending += chunk
        while tag := THINK_TAG.search(pending):
            opening = tag.group().casefold() == "<think>"
            if opening and not in_thought and tag.start():
                yield pending[: tag.start()]
            in_thought = opening
            pending = pending[tag.end() :]
        if len(pending) > tag_tail:
            if not in_thought:
                yield pending[:-tag_tail]
            pending = pending[-tag_tail:]
    if pending and not in_thought:
        yield pending


def _looks_like_draft(text: str) -> bool:
    return DRAFT_OPENING.match(text.lstrip(" \t\r\n*")) is not None


def _without_greeting(text: str) -> str:
    text = text.lstrip()
    while greeting := GREETING.match(text):
        text = text[greeting.end() :]
    return text


def _forward_final_answer(chunks):
    prefix = ""
    checked = False
    for text in chunks:
        if checked:
            yield text
            continue
        prefix += text
        checked_prefix = _without_greeting(prefix)
        if _looks_like_draft(checked_prefix):
            raise DraftAnswer("Qwen вернула черновик в поле ответа.")
        if len(checked_prefix) >= PREFIX_LENGTH:
            checked = True
            yield checked_prefix
    if not checked:
        answer = _without_greeting(prefix).strip()
        if not answer:
            raise DraftAnswer("Qwen завершила генерацию без готовой реплики.")
        yield answer


def _generate_json(
    model: str, question: str, history: list[dict[str, str]], prompt: str, response_format: dict
) -> dict:
    with closing(
        _generate(model, question, history, prompt=prompt, response_format=response_format)
    ) as chunks:
        body = "".join(_without_think_tags(chunks))
    return _read_event(body.encode("utf-8"))


def stream_answer(
    model: str, question: str, history: list[dict[str, str]], *, prompt: str = SYSTEM_PROMPT
):
    try:
        with closing(_generate(model, question, history, prompt=prompt)) as chunks:
            yield from _forward_final_answer(_without_think_tags(chunks))
        return
    except DraftAnswer:
        LOGGER.info("Qwen не прислала готовую реплику. Повторяю запрос с форматом ответа.")

    prompt += ' Верни JSON с полем "answer", содержащим готовый ответ.'
    answer = _generate_json(model, question, history, prompt, ANSWER_FORMAT).get("answer")
    answer = _without_greeting(answer).strip() if isinstance(answer, str) else ""
    if not answer or _looks_like_draft(answer):
        raise OllamaError("Qwen не прислала готовый ответ. Попробуйте ещё раз.")

    yield answer
