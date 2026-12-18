// «Одна активная игра на игрока».
//
// Игрок может быть только в одной игре. Какая она, помнит телефон (рядом с токеном игры,
// без привязки к аккаунту). Отсюда:
//   - круглая кнопка игры в нижнем меню главного экрана;
//   - шторка при создании новой игры (C1);
//   - шторка при входе в чужую игру по коду или ссылке (J1).
// Выйти из старой игры автоматически — по тем же правилам, что и «Выйти из игры» в меню игры:
// участник выходит, хост завершает игру для всех (в лобби закрывает её).

import { api, fantyApi, hatApi, mirageApi, reverseApi } from "./api.js";
import { getActive, setActive, clearActive, loadSession, clearSession } from "./storage.js";
import { gameById, playersWord } from "./games.js";
import { navigate } from "./router.js";
import { openBottomSheet } from "./swipeSheet.js";
import { escapeHtml } from "./utils.js";

const POLL_MS = 15000;
const FINISHED_KEEP_MS = 60000; // «Игра завершена · Итоги» висит минуту

const END_FOR_ALL = {
  sentence: (code, token) => api.endGame(code, token),
  fanty: (code, token) => fantyApi.end(code, token),
  hat: (code, token) => hatApi.end(code, token),
  mirage: (code, token) => mirageApi.end(code, token),
  reverse: (code, token) => reverseApi.end(code, token),
};

let lastKnown = null; // последняя удачная сводка: пока сеть молчит, панель не мигает
let leftRoomCode = null; // игрок только что ушёл с экрана этой игры

export function noteLeftRoom(code) {
  leftRoomCode = code ? code.toUpperCase() : null;
}

export function roundLabel(s) {
  if (!s || !s.round) return "";
  return s.totalRounds ? `раунд ${s.round} из ${s.totalRounds}` : `раунд ${s.round}`;
}

// Активная игра этого телефона, проверенная на сервере: { code, summary } или null.
// Закрытую, покинутую и просмотренную игру забывает.
export async function loadActive() {
  const act = getActive();
  if (!act) return null;
  const sess = loadSession(act.code);
  if (!sess || !sess.token) {
    clearActive();
    return null;
  }
  let summary;
  try {
    summary = await api.summary(act.code, sess.token);
  } catch (e) {
    if (e.status === 404 || e.status === 403) {
      // игру закрыли (в том числе по таймауту), или игрока из неё убрали
      clearSession(act.code);
      lastKnown = null;
      return null;
    }
    return lastKnown && lastKnown.code === act.code ? lastKnown : null; // сеть: показываем, что знали
  }
  const wasInRoom = leftRoomCode === act.code;
  leftRoomCode = null;
  if (summary.status === "finished") {
    if (act.viewed || wasInRoom) {
      clearSession(act.code); // итоги уже посмотрели
      lastKnown = null;
      return null;
    }
    const since = act.finishedAt || Date.now();
    if (!act.finishedAt) setActive(act.code, { finishedAt: since });
    if (Date.now() - since > FINISHED_KEEP_MS) {
      clearSession(act.code);
      lastKnown = null;
      return null;
    }
  }
  lastKnown = { code: act.code, summary };
  return lastKnown;
}

// Игрок открыл экран игры: она его активная; а если там итоги, их он увидит.
export async function noteEnteredRoom(code) {
  const upper = code.toUpperCase();
  const sess = loadSession(upper);
  if (!sess || !sess.token) return;
  if (!getActive() || getActive().code !== upper) setActive(upper, { finishedAt: null, viewed: false });
  try {
    const s = await api.summary(upper, sess.token);
    if (s.status === "finished") setActive(upper, { viewed: true });
  } catch (e) {
    // экран игры сам разберётся с ошибкой
  }
}

// Выйти из игры по правилам «Выйти из игры»: участник уходит, хост завершает игру для всех.
async function leaveForGood(active) {
  const { code, summary } = active;
  const sess = loadSession(code);
  if (sess && sess.token && summary.status !== "finished") {
    if (summary.isHost) {
      if (summary.status === "lobby") await api.discardRoom(code, sess.token);
      else await (END_FOR_ALL[summary.gameType] || END_FOR_ALL.sentence)(code, sess.token);
    } else {
      await api.leaveGame(code, sess.token);
    }
  }
  clearSession(code);
  lastKnown = null;
}

function describe(summary) {
  const bits = [];
  const r = roundLabel(summary);
  if (summary.status === "lobby") bits.push("ждём игроков");
  else if (r) bits.push(r);
  return bits;
}

function cardHtml(game, line1, line2) {
  return `<div class="ag-card"><span class="ag-card-emoji" aria-hidden="true">${game.emoji}</span>
    <span class="ag-card-text"><b>${escapeHtml(line1)}</b><small>${escapeHtml(line2)}</small></span></div>`;
}

function currentCard(active) {
  const s = active.summary;
  const game = gameById(s.gameType);
  const line2 = [`Код ${active.code}`, ...describe(s), playersWord(s.playerCount)].join(" · ");
  return cardHtml(game, game.title, line2);
}

// Шторка с карточками и двумя кнопками. Закрытие свайпом или крестиком = «остаться».
function openDecisionSheet({ title, cardsHtml, text, hostNote, leaveLabel, stayLabel, onLeave, onStay, onDismiss }) {
  return new Promise((resolve) => {
    let decided = false;
    const done = (value) => {
      if (decided) return;
      decided = true;
      resolve(value);
    };
    openBottomSheet({
      title,
      onClose: () => {
        if (!decided) {
          done(false);
          if (onDismiss) onDismiss();
        }
      },
      build: (content, close) => {
        const cards = document.createElement("div");
        cards.className = "ag-cards";
        cards.innerHTML = cardsHtml;
        content.appendChild(cards);
        [text, hostNote].filter(Boolean).forEach((t) => {
          const p = document.createElement("p");
          p.className = "gm-sheet-text";
          p.textContent = t;
          content.appendChild(p);
        });
        const row = document.createElement("div");
        row.className = "gm-sheet-buttons";
        const leave = document.createElement("button");
        leave.type = "button";
        leave.className = "gm-btn primary";
        leave.textContent = leaveLabel;
        const stay = document.createElement("button");
        stay.type = "button";
        stay.className = "gm-btn link";
        stay.textContent = stayLabel;
        row.appendChild(leave);
        row.appendChild(stay);
        content.appendChild(row);
        leave.addEventListener("click", async () => {
          leave.disabled = true;
          stay.disabled = true;
          try {
            await onLeave();
            done(true);
            close();
          } catch (e) {
            alert(e.message || "Не получилось выйти из игры");
            leave.disabled = false;
            stay.disabled = false;
          }
        });
        stay.addEventListener("click", () => {
          done(false);
          close();
          if (onStay) onStay();
        });
      },
    });
  });
}

function hostNoteFor(active) {
  const s = active.summary;
  if (!s.isHost) return null;
  return s.status === "lobby"
    ? "Вы ведёте эту игру: она закроется для всех, кто уже зашёл."
    : "Вы ведёте эту игру: она завершится у всех, игроки увидят итоги.";
}

function backToActive(active) {
  navigate(gameById(active.summary.gameType).roomPath(active.code));
}

// C1: перед созданием новой игры. true — можно создавать (из старой уже вышли).
export async function confirmLeaveForCreate(newGameTitle) {
  const active = await loadActive();
  if (!active || active.summary.status === "finished") {
    if (active) clearSession(active.code); // итоги не держат
    return true;
  }
  const cur = gameById(active.summary.gameType);
  return openDecisionSheet({
    title: "Вы выйдете из текущей игры",
    cardsHtml: currentCard(active),
    text: "Если создать новую, вы автоматически выйдете из неё: одновременно можно быть только в одной игре.",
    hostNote: hostNoteFor(active),
    leaveLabel: `Выйти и создать «${newGameTitle}»`,
    stayLabel: `Остаться в «${cur.title}»`,
    onLeave: () => leaveForGood(active),
    onStay: () => backToActive(active),
  });
}

// J1: вход по коду или ссылке в другую игру. true — можно входить; false — остаёмся где были.
export async function confirmJoinOther(targetCode) {
  const target = targetCode.toUpperCase();
  const active = await loadActive();
  if (!active || active.code === target || active.summary.status === "finished") {
    if (active && active.code !== target) clearSession(active.code);
    return true;
  }
  let info = null;
  try {
    info = await api.preview(target);
  } catch (e) {
    return true; // такой игры нет или она закрыта: об этом скажет экран входа
  }
  const targetGame = gameById(info.gameType);
  const cur = gameById(active.summary.gameType);
  const line2 = [`Код ${target}`, info.hostName ? `ведёт ${info.hostName}` : null, playersWord(info.playerCount)]
    .filter(Boolean)
    .join(" · ");
  return openDecisionSheet({
    title: "Войти в другую игру?",
    cardsHtml: `${cardHtml(targetGame, targetGame.title, line2)}<div class="ag-instead">вместо</div>${currentCard(active)}`,
    text: "Если войти, вы автоматически выйдете из текущей игры: одновременно можно быть только в одной игре.",
    hostNote: hostNoteFor(active),
    leaveLabel: `Выйти и войти в «${targetGame.title}»`,
    stayLabel: `Остаться в «${cur.title}»`,
    onLeave: () => leaveForGood(active),
    onStay: () => backToActive(active),
    onDismiss: () => backToActive(active), // закрыли шторку: адрес уже чужой игры, возвращаем в свою
  });
}

// ---- круглая кнопка игры в нижнем меню ----

let pollTimer = null;

// Как кнопка выглядит в каждом состоянии игры.
export function tabState(summary) {
  if (summary.status === "finished") return { kind: "fin", label: "Итоги" };
  if (summary.status === "lobby") return { kind: "lob", label: "Лобби" };
  if (summary.yourTurn) return { kind: "turn", label: "Ваш ход" };
  return { kind: "play", label: "Идёт игра" };
}

// Пятая кнопка меню: эмодзи игры, подпись состояния, бейдж «ход». Видна только пока есть активная игра.
// Вставляется в середину нижнего меню nav и сама следит за игрой, пока висит на экране.
export function mountGameTab(nav) {
  clearInterval(pollTimer);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "hub-tab hub-game-tab";
  btn.hidden = true;
  const mid = Math.floor(nav.children.length / 2);
  nav.insertBefore(btn, nav.children[mid] || null);

  function draw(active) {
    if (!active) {
      btn.hidden = true;
      nav.classList.remove("has-game");
      return;
    }
    const s = active.summary;
    const game = gameById(s.gameType);
    const st = tabState(s);
    btn.className = `hub-tab hub-game-tab is-${st.kind}`;
    btn.innerHTML = `<span class="hub-game-orb" aria-hidden="true">${game.emoji}${
      st.kind === "turn" ? '<span class="hub-game-badge">ход</span>' : ""
    }</span><span class="hub-game-label">${escapeHtml(st.label)}</span>`;
    btn.setAttribute("aria-label", `${game.title}: ${st.label}. Вернуться в игру`);
    btn.onclick = () => backToActive(active);
    btn.hidden = false;
    nav.classList.add("has-game");
  }

  async function refresh() {
    if (!btn.isConnected) {
      clearInterval(pollTimer);
      return;
    }
    draw(await loadActive());
  }

  if (lastKnown && getActive() && getActive().code === lastKnown.code) draw(lastKnown);
  refresh();
  pollTimer = setInterval(refresh, POLL_MS);
  return btn;
}
