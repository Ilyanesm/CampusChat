import json
import socket
import unittest
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import uvicorn

from app.bot import local_ai
from app.bot.assistant import Assistant
from app.main import create_app

CHAT_PATH = "/campus/"
# Запас для запуска локальных HTTP-запросов на загруженном компьютере.
CLIENT_TIMEOUT = 10


@contextmanager
def site(assistant):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(
            create_app(assistant=assistant),
            log_config=None,
            access_log=False,
            ws="none",
            http="h11",
        )
        server = uvicorn.Server(config)
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                sleep(0.01)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            worker.join(5)


class FakeOllamaHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/tags":
            self.send_json(200, {"models": self.server.models})
        else:
            self.send_json(404, {})

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        payload = json.loads(self.rfile.read(length))
        if self.path == "/api/generate":
            self.server.preloads.append(payload)
            self.send_json(self.server.status, {"done": True, "done_reason": "load"})
            return
        if self.path != "/api/chat":
            self.send_json(404, {})
            return
        self.server.requests.append(payload)
        if self.server.status != 200:
            self.send_json(self.server.status, {"error": "model unavailable"})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            sleep(self.server.delay)
            events = self.server.structured_events if "format" in payload else self.server.events
            for part in events:
                self.wfile.write((json.dumps(part, ensure_ascii=False) + "\n").encode("utf-8"))
                if self.server.pause_after_delta and part.get("message", {}).get("content"):
                    self.server.pause_after_delta.wait(timeout=6)
        except ConnectionError:
            pass

    def send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        try:
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass

    def log_message(self, format, *args):
        pass


@contextmanager
def running(server):
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


class LocalAiTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.ollama = stack.enter_context(
            running(ThreadingHTTPServer(("127.0.0.1", 0), FakeOllamaHandler))
        )
        self.ollama.models = [{"name": local_ai.MODEL_NAME}]
        self.ollama.requests = []
        self.ollama.preloads = []
        self.ollama.status = 200
        self.ollama.delay = 0
        self.ollama.pause_after_delta = None
        self.ollama.events = [
            {"message": {"content": "Мой ответ "}, "done": False},
            {"message": {"content": "из модели."}, "done": False},
            {"message": {"content": ""}, "done": True, "eval_duration": 200_000_000},
        ]
        self.ollama.structured_events = [
            {"message": {"content": '{"answer":"Привет! Чем помочь?"}'}, "done": True}
        ]
        stack.enter_context(patch.object(local_ai, "OLLAMA_PORT", self.ollama.server_port))
        self.chat = Assistant()
        self.base_url = stack.enter_context(site(self.chat))

    def chat_request(self, message, *, history=None, stream=False):
        data = {"message": message}
        if history is not None:
            data["history"] = history
        headers = {"Content-Type": "application/json"}
        if stream:
            headers["Accept"] = "application/x-ndjson"
        return Request(self.base_url + "/api/chat", json.dumps(data).encode("utf-8"), headers)

    def get_status(self):
        with urlopen(self.base_url + "/api/ai/status", timeout=CLIENT_TIMEOUT) as response:
            return json.load(response)

    def test_general_questions_go_to_model(self):
        for message in (
            "Как работает цикл в JavaScript?",
            "Почему небо голубое?",
            "Что такое HTTP-сессия на сервере?",
            "Как выбрать корпус для ПК?",
        ):
            with urlopen(self.chat_request(message), timeout=CLIENT_TIMEOUT) as response:
                self.assertEqual(
                    json.load(response), {"reply": "Мой ответ из модели.", "source": "model"}
                )
            payload = self.ollama.requests[-1]
            self.assertEqual(
                payload["messages"][-1], {"role": "user", "content": f"{message}\n/no_think"}
            )
            self.assertTrue(payload["stream"])
            self.assertTrue(payload["think"])
            self.assertNotIn("format", payload)

    def test_stream_forwards_text_and_completion(self):
        with urlopen(
            self.chat_request("Любой вопрос", stream=True), timeout=CLIENT_TIMEOUT
        ) as response:
            self.assertEqual(response.headers.get_content_type(), "application/x-ndjson")
            self.assertEqual(
                [json.loads(line) for line in response],
                [
                    {"delta": "Мой ответ из модели."},
                    {"done": True, "source": "model"},
                ],
            )

    def test_thinking_field_and_split_tags_are_never_forwarded(self):
        self.ollama.events = [
            {"message": {"thinking": "Служебное рассуждение"}, "done": False},
            {"message": {"content": "<thi"}, "done": False},
            {"message": {"content": "nk>Черновик приветствия</th"}, "done": False},
            {"message": {"content": "ink>\nПривет! Чем помочь?"}, "done": True},
        ]
        with urlopen(self.chat_request("Привет", stream=True), timeout=CLIENT_TIMEOUT) as response:
            self.assertEqual(
                [json.loads(line) for line in response],
                [
                    {"delta": "Чем помочь?"},
                    {"done": True, "source": "model"},
                ],
            )
        self.assertEqual(len(self.ollama.requests), 1)

    def test_draft_in_content_retries_before_sending_any_text(self):
        self.ollama.events = [
            {"message": {"content": "Хорошо, пользователь "}, "done": False},
            {
                "message": {
                    "content": 'написал "Привет". Мне нужно ответить на русском языке. ' * 6
                },
                "done": True,
            },
        ]
        with urlopen(self.chat_request("Привет", stream=True), timeout=CLIENT_TIMEOUT) as response:
            self.assertEqual(
                [json.loads(line) for line in response],
                [
                    {"delta": "Чем помочь?"},
                    {"done": True, "source": "model"},
                ],
            )
        first, retry = self.ollama.requests
        self.assertNotIn("format", first)
        self.assertEqual(retry["format"]["required"], ["answer"])

    def test_reply_without_final_text_retries_once(self):
        self.ollama.events = [{"message": {"thinking": "Текст черновика"}, "done": True}]
        with urlopen(self.chat_request("Привет"), timeout=CLIENT_TIMEOUT) as response:
            self.assertEqual(json.load(response)["reply"], "Чем помочь?")
        self.assertEqual(len(self.ollama.requests), 2)

    def test_retry_rejects_another_draft(self):
        self.ollama.events = [
            {"message": {"content": "Пользователь попросил ответить."}, "done": True}
        ]
        self.ollama.structured_events = [
            {
                "message": {"content": '{"answer":"Мне нужно ответить на языке пользователя."}'},
                "done": True,
            },
        ]
        with urlopen(self.chat_request("Привет", stream=True), timeout=CLIENT_TIMEOUT) as response:
            (error,) = [json.loads(line) for line in response]
            self.assertIn("error", error)
            self.assertNotIn("Мне нужно", error["error"])
        self.assertEqual(len(self.ollama.requests), 2)

    def test_instruct_model_does_not_get_thinking_switches(self):
        self.chat.model = local_ai.INSTRUCT_MODEL
        self.ollama.models.append({"name": self.chat.model})
        with urlopen(self.chat_request("Привет"), timeout=CLIENT_TIMEOUT) as response:
            self.assertEqual(response.status, 200)
        (payload,) = self.ollama.requests
        self.assertEqual(payload["model"], local_ai.INSTRUCT_MODEL)
        self.assertEqual(payload["messages"][-1]["content"], "Привет")
        self.assertNotIn("think", payload)

    def test_recent_history_validated_and_bounded(self):
        history = [{"role": "user", "content": str(index) * 750} for index in range(10)]
        with urlopen(
            self.chat_request("А почему?", history=history), timeout=CLIENT_TIMEOUT
        ) as response:
            self.assertEqual(response.status, 200)
        messages = self.ollama.requests[-1]["messages"]
        self.assertEqual(len(messages), 10)
        self.assertEqual(messages[1]["content"], "2" * 360)
        with self.assertRaises(HTTPError) as result:
            urlopen(
                self.chat_request("Вопрос", history=[{"role": "system", "content": "Текст"}]),
                timeout=CLIENT_TIMEOUT,
            )
        self.assertEqual(result.exception.code, 422)
        self.assertEqual(len(self.ollama.requests), 1)

    def test_message_validation(self):
        for message in ("   ", "я" * 501):
            with self.assertRaises(HTTPError) as result:
                urlopen(self.chat_request(message), timeout=CLIENT_TIMEOUT)
            self.assertEqual(result.exception.code, 422)
        self.assertEqual(self.ollama.requests, [])

    def test_missing_model_then_recovery_without_restart(self):
        self.ollama.models = [{"name": "unrelated"}]
        self.ollama.status = 404
        self.chat.prepare_model()
        self.assertEqual(self.ollama.preloads, [])
        self.assertEqual(self.get_status()["mode"], "ai")
        self.assertEqual(self.get_status()["state"], "missing_model")
        with self.assertRaises(HTTPError) as result:
            urlopen(self.chat_request("Где заказать справку?"), timeout=CLIENT_TIMEOUT)
        self.assertEqual(result.exception.code, 503)
        self.assertIn("ollama pull", json.load(result.exception)["detail"])
        self.ollama.status = 200
        self.ollama.models = [{"model": local_ai.MODEL_NAME}]
        with urlopen(self.chat_request("Вопрос"), timeout=CLIENT_TIMEOUT) as response:
            self.assertEqual(json.load(response)["source"], "model")

    def test_chat_does_not_depend_on_list_probe(self):
        with patch.object(local_ai, "model_state", return_value="unavailable"):
            self.assertEqual(self.get_status()["mode"], "ai")
            with urlopen(
                self.chat_request("Пересдачи", stream=True), timeout=CLIENT_TIMEOUT
            ) as response:
                result, end = [json.loads(line) for line in response]
        self.assertEqual(end["source"], "model")
        self.assertEqual(result["delta"], "Мой ответ из модели.")

    def test_interrupted_stream_returns_error_instead_of_template(self):
        self.ollama.events = [
            {
                "message": {"content": "Небо выглядит голубым из-за рассеяния света. " * 5},
                "done": False,
            }
        ]
        with urlopen(self.chat_request("Вопрос", stream=True), timeout=CLIENT_TIMEOUT) as response:
            delta, *_, end = [json.loads(line) for line in response]
        self.assertIn("delta", delta)
        self.assertEqual(set(end), {"error"})

    def test_ollama_timeout_is_visible(self):
        self.ollama.delay = 0.2
        with patch.object(local_ai, "MODEL_TIMEOUT", 0.05), self.assertRaises(HTTPError) as result:
            urlopen(self.chat_request("Вопрос"), timeout=CLIENT_TIMEOUT)
        self.assertEqual(result.exception.code, 504)

    def test_status_and_preload_use_selected_model(self):
        self.chat.model = "qwen3:1.7b"
        self.assertEqual(self.get_status()["state"], "missing_model")
        self.ollama.models.append({"name": self.chat.model})
        self.assertEqual(self.get_status()["state"], "ready")
        self.chat.warming.set()
        self.assertEqual(self.get_status()["state"], "warming")
        self.chat.prepare_model()
        self.assertEqual(self.get_status()["state"], "ready")
        with urlopen(self.chat_request("Вопрос"), timeout=CLIENT_TIMEOUT) as response:
            self.assertEqual(response.status, 200)
        (preload,) = self.ollama.preloads
        self.assertNotIn("prompt", preload)
        self.assertEqual(preload["model"], self.ollama.requests[-1]["model"])
        self.assertEqual(
            preload["options"]["num_ctx"], self.ollama.requests[-1]["options"]["num_ctx"]
        )

    def test_app_and_modules_are_not_cached(self):
        for path in (CHAT_PATH, f"{CHAT_PATH}js/main.js", f"{CHAT_PATH}js/api.js"):
            with urlopen(self.base_url + path, timeout=CLIENT_TIMEOUT) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_model_greeting_is_removed_from_streamed_reply(self):
        self.ollama.events = [
            {"message": {"content": "Добрый "}, "done": False},
            {"message": {"content": "день! 😊\nЦикл повторяет команду."}, "done": True},
        ]
        with urlopen(
            self.chat_request("Объясни, что такое цикл", stream=True), timeout=CLIENT_TIMEOUT
        ) as response:
            self.assertEqual(
                [json.loads(line) for line in response],
                [
                    {"delta": "Цикл повторяет команду."},
                    {"done": True, "source": "model"},
                ],
            )

    def test_certificate_uses_generated_answer_and_verified_source(self):
        with urlopen(
            self.chat_request("Где можно заказать справку?"), timeout=CLIENT_TIMEOUT
        ) as response:
            result = json.load(response)
            self.assertEqual(result["reply"], "Мой ответ из модели.")
            self.assertEqual(result["source"], "model")
            self.assertEqual(
                [s["url"] for s in result["sources"]], ["https://events.maxitet.ru/for-students"]
            )
        (payload,) = self.ollama.requests
        self.assertIn("Форма для заказа справок", payload["messages"][0]["content"])

    def test_certificate_follow_up_passes_deadline_and_history(self):
        history = [
            {"role": "user", "content": "Где можно заказать справку?"},
            {
                "role": "assistant",
                "content": "Заказать справку об обучении можно на странице MAXITET «Студентам».",
            },
        ]
        with urlopen(
            self.chat_request("А сколько ждать?", history=history, stream=True), timeout=CLIENT_TIMEOUT
        ) as response:
            answer, done = [json.loads(line) for line in response]
        self.assertEqual(done["source"], "model")
        self.assertEqual(answer["delta"], "Мой ответ из модели.")
        messages = self.ollama.requests[-1]["messages"]
        self.assertIn("14 рабочих дней", messages[0]["content"])
        self.assertEqual(messages[1:3], history)

    def test_unknown_college_question_still_goes_to_qwen(self):
        with urlopen(
            self.chat_request("В каком кабинете будет мой экзамен по Rust в MAXITET?"), timeout=CLIENT_TIMEOUT
        ) as response:
            result = json.load(response)
        self.assertEqual(result["source"], "model")
        self.assertEqual(result["reply"], "Мой ответ из модели.")
        self.assertIn("uch_chast@maxitet.ru", self.ollama.requests[-1]["messages"][0]["content"])

    def test_distinct_city_and_unrelated_follow_up(self):
        history = [{"role": "user", "content": "Где корпус в Москве?"}]
        knowledge = self.chat.knowledge
        matches = knowledge.search("А в Питере?", history)
        self.assertEqual(matches[0].id, "campus-spb")
        self.assertNotIn("campus-msk", {item.id for item in matches})
        self.assertIsNone(knowledge.search("Как написать функцию в JS?", history))

    def test_tech_support_ranks_the_correct_service(self):
        article = self.chat.knowledge.search("Какой телефон техподдержки MAXITET?", [])[0]
        self.assertEqual(article.id, "access-help")
        self.assertIn("отдельный телефон", article.text)
        self.assertNotIn("374-58-06", article.text)

    def test_question_about_calling_admissions_prioritizes_phone(self):
        article = self.chat.knowledge.search("Куда звонить по поводу поступления?", [])[0]
        self.assertEqual(article.id, "college-contacts")
        self.assertIn("+7 (495) 374-58-06", article.text)
