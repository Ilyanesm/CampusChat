import { requestAiStatus, requestReply } from "./api.js";
import { accountButton, accountReply, clearAccountHistory, initAccount, signedIn } from "./account.js";
import { createMessageElement } from "./chat-view.js";
import { loadHistory, saveHistory } from "./storage.js";

const MAX_MESSAGE_LENGTH = 500;
const TYPING_DURATION = 900;
const AI_IDLE_TIMEOUT = 165000;
const CONTEXT_TURNS = 4;
const CONTEXT_MESSAGE_LENGTH = 360;
const STORAGE_INFO = "История чата хранится в этом браузере.";
const aiHelp = document.querySelector("#ai-help");
const aiInfo = document.querySelector("#ai-info");
const checkAi = document.querySelector("#check-ai");

const form = document.querySelector("#chat-form");
const input = document.querySelector("#message-input");
const sendButton = document.querySelector("#send-button");
const clearButton = document.querySelector("#clear-button");
const topicButtons = document.querySelectorAll(".topic-button");
const chatScroll = document.querySelector("#chat-scroll");
const messageList = document.querySelector("#messages");
const emptyState = document.querySelector("#empty-state");
const typing = document.querySelector("#typing");
const chatStatus = document.querySelector("#chat-status");
const counter = document.querySelector("#message-counter");
const formError = document.querySelector("#form-error");
const storageNote = document.querySelector("#storage-note");
const storageText = document.querySelector("#storage-text");
const aiStatus = document.querySelector("#ai-status");

let history = [];
let activeRequest = null;

function makeMessage(role, text, source) {
  return { role, text, source, timestamp: Date.now() };
}

function scrollToLatest() {
  chatScroll.scrollTop = chatScroll.scrollHeight;
}

function reportStorageError(message = "") {
  const text = message || (signedIn() ? "История аккаунта хранится на этом сервере." : STORAGE_INFO);
  if (storageText.textContent !== text) storageText.textContent = text;
  storageNote.classList.toggle("storage-note--error", Boolean(message));
}

function persistHistory() {
  if (signedIn()) return;
  try {
    saveHistory(history);
    reportStorageError();
  } catch {
    reportStorageError("Не удалось сохранить изменения в истории этого браузера.");
  }
}

function appendMessage(message) {
  emptyState.hidden = true;
  const element = createMessageElement(message);
  messageList.append(element);
  scrollToLatest();
  return element;
}

function showError(message = "", invalidInput = false) {
  formError.textContent = message;
  input.setAttribute("aria-invalid", String(invalidInput));
}

function updateCounter() {
  const length = Array.from(input.value.trim()).length;
  counter.textContent = `${length} / ${MAX_MESSAGE_LENGTH}`;
  counter.classList.toggle("counter--over-limit", length > MAX_MESSAGE_LENGTH);
}

function setWaiting(waiting) {
  accountButton.disabled = waiting;
  clearButton.disabled = waiting && signedIn();
  sendButton.disabled = waiting;
  for (const button of topicButtons) button.disabled = waiting;
  typing.hidden = !waiting;
  chatStatus.textContent = waiting ? "Бот печатает." : "";
  scrollToLatest();
}

function recentContext() {
  const context = [];
  for (let i = history.length - 2; i >= 0 && context.length < CONTEXT_TURNS * 2; i -= 2) {
    const question = history[i];
    const answer = history[i + 1];
    if (question.role !== "user" || answer.role !== "bot" || !answer.finalAnswer) break;
    context.unshift(
      { role: "user", content: question.text.slice(0, CONTEXT_MESSAGE_LENGTH) },
      { role: "assistant", content: answer.text.slice(0, CONTEXT_MESSAGE_LENGTH) },
    );
  }
  return context;
}

async function sendMessage(value, fromForm = false) {
  if (activeRequest || sendButton.disabled) return;

  const text = value.trim();
  if (!text || Array.from(text).length > MAX_MESSAGE_LENGTH) {
    const message = text ? `Введите не больше ${MAX_MESSAGE_LENGTH} символов.` : "Введите сообщение.";
    showError(message, true);
    input.focus();
    return;
  }

  showError();
  if (fromForm) {
    input.value = "";
    updateCounter();
    input.focus({ preventScroll: true });
  }

  const controller = new AbortController();
  activeRequest = controller;
  const question = makeMessage("user", text);
  const questionElement = appendMessage(question);
  setWaiting(true);

  let answer;
  let answerElement;
  let bubble;
  let timeout;
  const resetTimeout = () => {
    window.clearTimeout(timeout);
    timeout = window.setTimeout(() => controller.abort(), AI_IDLE_TIMEOUT);
  };
  resetTimeout();
  const typingDelay = new Promise((resolve) => window.setTimeout(resolve, TYPING_DURATION));

  try {
    const onDelta = async (delta) => {
      if (activeRequest !== controller) return;
      resetTimeout();
      if (!answerElement) {
        await typingDelay;
        if (activeRequest !== controller) return;
        answer = makeMessage("bot", "");
        answer.greeting = history.length === 0;
        answerElement = appendMessage(answer);
        answerElement.setAttribute("aria-busy", "true");
        bubble = answerElement.querySelector(".message__bubble");
        typing.hidden = true;
        chatStatus.textContent = "Бот отвечает.";
      }
      bubble.append(delta);
      scrollToLatest();
    };
    const reply = signedIn()
      ? await accountReply(text, controller.signal, onDelta)
      : await requestReply(text, recentContext(), controller.signal, onDelta);
    if (activeRequest === controller) {
      answer.text = reply.text;
      answer.source = reply.source;
      answer.sources = reply.sources;
      answer.finalAnswer = true;
      answerElement.replaceWith(createMessageElement(answer));
      history.push(question, answer);
      persistHistory();
      scrollToLatest();
      loadAiStatus();
    }
  } catch (error) {
    if (activeRequest === controller) {
      loadAiStatus();
      questionElement.remove();
      answerElement?.remove();
      emptyState.hidden = history.length > 0;
      if (fromForm && !input.value) {
        input.value = text;
        updateCounter();
      }
      showError(controller.signal.aborted
        ? "Сервер не ответил вовремя. Обновите страницу и проверьте историю."
        : error.message);
    }
  } finally {
    window.clearTimeout(timeout);
    if (activeRequest === controller) {
      activeRequest = null;
      setWaiting(false);
    }
  }
}

let statusTimer;
let statusRequest = 0;
async function loadAiStatus() {
  const request = ++statusRequest;
  window.clearTimeout(statusTimer);
  checkAi.disabled = true;
  const status = await requestAiStatus();
  if (request !== statusRequest) return;
  checkAi.disabled = false;
  const state = status?.state;
  const template = status?.mode === "template";
  const labels = {
    manual: "Бот по шаблонам",
    connecting: "ИИ · подключение к Ollama…",
    warming: "ИИ · Qwen загружается…",
    ready: "Локальный ИИ · " + status?.model,
    missing_model: "ИИ · модель не найдена",
    unavailable: "ИИ · нет связи с Ollama",
  };
  aiStatus.textContent = labels[state] ?? "Нет связи с сервером";
  document.querySelector("#chat-title").textContent = template ? "Чат поддержки" : "Чат с Qwen";
  if (!aiHelp.hidden && state === "ready" && /ollama/i.test(formError.textContent)) showError();
  aiHelp.hidden = !["missing_model", "unavailable"].includes(state);
  if (!aiHelp.hidden) {
    aiInfo.textContent = state === "missing_model"
      ? "В списке Ollama нет " + status.model + ". Проверьте ollama list. Для загрузки выполните ollama pull " + status.model
      : "Откройте Ollama через «Пуск» или выполните ollama serve в PowerShell. Затем повторите проверку.";
  }
  if (!template) {
    const delay = ["warming", "connecting"].includes(state) ? 1400 : state === "ready" ? 30000 : 6000;
    statusTimer = window.setTimeout(loadAiStatus, delay);
  }
}

checkAi.addEventListener("click", loadAiStatus);

function showHistory(saved) {
  reportStorageError();
  showError();
  history = saved || [];
  if (!signedIn()) {
    try { history = loadHistory() ?? []; }
    catch { reportStorageError("Не удалось восстановить историю этого браузера."); }
  }
  input.value = "";
  updateCounter();
  messageList.replaceChildren(...history.map(createMessageElement));
  emptyState.hidden = history.length > 0;
  scrollToLatest();
}

loadAiStatus();
sendButton.disabled = clearButton.disabled = accountButton.disabled = true;
await initAccount(showHistory);
sendButton.disabled = clearButton.disabled = accountButton.disabled = false;

form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage(input.value, true);
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});

input.addEventListener("input", () => {
  updateCounter();
  if (input.getAttribute("aria-invalid") === "true") showError();
});

for (const button of topicButtons) {
  button.addEventListener("click", (event) => {
    if (event.detail === 0) input.focus({ preventScroll: true });
    sendMessage(button.dataset.question);
  });
}

clearButton.addEventListener("click", async () => {
  if (signedIn()) {
    if (activeRequest) return;
    accountButton.disabled = clearButton.disabled = sendButton.disabled = true;
    try {
      await clearAccountHistory();
    } catch (error) {
      showError(error.message);
      return;
    } finally {
      accountButton.disabled = clearButton.disabled = sendButton.disabled = false;
    }
  }
  const previousRequest = activeRequest;
  activeRequest = null;
  previousRequest?.abort();
  history = [];
  messageList.replaceChildren();
  emptyState.hidden = false;
  setWaiting(false);
  chatStatus.textContent = "Чат очищен.";
  showError();
  persistHistory();
});
