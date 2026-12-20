const STORAGE_KEY = "campus-chat.history.v2";

function isMessage(message) {
  return message !== null
    && (message.role === "bot" || message.role === "user")
    && typeof message.text === "string"
    && Number.isFinite(message.timestamp)
    && Math.abs(message.timestamp) <= 8.64e15;
}

export function loadHistory() {
  const saved = localStorage.getItem(STORAGE_KEY);
  if (saved === null) return null;

  const history = JSON.parse(saved);
  if (!Array.isArray(history) || !history.every(isMessage)) {
    throw new Error("Некорректный формат истории чата");
  }

  return history;
}

export function saveHistory(history) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(history));
}
