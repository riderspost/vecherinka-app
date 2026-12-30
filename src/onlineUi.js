// Общие кусочки «Онлайн»: правила при первом входе, выбор «кто может зайти»,
// кнопка «Сыграть ещё раз», подписи времени.

import { onlineApi } from "./api.js";
import { openBottomSheet } from "./swipeSheet.js";
import { saveSession, clearSession } from "./storage.js";
import { navigate } from "./router.js";
import { gameById } from "./games.js";
import { confirmLeaveForCreate } from "./activeGame.js";
import { escapeHtml } from "./utils.js";

const RULES_KEY = "plynger-online-rules-ok";

export function onlineRulesAccepted() {
  try {
    return localStorage.getItem(RULES_KEY) === "1";
  } catch (e) {
    return false;
  }
}

// Правила один раз, перед первым выходом к незнакомым. true — человек согласился.
export function ensureOnlineRules() {
  if (onlineRulesAccepted()) return Promise.resolve(true);
  return new Promise((resolve) => {
    let accepted = false;
    openBottomSheet({
      title: "Играем с незнакомыми",
      onClose: () => resolve(accepted),
      build: (content, close) => {
        content.innerHTML = `
          <ul class="on-rules">
            <li><span aria-hidden="true">🙂</span>Другие видят ваш ник и аватар</li>
            <li><span aria-hidden="true">🤝</span>Без оскорблений и грубости</li>
            <li><span aria-hidden="true">⚑</span>Можно пожаловаться и заблокировать</li>
            <li><span aria-hidden="true">🔞</span>Флирт и 18+ только в играх с друзьями</li>
          </ul>`;
        const ok = document.createElement("button");
        ok.type = "button";
        ok.className = "gm-btn primary";
        ok.textContent = "Понятно, играем";
        ok.addEventListener("click", () => {
          try {
            localStorage.setItem(RULES_KEY, "1");
          } catch (e) {
            // без хранилища спросим в следующий раз
          }
          accepted = true;
          close();
        });
        content.appendChild(ok);
      },
    });
  });
}

const OPTIONS = [
  { value: "code", title: "По коду", note: "Зайдёт тот, кому дали код", needsAccount: false },
  { value: "friends", title: "Только друзья", note: "Зайдут друзья ведущего, остальным нельзя", needsAccount: true },
  { value: "open", title: "🌐 Открытая", note: "Видна всем в списке, зайдёт любой зарегистрированный", needsAccount: true },
];

// «Кто может зайти»: три варианта. Не вошедшему доступен только «По коду».
export function visibilityPicker({ authenticated, initial }) {
  let value = authenticated && OPTIONS.some((o) => o.value === initial) ? initial : "code";
  const wrap = document.createElement("div");
  wrap.className = "wz-field on-vis";
  wrap.innerHTML = `<span>Кто может зайти</span>`;
  const list = document.createElement("div");
  list.className = "on-vis-list";
  const buttons = OPTIONS.map((o) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "on-vis-opt";
    b.dataset.value = o.value;
    const locked = o.needsAccount && !authenticated;
    b.disabled = locked;
    b.innerHTML = `<b>${escapeHtml(o.title)}</b><small>${escapeHtml(locked ? "Нужен аккаунт" : o.note)}</small>`;
    b.addEventListener("click", async () => {
      if (o.value === "open" && !(await ensureOnlineRules())) return;
      value = o.value;
      paint();
    });
    list.appendChild(b);
    return b;
  });
  function paint() {
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.value === value)));
  }
  paint();
  if (value === "open" && !onlineRulesAccepted()) {
    ensureOnlineRules().then((ok) => {
      if (!ok) {
        value = "code";
        paint();
      }
    });
  }
  wrap.appendChild(list);
  if (!authenticated) {
    const note = document.createElement("small");
    note.className = "on-vis-note";
    note.textContent = "Войдите в аккаунт, чтобы создать открытую игру.";
    wrap.appendChild(note);
  }
  return { element: wrap, getValue: () => value, setValue: (v) => { value = v; paint(); } };
}

// «2 мин», «40 с»
export function waitText(seconds) {
  if (seconds < 60) return `${Math.max(5, Math.round(seconds / 5) * 5)} с`;
  return `${Math.round(seconds / 60)} мин`;
}

// «Сыграть ещё раз» есть только у ведущего: он открывает такую же игру, и все, кто сидит на итогах,
// уже в ней. Остальным вместо кнопки подпись.
export function rematchButton(gameId, state, code, token) {
  const room = state.room || {};
  const me = state.me || {};
  if (me.isDisplay || room.deviceMode === "local") return null;
  if (!me.isHost) {
    const note = document.createElement("p");
    note.className = "wz-note on-rematch-wait";
    note.textContent = "Ведущий может начать новую игру: вы попадёте в неё сами.";
    return note;
  }
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn on-rematch";
  btn.textContent = "🔁 Сыграть ещё раз с этими же";
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    try {
      const game = gameById(gameId);
      if (!(await confirmLeaveForCreate(game.title))) {
        btn.disabled = false;
        return;
      }
      const res = await onlineApi.rematch(code, token);
      saveSession(res.code, { token: res.token, playerId: res.playerId });
      navigate(game.roomPath(res.code));
    } catch (e) {
      alert(e.message);
      btn.disabled = false;
    }
  });
  return btn;
}

// Ведущий открыл новую игру, и для вас там уже есть место: переходим в неё сами.
export function followRematch(state, code) {
  const r = state && state.room && state.room.rematch;
  if (!r || r.code === code) return false;
  const gameId = state.room.gameType || gameIdFromPath();
  const game = gameById(gameId);
  clearSession(code);
  saveSession(r.code, { token: r.token, playerId: r.playerId });
  navigate(game.roomPath(r.code));
  return true;
}

function gameIdFromPath() {
  const p = window.location.pathname;
  if (p.startsWith("/reverse/")) return "reverse";
  if (p.startsWith("/mirage/")) return "mirage";
  return "sentence";
}
