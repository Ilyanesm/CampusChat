export async function requestReply(message, history, signal, onDelta) {
  let response;
  try {
    response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/x-ndjson" },
      body: JSON.stringify({ message, history }),
      signal,
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("Связь с сервером прервалась. Отправьте вопрос ещё раз.");
  }

  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || payload?.error || `Сервер вернул ошибку ${response.status}.`);
  }
  if (!response.body || !response.headers.get("Content-Type")?.startsWith("application/x-ndjson")) {
    throw new Error("Не удалось прочитать ответ сервера. Обновите страницу чата.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let reply = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let endOfLine = buffer.indexOf("\n");
      while (endOfLine !== -1) {
        let event;
        try {
          event = JSON.parse(buffer.slice(0, endOfLine));
        } catch {
          throw new Error("Сервер прислал повреждённую часть ответа.");
        }
        buffer = buffer.slice(endOfLine + 1);
        if (typeof event?.error === "string") throw new Error(event.error);
        if (event?.done === true && reply.trim()) {
          return {
            text: reply,
            source: event.source ?? "model",
            sources: Array.isArray(event.sources) ? event.sources : [],
          };
        }
        if (typeof event?.delta !== "string") throw new Error("Не удалось прочитать часть ответа.");
        reply += event.delta;
        await onDelta(event.delta);
        endOfLine = buffer.indexOf("\n");
      }
    }
    throw new Error("Ответ прервался. Попробуйте отправить вопрос ещё раз.");
  } finally {
    reader.cancel().catch(() => {});
  }
}

export async function requestAiStatus() {
  try {
    const response = await fetch("/api/ai/status");
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}
