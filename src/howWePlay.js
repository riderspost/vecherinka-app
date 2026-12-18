// Общий шаг «Как играем» для игр на своих телефонах (Панчер, Реверс, Миражи).
// Первый выбор: «Сидим рядом» / «На расстоянии». Для «На расстоянии» второй:
// кто может зайти (по приглашению / для друзей / для всех).

import { authApi } from "./api.js";
import { mountWizardFrame } from "./wizard.js";
import { navigate } from "./router.js";
import { escapeHtml } from "./utils.js";
import { ensureOnlineRules } from "./onlineUi.js";
import { ACCESS, defaultChoice, resolveVisibility, isLocked } from "./howWeLogic.js";

export { resolveVisibility };

const TOGETHER_HINT = "Сидим вместе. Играем в одной комнате, зайти можно по коду.";
const APART_HINT = "Каждый у себя, телефон у каждого свой.";

// choice: общий для игры объект { together, access, authenticated, ready }.
// Создаётся один раз при входе в мастер, чтобы выбор пережил «назад».
export function createHowChoice() {
  return { together: true, access: "code", authenticated: false, ready: false };
}

// frame: { current, total, title: "Как играем", onBack }
// opts: { hints: {together, apart}, onNext }
export async function showHowWePlayStep(container, choice, frame, opts) {
  const body = mountWizardFrame(container, { ...frame, title: "Как играем" });
  const form = document.createElement("div");
  form.className = "wz-form";
  body.appendChild(form);

  if (!choice.ready) {
    let authenticated = false;
    try {
      const session = await authApi.session();
      authenticated = Boolean(session.authenticated);
    } catch (e) {
      // без сети считаем гостем
    }
    const fromOnline = Boolean(new URLSearchParams(window.location.search).get("open"));
    Object.assign(choice, defaultChoice({ fromOnline, authenticated }), { authenticated, ready: true, guestFromOnline: fromOnline && !authenticated });
  }
  const hints = { together: TOGETHER_HINT, apart: APART_HINT, ...(opts.hints || {}) };

  const seg = document.createElement("div");
  seg.className = "mm-seg";
  const hint = document.createElement("p");
  hint.className = "mm-hint";
  const accessBox = document.createElement("div");
  accessBox.className = "hw-access";
  form.append(seg, hint, accessBox);

  function paint() {
    seg.innerHTML = "";
    [
      { together: true, label: "🗣 Сидим рядом" },
      { together: false, label: "🌐 На расстоянии" },
    ].forEach((m) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = choice.together === m.together ? "on" : "";
      b.dataset.mode = m.together ? "together" : "apart";
      b.textContent = m.label;
      b.addEventListener("click", () => {
        choice.together = m.together;
        paint();
      });
      seg.appendChild(b);
    });
    hint.textContent = choice.together ? hints.together : hints.apart;
    paintAccess();
  }

  function paintAccess() {
    accessBox.innerHTML = "";
    if (choice.together) return;
    const title = document.createElement("div");
    title.className = "hw-grp";
    title.textContent = "Кто может зайти";
    accessBox.appendChild(title);
    if (choice.guestFromOnline) {
      const w = document.createElement("p");
      w.className = "wz-note";
      w.textContent = "Открытые игры и игры для друзей доступны после входа в аккаунт.";
      accessBox.appendChild(w);
    }
    ACCESS.forEach((o) => {
      const locked = isLocked(o, choice.authenticated);
      const b = document.createElement("button");
      b.type = "button";
      b.className = "on-vis-opt hw-opt";
      b.dataset.value = o.value;
      b.setAttribute("aria-pressed", String(!locked && choice.access === o.value));
      if (locked) b.classList.add("locked");
      b.innerHTML = `<span class="hw-ic" aria-hidden="true">${o.icon}</span><span class="hw-tx"><b>${escapeHtml(o.title)}</b><small>${escapeHtml(o.note)}</small></span>${locked ? '<span class="hw-key" aria-hidden="true">🔑</span>' : ""}`;
      b.addEventListener("click", async () => {
        if (locked) return;
        if (o.value === "open" && !(await ensureOnlineRules())) return;
        choice.access = o.value;
        paintAccess();
      });
      accessBox.appendChild(b);
    });
    if (!choice.authenticated) {
      const row = document.createElement("div");
      row.className = "hw-lockrow";
      row.innerHTML = `<span>🔑 Игры для друзей и для всех — только для вошедших.</span>`;
      const login = document.createElement("button");
      login.type = "button";
      login.className = "hw-login";
      login.textContent = "Войти";
      login.addEventListener("click", () => navigate("/account"));
      row.appendChild(login);
      accessBox.appendChild(row);
    } else if (choice.access === "open") {
      const n = document.createElement("p");
      n.className = "wz-note";
      n.textContent = "🛡 В открытой игре можно пожаловаться на игрока и заблокировать его. До 8 игроков. Свои картинки и голос недоступны.";
      accessBox.appendChild(n);
    }
  }
  paint();

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "wz-cta";
  btn.textContent = "Дальше";
  btn.addEventListener("click", () => opts.onNext());
  form.appendChild(btn);
}

export function chosenVisibility(choice) {
  return resolveVisibility(choice);
}
