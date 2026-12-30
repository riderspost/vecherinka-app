// Общий шаг «Как играем» для игр на своих телефонах (Панчер, Реверс, Миражи).
// Первый выбор: «Сидим рядом» / «На расстоянии». Для «На расстоянии» второй:
// кто может зайти (закрытая / открытая для друзей / открытая для всех).

import { authApi } from "./api.js";
import { mountWizardFrame } from "./wizard.js";
import { navigate } from "./router.js";
import { escapeHtml } from "./utils.js";
import { ensureOnlineRules } from "./onlineUi.js";
import { gameById } from "./games.js";
import { ACCESS, defaultChoice, resolveVisibility, isLocked } from "./howWeLogic.js";

export { resolveVisibility };

const TOGETHER_HINT = "Все игроки находятся в одной комнате.";
const APART_HINT = "Игроки находятся удалённо.";

// Бегунок: сколько игроков максимум в открытой игре (от минимума до предела игры).
function limitSlider(choice, game) {
  if (!choice.maxPlayers) choice.maxPlayers = game.max;
  const box = document.createElement("div");
  box.className = "hw-limit";
  const label = document.createElement("div");
  label.className = "hw-grp";
  const range = document.createElement("input");
  range.type = "range";
  range.min = String(game.min);
  range.max = String(game.max);
  range.step = "1";
  range.value = String(choice.maxPlayers);
  range.setAttribute("aria-label", "Сколько игроков максимум");
  const ticks = document.createElement("div");
  ticks.className = "hw-limit-ticks";
  const hint = document.createElement("p");
  hint.className = "wz-note";
  // Подписи стоят ровно под делениями: позиция считается по значению, а не «поровну».
  const span = game.max - game.min;
  const every = Math.max(1, Math.ceil(span / 6));
  const marks = [];
  for (let v = game.min; v <= game.max; v += every) marks.push(v);
  if (marks[marks.length - 1] !== game.max) {
    // последнюю подпись не лепим вплотную к предыдущей
    if (game.max - marks[marks.length - 1] < every / 2 + 0.5) marks.pop();
    marks.push(game.max);
  }
  ticks.innerHTML = marks
    .map((v) => `<span style="left:calc(var(--hw-thumb) / 2 + (100% - var(--hw-thumb)) * ${(v - game.min) / span})">${v}</span>`)
    .join("");
  function draw() {
    label.textContent = `Сколько игроков максимум: ${choice.maxPlayers}`;
    hint.textContent = `Старт от ${game.min}. Когда наберётся ${choice.maxPlayers}, игра пропадёт из списка «Онлайн», а вход по коду закроется.`;
  }
  range.addEventListener("input", () => {
    choice.maxPlayers = Number(range.value);
    draw();
  });
  draw();
  box.append(label, range, ticks, hint);
  return box;
}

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
  const game = opts.gameId ? gameById(opts.gameId) : null;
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
      w.textContent = "Открытые игры доступны после входа в аккаунт.";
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
      row.innerHTML = `<span>🔑 Открытые игры — только для вошедших.</span>`;
      const login = document.createElement("button");
      login.type = "button";
      login.className = "hw-login";
      login.textContent = "Войти";
      login.addEventListener("click", () => navigate("/account"));
      row.appendChild(login);
      accessBox.appendChild(row);
    } else if (choice.access !== "code" && game && game.max) {
      accessBox.appendChild(limitSlider(choice, game));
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

// Лимит игроков для открытой игры (число) или null: в закрытой игре и «сидим рядом» его выбирать нельзя.
export function chosenMaxPlayers(choice) {
  if (resolveVisibility(choice) === "code") return null;
  return choice.maxPlayers || null;
}

export function chosenVisibility(choice) {
  return resolveVisibility(choice);
}
