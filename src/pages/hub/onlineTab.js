// Вкладка «Онлайн»: открытые игры, в которые может зайти любой зарегистрированный.
// Фильтр по игре, список (обновляется раз в 5 секунд, только пока экран открыт), «Создать открытую игру».
// Автоподбора нет: человек сам выбирает игру из списка.

import { sameSig } from "../../renderGuard.js";
import { navigate } from "../../router.js";
import { onlineApi } from "../../api.js";
import { GAMES, gameById, playersWord } from "../../games.js";
import { createAvatarElement } from "../../avatarPicker.js";
import { openBottomSheet } from "../../swipeSheet.js";
import { ensureOnlineRules, waitText } from "../../onlineUi.js";

const POLL_MS = 5000;
const ONLINE_GAMES = GAMES.filter((g) => g.id !== "fanty" && g.id !== "hat" && g.modes.includes("remote"));

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Кружки: сколько игроков есть, сколько нужно для старта (контур) и сколько мест всего.
// Пока минимум не набран, кружки оранжевые, потом зелёные.
function seatsRow(g, min) {
  const row = el("div", "on-seats");
  const ready = g.players >= min;
  if (ready) row.classList.add("ready");
  const total = Math.max(g.maxPlayers || 8, g.players);
  for (let i = 0; i < total; i++) {
    const d = el("i", "");
    if (i < g.players) d.classList.add("f");
    if (i < min) d.classList.add("m");
    row.appendChild(d);
  }
  const label = `${g.players} из ${total} · ${ready ? "можно начинать ✓" : `нужно ещё ${min - g.players}`}`;
  row.appendChild(el("span", "on-seats-lbl", label));
  row.setAttribute("aria-label", `${playersWord(g.players)}. ${label}`);
  return row;
}

function gameCard(g) {
  const game = gameById(g.gameType);
  const card = el("div", "on-game");
  const tile = el("span", `on-tile t${game.tone}`, game.emoji);
  tile.setAttribute("aria-hidden", "true");
  const text = el("div", "on-game-text");
  text.appendChild(el("b", "", game.title));
  const parts = [g.mine ? "ведёте вы" : `ведёт ${g.hostName}`, `ждёт ${waitText(g.waitingSeconds)}`];
  if (!g.mine && g.hostIsFriend) parts[0] = `ведёт друг ${g.hostName}`;
  else if (!g.mine && g.friendsInside) parts.push(g.friendsInside === 1 ? "друг внутри" : `друзей внутри: ${g.friendsInside}`);
  text.appendChild(el("small", "", parts.join(" · ")));
  text.appendChild(seatsRow(g, game.min));
  const go = el("button", "on-go", g.mine ? "Вернуться" : "Войти");
  go.type = "button";
  go.addEventListener("click", async () => {
    if (!g.mine && !(await ensureOnlineRules())) return;
    // дальше работает обычный вход по ссылке: экран игры, выбор имени и предупреждение «уже есть активная игра»
    navigate(game.roomPath(g.code));
  });
  card.append(tile, text, go);
  return card;
}

function createSheet(filter) {
  // Создать открытую игру можно в любой удалённой игре: выбираем, в какой.
  const pickAndGo = (game) => navigate(`${game.path}?open=1`);
  if (filter !== "all") return pickAndGo(gameById(filter));
  openBottomSheet({
    title: "Создать открытую игру",
    build: (content, close) => {
      ONLINE_GAMES.forEach((game) => {
        const b = el("button", "gm-btn");
        b.type = "button";
        b.textContent = `${game.emoji} ${game.title}`;
        b.addEventListener("click", () => {
          close();
          pickAndGo(game);
        });
        content.appendChild(b);
      });
    },
  });
}

export function renderOnlineTab(shell) {
  const { body } = shell;
  body.classList.add("online-body");
  const title = el("h2", "hub-h", "Онлайн");
  body.appendChild(title);
  const desc = el("p", "hub-desc", "Открытые игры: заходите, если хотите сыграть с новыми людьми. Игры с друзьями ищите во вкладке «Игры».");
  body.appendChild(desc);

  const holder = el("div", "on-holder");
  body.appendChild(holder);

  shell.sessionPromise.then((session) => {
    if (!body.isConnected) return;
    if (!session.authenticated) {
      holder.innerHTML = `<div class="hist-empty"><span>🌐</span>Открытые игры только для вошедших в аккаунт: так проще защитить игроков.</div>`;
      const btn = el("button", "wz-cta", "Войти или зарегистрироваться");
      btn.type = "button";
      btn.addEventListener("click", () => navigate("/account"));
      holder.appendChild(btn);
      return;
    }
    start(holder);
  });
}

function start(holder) {
  let filter = "all";
  let data = { games: [], counts: {} };
  let loaded = false;
  let timer = null;
  let failed = false;

  const filters = el("div", "hub-filters");
  filters.setAttribute("role", "group");
  filters.setAttribute("aria-label", "Игра");
  const create = el("button", "wz-cta on-create", "＋ Создать открытую игру");
  create.type = "button";
  create.addEventListener("click", async () => {
    if (!(await ensureOnlineRules())) return;
    createSheet(filter);
  });
  const list = el("div", "on-list");
  const foot = el("p", "wz-note", "Список обновляется сам, пока открыт этот экран.");
  holder.append(filters, create, list, foot);

  function drawFilters() {
    if (sameSig(filters, [filter, data.counts]) && filters.firstChild) return;
    filters.innerHTML = "";
    const all = Object.values(data.counts).reduce((a, b) => a + b, 0);
    [{ id: "all", label: "Все игры", n: all }, ...ONLINE_GAMES.map((g) => ({ id: g.id, label: g.title, n: data.counts[g.id] || 0 }))].forEach((f) => {
      const b = el("button", "hub-filter");
      b.type = "button";
      b.setAttribute("aria-pressed", String(f.id === filter));
      b.innerHTML = `${f.label} <span class="hub-filter-cnt">${f.n}</span>`;
      b.addEventListener("click", () => {
        filter = f.id;
        drawFilters();
        drawList();
      });
      filters.appendChild(b);
    });
  }

  function drawList() {
    // тот же список игр (и те же подписи «ждёт 2 мин»): не пересобираем, аватарки не мигают
    const sig = [filter, loaded, failed, data.banned, (data.games || []).map((g) => [g.code, g.gameType, g.hostName, g.hostAvatarType, g.hostAvatarValue, g.mine, g.hostIsFriend, g.friendsInside, g.players, g.maxPlayers, waitText(g.waitingSeconds)])];
    if (sameSig(list, sig) && list.firstChild) return;
    list.innerHTML = "";
    if (data.banned) {
      list.appendChild(el("div", "hist-empty", "Открытые игры для вас сейчас закрыты. Играть с друзьями и по коду можно."));
      create.hidden = true;
      return;
    }
    if (failed && !loaded) {
      list.appendChild(el("div", "hist-empty", "Не получилось загрузить список. Пробуем снова…"));
      return;
    }
    if (!loaded) {
      list.appendChild(el("div", "hist-empty", "Загружаем…"));
      return;
    }
    const shown = data.games.filter((g) => filter === "all" || g.gameType === filter);
    if (!shown.length) {
      list.appendChild(el("div", "hist-empty", "Пока никого. Создайте игру и позовите друзей."));
      return;
    }
    shown.forEach((g) => list.appendChild(gameCard(g)));
  }

  async function load() {
    try {
      data = await onlineApi.games();
      loaded = true;
      failed = false;
    } catch (e) {
      failed = true;
    }
    drawFilters();
    drawList();
  }

  // опрос только пока этот экран на виду: ушли со вкладки или свернули приложение — стоп
  function tick() {
    if (!holder.isConnected) return;
    if (document.visibilityState === "visible") load();
    timer = setTimeout(tick, POLL_MS);
  }
  drawFilters();
  drawList();
  tick();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && holder.isConnected) load();
  });
  window.addEventListener(
    "vecherinka:navigate",
    () => {
      clearTimeout(timer);
    },
    { once: true }
  );
}
