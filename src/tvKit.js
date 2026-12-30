// Общий каркас ТВ-экрана («табло») для Шляпы, Реверса и Миражей.
// Экран подключается к игре как игрок-«экран» (isDisplay), сам ничего не нажимает
// и просто перерисовывает то, что видят все. Скрытое (слово объясняющего, ответы
// до раскрытия) сервер экрану не отдаёт.
import { api } from "./api.js";
import { escapeHtml } from "./utils.js";

const POLL_MS = 1500;

// Сессию экрана храним отдельно и не делаем её «активной игрой» устройства.
function loadTv(key) {
  try {
    return JSON.parse(sessionStorage.getItem("plynger-tv-" + key));
  } catch (e) {
    return null;
  }
}
function saveTv(key, v) {
  sessionStorage.setItem("plynger-tv-" + key, JSON.stringify(v));
}
function clearTv(key) {
  sessionStorage.removeItem("plynger-tv-" + key);
}

// options: { fetchState(code, token), render(wrap, state, ctx) }
// ctx.every(ms, fn) — таймер, который сам снимется при следующей перерисовке.
export function mountTvScreen(container, code, options) {
  const tvKey = `${code}-tv`; // отдельно от сессии игрока: ведущий может открыть табло в том же браузере
  let stopped = false;
  let pollTimer = null;
  let lastSig = null;
  let intervals = [];
  let token = null;

  const clearIntervals = () => {
    intervals.forEach((id) => clearInterval(id));
    intervals = [];
  };
  const ctx = { every: (ms, fn) => intervals.push(setInterval(fn, ms)) };

  function stop() {
    stopped = true;
    if (pollTimer) clearTimeout(pollTimer);
    clearIntervals();
  }
  window.addEventListener("vecherinka:navigate", stop, { once: true });

  function message(text, isError) {
    container.innerHTML = `<div class="screen center-screen"><p class="${isError ? "error-msg" : ""}">${escapeHtml(text)}</p></div>`;
  }

  function paint(state) {
    const sig = JSON.stringify(state, (k, v) => (k === "serverNow" || k === "online" ? undefined : v));
    if (sig === lastSig) return;
    lastSig = sig;
    clearIntervals();
    container.innerHTML = "";
    const page = document.createElement("div");
    page.className = "room-page display-page tv-page";
    const wrap = document.createElement("div");
    wrap.className = "screen room-screen display-mode tv-screen";
    page.appendChild(wrap);
    container.appendChild(page);
    options.render(wrap, state, ctx);
  }

  async function tick() {
    if (stopped) return;
    try {
      const state = await options.fetchState(code, token);
      paint(state);
    } catch (e) {
      if (e.status === 401 || e.status === 403 || e.status === 404) {
        clearTv(tvKey);
        message(e.message || "Игра недоступна", true);
        return;
      }
    }
    if (!stopped) pollTimer = setTimeout(tick, POLL_MS);
  }

  async function start() {
    const saved = loadTv(tvKey);
    if (saved) {
      token = saved.token;
    } else {
      message("Подключаем экран...");
      try {
        const res = await api.joinRoom(code, { name: "Экран", isDisplay: true });
        saveTv(tvKey, { token: res.token, playerId: res.playerId });
        token = res.token;
      } catch (e) {
        message(e.message, true);
        return;
      }
    }
    tick();
  }
  start();
}
