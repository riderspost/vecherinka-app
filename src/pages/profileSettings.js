import { navigate } from "../router.js";
import { installRow } from "./hub/install.js";
import { pushRow } from "./hub/pushRow.js";
import { shareRow } from "../shareBlock.js";

function row(icon, text, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "hub-row";
  btn.innerHTML = `<span class="hub-row-icon" aria-hidden="true">${icon}</span><span></span><span class="hub-row-arrow" aria-hidden="true">›</span>`;
  btn.children[1].textContent = text;
  btn.addEventListener("click", onClick);
  return btn;
}

// Вкладка «Настройки»: про само приложение, без аккаунта (установка, связь, правила).
// Всё личное (имя, аватар, монеты, выход) лежит под аватаром в шапке: src/accountSheet.js.
export function renderSettingsTab(shell) {
  const body = shell.body;
  body.classList.add("settings-body");
  const title = document.createElement("h2");
  title.className = "hub-h";
  title.textContent = "Настройки";
  body.appendChild(title);

  const list = document.createElement("div");
  list.className = "hub-list";
  list.appendChild(row("💡", "Идеи", () => navigate("/ideas")));
  list.appendChild(row("🛡️", "Приватность", () => navigate("/settings/privacy")));
  list.appendChild(pushRow());
  list.appendChild(installRow());
  list.appendChild(shareRow());
  list.appendChild(row("✉️", "Связаться с разработчиком", () => navigate("/contact")));
  list.appendChild(row("📄", "Правила и условия", () => navigate("/terms")));
  body.appendChild(list);
}
