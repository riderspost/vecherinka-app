// The menu "⋯" in the header of a game screen and everything that goes with it:
// stepping out for a while ("Свернуть"), leaving the game for good, the host
// ending the game for everybody, the notices for the others, and the screen
// of a player who was removed.
//
// Two different things, kept apart on purpose:
//   Свернуть        just goes to the main screen; the game runs on and the player can come back
//   Выйти из игры   for good: the points stay in the table marked «вышел», no way back

import { api } from "./api.js";
import { clearSession } from "./storage.js";
import { navigate } from "./router.js";
import { openBottomSheet } from "./swipeSheet.js";
import { createShareBlock } from "./shareBlock.js";
import { openPlayersPanel } from "./hostTools.js";
import { gameById, playersWord } from "./games.js";
import { escapeHtml } from "./utils.js";
import { openRulesSheet, hasRules } from "./gameRules.js";

// "у всех 5 игроков", "21 игрока"
function playersGen(n) {
  const last = n % 10;
  const tens = n % 100;
  return `${n} ${last === 1 && tens !== 11 ? "игрока" : "игроков"}`;
}

function realPlayers(state) {
  return state.players.filter((p) => !p.isDisplay);
}

const FINISHED = ["finished", "final_results"];

export function isFinished(state) {
  return FINISHED.includes(state.room.status);
}

// ---- a sheet with a question and buttons ----

// buttons: [{ label, kind: "primary" | "danger" | "link", run(close) }]
export function openChoiceSheet({ title, text, bullets, buttons }) {
  return openBottomSheet({
    title,
    build: (content, close) => {
      if (text) {
        const p = document.createElement("p");
        p.className = "gm-sheet-text";
        p.textContent = text;
        content.appendChild(p);
      }
      if (bullets && bullets.length) {
        const ul = document.createElement("ul");
        ul.className = "gm-sheet-list";
        ul.innerHTML = bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("");
        content.appendChild(ul);
      }
      const row = document.createElement("div");
      row.className = "gm-sheet-buttons";
      buttons.forEach((b) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "gm-btn " + (b.kind || "primary");
        btn.textContent = b.label;
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          try {
            await b.run(close);
          } finally {
            btn.disabled = false;
          }
        });
        row.appendChild(btn);
      });
      content.appendChild(row);
    },
  });
}

// ---- stepping out, leaving, ending ----

// Nothing is sent to the server and the session stays on the phone, so the game
// can be picked up again ("Мои комнаты").
export function minimizeGame() {
  navigate("/");
}

function finishLeaving(code) {
  clearSession(code);
  navigate("/");
}

// The latest state when the page can give it (the header itself is redrawn rarely).
function currentState(o) {
  return (o.getState && o.getState()) || o.state;
}

function openLeaveSheet(o) {
  const { code, token } = o;
  const state = currentState(o);
  const game = gameById(o.gameType);
  const count = realPlayers(state).length;
  const endsGame = count - 1 < state.minPlayers;
  const partner = o.hatPartner || null; // Шляпа: the one left alone if I go
  const leave = async (close) => {
    try {
      await api.leaveGame(code, token);
      close();
      finishLeaving(code);
    } catch (e) {
      alert(e.message);
    }
  };
  const buttons = [
    { label: "Остаться в игре", kind: "primary", run: (close) => close() },
    { label: endsGame ? "Выйти и завершить игру" : "Выйти навсегда", kind: "danger", run: leave },
    {
      label: "Просто свернуть, игра пойдёт дальше",
      kind: "link",
      run: (close) => {
        close();
        minimizeGame();
      },
    },
  ];
  if (endsGame) {
    openChoiceSheet({
      title: "Игра закончится, если вы выйдете",
      text: `В игре ${playersWord(count)}, это минимум для «${game.title}». Без вас игру нельзя продолжить, остальным покажутся итоги.`,
      buttons,
    });
    return;
  }
  if (partner) {
    openChoiceSheet({
      title: "Выйти из игры?",
      text: `Вы в команде с ${partner}. Если вы выйдете, ведущий переведёт ${partner} в другую команду, чтобы он играл дальше.`,
      bullets: [
        "Очки вашей команды останутся в таблице с пометкой «вышел»",
        "Слова, которые вы написали, останутся в шляпе",
        "Вернуться в эту игру будет нельзя, даже по коду",
      ],
      buttons,
    });
    return;
  }
  openChoiceSheet({
    title: "Выйти из игры?",
    text: "Вернуться в эту игру будет нельзя: даже по коду. Ваши очки останутся в таблице с пометкой «вышел», остальные продолжат без вас.",
    buttons,
  });
}

function openEndSheet(o) {
  const count = realPlayers(currentState(o)).length;
  openChoiceSheet({
    title: "Завершить игру для всех?",
    text: `Игра закончится у всех ${playersGen(count)}, а вернуться в неё будет нельзя. Все увидят итоги по раундам, сыгранным до сих пор.`,
    buttons: [
      { label: "Продолжить играть", kind: "primary", run: (close) => close() },
      {
        label: "Завершить с итогами",
        kind: "danger",
        run: async (close) => {
          try {
            await o.endGame();
            close();
            if (o.onChanged) await o.onChanged();
          } catch (e) {
            alert(e.message);
          }
        },
      },
    ],
  });
}

function openCloseLobbySheet(o) {
  openChoiceSheet({
    title: "Закрыть игру?",
    text: "Игра закроется у всех, кто уже зашёл.",
    buttons: [
      { label: "Не закрывать", kind: "primary", run: (close) => close() },
      {
        label: "Закрыть игру",
        kind: "danger",
        run: async (close) => {
          try {
            await api.discardRoom(o.code, o.token);
            close();
            finishLeaving(o.code);
          } catch (e) {
            alert(e.message);
          }
        },
      },
    ],
  });
}

// «Ссылка для ТВ-экрана» из меню: показываем ссылку с кнопкой «Копировать»
// (буфер обмена на http и в части браузеров молча не работает, поэтому одной тихой
// записи в буфер мало).
export function openTvLinkSheet(path) {
  const url = `${window.location.origin}${path}`;
  openBottomSheet({
    title: "Ссылка для ТВ-экрана",
    build: (content) => {
      const p = document.createElement("p");
      p.className = "gm-sheet-text";
      p.textContent = "Откройте эту ссылку в браузере на телевизоре: там будет табло игры.";
      content.appendChild(p);
      content.appendChild(createShareBlock({ url, text: "Табло игры на ТВ:" }));
    },
  });
}

function openCodeSheet(o) {
  const game = gameById(o.gameType);
  openBottomSheet({
    title: "Код игры",
    build: (content) => {
      const code = document.createElement("div");
      code.className = "gm-code";
      code.textContent = o.code;
      content.appendChild(code);
      const url = `${window.location.origin}${game.roomPath(o.code)}`;
      content.appendChild(
        createShareBlock({ url, text: `Играем в «${game.title}», код игры ${o.code}.` })
      );
    },
  });
}

// ---- the header ----

// Whether the menu is open. Kept here, not on the header element: the screens redraw
// their header from time to time, and the menu must stay open through that.
let menuIsOpen = false;
export const gameMenuIsOpen = () => menuIsOpen;
export function closeGameMenu() {
  menuIsOpen = false;
}

// o: { host, gameType, code, token, state, roundText, getState, onChanged,
//      endGame, extraItems: [{ text, run }], hatPartner,
//      openPlayers (own players list instead of the shared one), noLeave (one phone for all) }
export function drawGameBar(host, o) {
  const { state } = o;
  const game = gameById(o.gameType);
  const open = menuIsOpen;
  host.innerHTML = "";
  const bar = document.createElement("div");
  bar.className = "pl-top";
  bar.innerHTML = `<div class="gm-title"><b>${escapeHtml(game.title)}</b>${
    o.roundText ? `<small>${escapeHtml(o.roundText)}</small>` : ""
  }</div>`;

  if (isFinished(state)) {
    host.appendChild(bar);
    return;
  }

  const redraw = () => drawGameBar(host, o);
  const setOpen = (v) => {
    menuIsOpen = v;
    redraw();
  };
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "pl-menu-btn";
  toggle.setAttribute("aria-label", "Меню игры");
  toggle.setAttribute("aria-expanded", String(open));
  toggle.textContent = "⋯";
  toggle.addEventListener("click", () => setOpen(!open));
  bar.appendChild(toggle);
  host.appendChild(bar);
  if (!open) return;

  const menu = document.createElement("div");
  menu.className = "pl-menu";
  const item = (text, sub, run, danger) => {
    const b = document.createElement("button");
    b.type = "button";
    if (danger) b.className = "danger";
    b.innerHTML = `<span>${escapeHtml(text)}</span>${sub ? `<small>${escapeHtml(sub)}</small>` : ""}`;
    b.addEventListener("click", () => {
      setOpen(false);
      run();
    });
    menu.appendChild(b);
  };

  const isHost = state.me.isHost;
  const lobby = state.room.status === "lobby";
  if (lobby) {
    // Gathering players: stepping out is allowed here too, the game waits and the panel «Вернуться» shows it.
    item("⌄ Свернуть", "Игра подождёт, вернётесь с главного экрана", minimizeGame);
    // Код, QR и ссылка для ТВ уже есть на экране лобби, в меню их не дублируем.
    // Исключение — «Слабо?!»: у его лобби нет кнопки ТВ и (в режиме «один телефон») блока с кодом.
    const lobbyHasOwnShare = o.gameType !== "fanty";
    if (isHost && !lobbyHasOwnShare) item("🔗 Код игры", null, () => openCodeSheet(o));
    if (hasRules(o.gameType)) item("📖 Правила", null, () => openRulesSheet(o.gameType));
    if (isHost && !lobbyHasOwnShare) (o.extraItems || []).forEach((x) => item(x.text, null, x.run));
    if (isHost) item("🗑 Закрыть игру", null, () => openCloseLobbySheet(o), true);
    else if (!o.noLeave)
      item("🚪 Выйти из игры", null, async () => {
        try {
          await api.leaveGame(o.code, o.token);
        } catch (e) {
          // the lobby is open: leaving the screen is enough even if the server did not hear us
        }
        finishLeaving(o.code);
      }, true);
  } else {
    item("⌄ Свернуть", "Игра идёт дальше", minimizeGame);
    if (isHost && (o.openPlayers || o.getState)) {
      item("👥 Игроки", null, () =>
        o.openPlayers
          ? o.openPlayers()
          : openPlayersPanel({ code: o.code, token: o.token, getState: o.getState, onChanged: o.onChanged })
      );
    }
    if (isHost) item("🔗 Код игры", null, () => openCodeSheet(o));
    if (hasRules(o.gameType)) item("📖 Правила", null, () => openRulesSheet(o.gameType));
    if (isHost) {
      (o.extraItems || []).forEach((x) => item(x.text, null, x.run));
      item("🏁 Завершить игру для всех", null, () => openEndSheet(o), true);
    } else if (!o.noLeave) {
      item("🚪 Выйти из игры", "Вернуться будет нельзя", () => openLeaveSheet(o), true);
    }
  }
  host.appendChild(menu);
}

// ---- notices for the others ----

let seen = { code: null, ids: new Set() };
let toastEl = null;
let toastTimer = null;

function showToast(text) {
  if (!toastEl) {
    toastEl = document.createElement("div");
    toastEl.className = "gm-toast";
    toastEl.setAttribute("role", "status");
    document.body.appendChild(toastEl);
  }
  toastEl.textContent = text;
  toastEl.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl && toastEl.classList.remove("show"), 4500);
}

// Call on every state: tells everybody who is still playing that somebody left.
export function watchDepartures(state, code) {
  const now = new Set(realPlayers(state).map((p) => p.id));
  if (seen.code !== code) {
    seen = { code, ids: now };
    return;
  }
  const gone = [...seen.ids].filter((id) => !now.has(id));
  seen.ids = now;
  if (state.room.status === "lobby" || isFinished(state)) return;
  gone.forEach((id) => {
    const p = (state.leftPlayers || []).find((x) => x.id === id);
    if (p && p.leftReason === "left") {
      showToast(`${p.name} вышел из игры. Осталось ${playersWord(now.size)}`);
    }
  });
}

// "Хост завершил игру" over the results.
export function endBanner(state) {
  const reason = state.endReason;
  if (!reason) return null;
  const el = document.createElement("div");
  el.className = "gm-end-banner";
  if (reason === "host") {
    el.innerHTML = state.me.isHost
      ? "<b>Вы завершили игру</b><span>Итоги по сыгранным раундам</span>"
      : "<b>Хост завершил игру</b><span>Итоги по сыгранным раундам</span>";
  } else {
    el.innerHTML = "<b>Игра закончилась</b><span>Осталось слишком мало игроков</span>";
  }
  return el;
}

// A small «вышел» mark for a result row.
export function leftMark(item) {
  return item && item.left ? '<span class="gm-left-mark">вышел</span>' : "";
}

// ---- the screen of somebody who is out ----

// For a poll that came back with "you are out" (e.removed). True when it was handled.
export function showGoneScreen(container, code, e) {
  if (!e || !e.removed) return false;
  clearSession(code);
  const kicked = e.removed === "kicked";
  container.innerHTML = `
    <div class="screen center-screen gm-gone">
      <div class="gm-gone-icon" aria-hidden="true">${kicked ? "🚫" : "🚪"}</div>
      <h2>${kicked ? "Хост убрал вас из игры" : "Вы вышли из игры"}</h2>
      <p>Вернуться в эту игру нельзя.</p>
      <button class="btn" id="gm-gone-home">На главную</button>
    </div>`;
  container.querySelector("#gm-gone-home").addEventListener("click", () => navigate("/"));
  return true;
}
