const clock = new Intl.DateTimeFormat("ru-RU", { hour: "2-digit", minute: "2-digit" });

function displaySources(element, sources) {
  if (!Array.isArray(sources)) return;
  const links = document.createElement("div");
  links.className = "message__links";
  links.setAttribute("role", "group");
  links.setAttribute("aria-label", "Официальные источники");

  for (const source of sources) {
    if (typeof source?.title !== "string" || typeof source?.url !== "string") continue;
    let url;
    try {
      url = new URL(source.url);
    } catch {
      continue;
    }
    if (url.protocol !== "https:" || url.username || url.password) continue;
    const link = document.createElement("a");
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = source.title;
    links.append(link);
  }

  if (!links.childElementCount) return;
  element.querySelector(".message__content").append(links);
}

export function createMessageElement({ role, text, timestamp, source, greeting, sources }) {
  const element = document.createElement("div");
  element.className = `message message--${role}`;

  if (role === "bot") {
    const avatar = document.createElement("span");
    avatar.className = "brand-mark brand-mark--soft brand-mark--small";
    avatar.setAttribute("aria-hidden", "true");

    const glyph = document.createElement("span");
    glyph.className = "brand-glyph";
    avatar.append(glyph);
    element.append(avatar);
  }

  const content = document.createElement("div");
  content.className = "message__content";

  const meta = document.createElement("div");
  meta.className = "message__meta";

  const name = document.createElement("span");
  name.className = "message__name";
  name.textContent = role === "bot" ? "Кампус" : "Вы";

  const time = document.createElement("time");
  const sentAt = new Date(timestamp);
  time.dateTime = sentAt.toISOString();
  time.textContent = clock.format(sentAt);
  meta.append(name, time);

  const labels = { ai: "Тема выбрана ИИ", model: "Ответ Qwen", knowledge: "База MAXITET", template: "По шаблону" };
  if (role === "bot" && Object.hasOwn(labels, source)) {
    const sourceLabel = document.createElement("span");
    sourceLabel.className = "message__source";
    sourceLabel.textContent = labels[source];
    meta.append(sourceLabel);
  }

  const bubble = document.createElement("p");
  bubble.className = "message__bubble";
  bubble.textContent = role === "bot" && greeting ? "Привет!\n\n" + text : text;

  content.append(meta, bubble);
  element.append(content);
  if (role === "bot") displaySources(element, sources);
  return element;
}
