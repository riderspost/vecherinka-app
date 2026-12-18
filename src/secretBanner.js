// «Секрет»: жёлтая плашка, которую игрок может закрыть. Закрыл — в этой комнате
// на этом устройстве больше не показываем (ни в одной игре комнаты).
const KEY = "plynger:secret-hidden:";

function storage() {
  try {
    return window.localStorage;
  } catch (e) {
    return null;
  }
}

export function secretBanner(roomCode, text) {
  const key = KEY + String(roomCode || "").toUpperCase();
  const st = storage();
  try {
    if (st && st.getItem(key)) return null;
  } catch (e) {
    /* ignore */
  }
  const box = document.createElement("div");
  box.className = "secret-banner";
  box.setAttribute("role", "note");
  const label = document.createElement("span");
  label.className = "secret-banner-text";
  label.textContent = "🤫 " + text;
  const close = document.createElement("button");
  close.type = "button";
  close.className = "secret-banner-close";
  close.setAttribute("aria-label", "Скрыть подсказку");
  close.textContent = "✕";
  close.addEventListener("click", () => {
    try {
      if (st) st.setItem(key, "1");
    } catch (e) {
      /* ignore */
    }
    box.remove();
  });
  box.append(label, close);
  return box;
}

export const SECRET_TEXTS = {
  punch: "Остальные не должны видеть твой ответ",
  reverse: "Записывай так, чтобы никто не услышал",
  mirage: "Не показывай свои карты другим игрокам",
  hat: "Не показывай свои слова остальным",
};
