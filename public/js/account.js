// JWT нужен только текущей вкладке. История аккаунта остаётся на сервере.
const KEY = "campus.login.v2";
const modal = document.querySelector("#auth");
const form = document.querySelector("#auth-form");
const submit = document.querySelector("#auth-submit");
const toggle = document.querySelector("#auth-toggle");
const errorText = document.querySelector("#auth-error");
const accountName = document.querySelector("#account-name");
export const accountButton = document.querySelector("#account-button");

let account = null;
let register = false;

export function signedIn() {
  return Boolean(account);
}

function useAccount(value) {
  account = value;
  accountName.textContent = value?.name ?? "";
  accountName.hidden = !value;
  accountButton.textContent = value ? "Выйти" : "Войти";
  try {
    if (value) sessionStorage.setItem(KEY, JSON.stringify(value));
    else sessionStorage.removeItem(KEY);
  } catch {
    // При запрете хранилища вход сохраняется до обновления страницы.
  }
}

async function request(path, { method = "GET", body, token, signal } = {}) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(path, { method, headers, body: JSON.stringify(body), signal });
  } catch {
    throw new Error("Сервер недоступен. Проверьте, открыто ли окно «Кампуса».");
  }
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.issues?.[0]?.message || data.detail || "Не удалось выполнить запрос.");
    if (token && response.status === 401) error.message = "Срок входа истёк. Выйдите и войдите снова.";
    throw error;
  }
  return data;
}

export async function accountReply(text, signal, onDelta) {
  const data = await request("/chat/message", {
    method: "POST", token: account.token, signal,
    body: { session_id: account.session, text },
  });
  const answer = data.bot_message;
  await onDelta(answer.text);
  return answer;
}

export async function clearAccountHistory() {
  await request("/chat/history/" + account.session, { method: "DELETE", token: account.token });
}

async function openHistory(user) {
  const { messages } = await request("/chat/history/" + user.session, { token: user.token });
  useAccount(user);
  return messages.map((item, i) => ({
    role: item.sender, text: item.text, timestamp: Date.parse(item.created_at),
    source: item.source, sources: item.sources, finalAnswer: item.sender === "bot",
    greeting: i === 1,
  }));
}

function showMode(create) {
  register = create;
  errorText.textContent = "";
  document.querySelector("#auth-title").textContent = create ? "Регистрация" : "Вход в чат";
  submit.textContent = create ? "Зарегистрироваться" : "Войти";
  toggle.textContent = create ? "Уже есть аккаунт" : "Создать аккаунт";
  form.elements.password.autocomplete = create ? "new-password" : "current-password";
}

export async function initAccount(onChange) {
  function logout() {
    useAccount(null);
    onChange(null);
  }
  accountButton.addEventListener("click", () => {
    if (account) return logout();
    showMode(false);
    modal.showModal();
  });
  toggle.addEventListener("click", () => showMode(!register));
  document.querySelector("#auth-close").addEventListener("click", () => modal.close());
  modal.addEventListener("close", () => form.reset());
  modal.addEventListener("cancel", (event) => { if (submit.disabled) event.preventDefault(); });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    errorText.textContent = "";
    const credentials = Object.fromEntries(new FormData(form));
    const controls = Array.from(form.elements);
    controls.forEach((el) => { el.disabled = true; });
    try {
      const options = { method: "POST", body: credentials };
      if (register) {
        await request("/auth/register", options);
        showMode(false);
      }
      const auth = await request("/auth/login", options);
      const token = auth.access_token;
      const sessions = await request("/chat/sessions", { token });
      const session = sessions[0] ?? await request("/chat/session", { method: "POST", token });
      onChange(await openHistory({ name: auth.user.username, session: session.id, token }));
      modal.close();
    } catch (error) {
      errorText.textContent = error.message;
    } finally {
      controls.forEach((el) => { el.disabled = false; });
    }
  });

  let stored;
  try { stored = JSON.parse(sessionStorage.getItem(KEY)); } catch { stored = null; }
  if (stored?.token && stored.session) {
    try {
      onChange(await openHistory(stored));
      return;
    } catch {
      logout();
      return;
    }
  }
  onChange(null);
}
