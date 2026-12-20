"""Обработка вопросов в двух режимах чата."""

import logging
from collections.abc import Iterator
from contextlib import closing
from threading import Event, Thread

from app import local_ai
from app.knowledge import KnowledgeBase

from .bot import template_for
from .ollama_start import connect

logger = logging.getLogger(__name__)


class Assistant:
    def __init__(self, model: str = local_ai.MODEL_NAME, templates_only: bool = False):
        self.model = model
        self.mode = "template" if templates_only else "ai"
        self.knowledge = KnowledgeBase()
        self.connecting = Event()
        self.warming = Event()
        self.connected = Event()
        self.connected.set()

    def start(self) -> None:
        if self.mode == "template":
            logger.info("Режим шаблонов. Обращений к Ollama нет.")
            return
        logger.info("Только ИИ · %s · %s", self.model, local_ai.endpoint())
        self.connected.clear()
        self.connecting.set()
        Thread(target=self.prepare_model, daemon=True).start()

    def prepare_model(self) -> None:
        if self.mode == "template":
            return
        try:
            state = connect(self.model)
            if state == "ready":
                self.warming.set()
            elif state == "missing_model":
                logger.warning(
                    "Модель отсутствует. Проверьте ollama list и ollama pull %s", self.model
                )
            else:
                logger.warning(
                    "Нет ответа от %s. Запустите ollama serve и повторите вопрос.",
                    local_ai.endpoint(),
                )
        finally:
            self.connecting.clear()
            self.connected.set()
        if state == "ready":
            try:
                local_ai.preload_model(self.model)
            finally:
                self.warming.clear()

    def status(self) -> dict:
        if self.mode == "template":
            return {"mode": "template", "state": "manual", "enabled": False, "model": None}
        if self.connecting.is_set():
            state = "connecting"
        elif self.warming.is_set():
            state = "warming"
        else:
            state = local_ai.model_state(self.model)
        return {"mode": "ai", "state": state, "enabled": state == "ready", "model": self.model}

    def events(self, question: str, history: list[dict]) -> Iterator[dict]:
        history = [{"role": m["role"], "content": m["content"][:360]} for m in history[-8:]]
        candidates = self.knowledge.search(question, history)
        if self.mode == "template":
            text, links = template_for(question, candidates)
            yield {"delta": text}
            yield {"done": True, "source": "template", "sources": links}
            return

        # Список моделей нужен только для диагностики. Сам запрос идёт в /api/chat.
        self.connected.wait(timeout=32)
        prompt = local_ai.SYSTEM_PROMPT + (
            " По вопросам о MAXITET используй только сведения из справочника в этом сообщении. "
            "Не придумывай названия, сроки, телефоны или адреса. Если данных не хватает, "
            "скажи, чего именно не знаешь. Для прочих вопросов используй свои знания."
        )
        articles = (candidates or ())[:3]
        if candidates == ():
            articles = (self.knowledge.student_contact,)
            prompt += (
                " Точного ответа в базе нет. При необходимости подскажи контакт учебной части."
            )
        if articles:
            prompt += "\nСправочник MAXITET:\n" + "\n".join(
                f"{a.title}. {a.text}" for a in articles
            )

        with closing(
            local_ai.stream_answer(self.model, question, history, prompt=prompt)
        ) as answer:
            for part in answer:
                yield {"delta": part}
        links = {s.url: s.as_json() for a in articles for s in a.sources}
        if links:
            yield {"done": True, "source": "model", "sources": list(links.values())}
        else:
            yield {"done": True, "source": "model"}

    def reply(self, question: str, history: list[dict]) -> dict:
        text = ""
        for item in self.events(question, history):
            text += item.get("delta", "")
            if item.get("done"):
                return {"reply": text, **{k: v for k, v in item.items() if k != "done"}}
        raise RuntimeError("Нет события завершения ответа.")
