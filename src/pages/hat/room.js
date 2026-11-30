import { api, authApi, hatApi } from "../../api.js";
import { loadSession, saveSession, clearSession, getDeviceId } from "../../storage.js";
import { pickTestPlayer, testJoinMode } from "../../devTools.js";
import { renderLobbyView } from "../../lobby.js";
import { mountWizardFrame } from "../../wizard.js";
import { navigate } from "../../router.js";
import { createAvatarPicker, avatarHtml, parseAvatarValue } from "../../avatarPicker.js";
import { escapeHtml } from "../../utils.js";
import { renderSeatClaim } from "../../seatClaim.js";
import {
  clearClaimRequests,
  closePlayersPanel,
  openPlayersPanel,
  refreshPlayersPanel,
  syncClaimRequests,
} from "../../hostTools.js";
import { hatArt } from "./hatArt.js";

const POLL_MS = 1500;
const WORDS = 5;
const MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

// ---- leaving ----

// The game is over and its results have been seen: the host leaving closes the
// room for good; anyone else just goes.
async function leaveFinishedRoom(state, token, code) {
  if (state.me.isHost) {
    try {
      await api.discardRoom(code, token);
    } catch (e) {
      // best effort: the sweep removes it shortly anyway
    }
  }
  clearSession(code);
  navigate("/");
  return true;
}

async function leaveRoom(state, token, code) {
  let authenticated = false;
  try {
    authenticated = Boolean((await authApi.session()).authenticated);
  } catch (e) {
    authenticated = false;
  }
  if (!authenticated) {
    const ok = confirm("Если вы выйдете, комната будет потеряна — сохранить её можно только под аккаунтом. Выйти?");
    if (!ok) return false;
    if (state.me.isHost) {
      try {
        await api.discardRoom(code, token);
      } catch (e) {
        // best-effort cleanup — still leave even if this fails
      }
    }
  }
  clearSession(code);
  navigate("/");
  return true;
}

// ---- small pieces ----

function el(tag, className, html) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (html !== undefined) node.innerHTML = html;
  return node;
}

function p(className, text) {
  const node = document.createElement("p");
  node.className = className;
  node.textContent = text;
  return node;
}

function heading(text) {
  const h = el("h2", "hat-h");
  h.textContent = text;
  return h;
}

function teamNames(team) {
  const names = team.players.map((pl) => pl.name);
  if (names.length <= 2) return names.join(" и ");
  return `${names.slice(0, -1).join(", ")} и ${names[names.length - 1]}`;
}

function teamAvatars(team) {
  return `<span class="hat-team-avatars">${team.players.map((pl) => `<span>${avatarHtml(pl)}</span>`).join("")}</span>`;
}

function plural(n, one, few, many) {
  const last = n % 10;
  const tens = n % 100;
  if (tens >= 11 && tens <= 14) return many;
  if (last === 1) return one;
  if (last >= 2 && last <= 4) return few;
  return many;
}

function signed(n) {
  return n > 0 ? `+${n}` : String(n);
}

// Teams, best first. mode "round": points of this round; "total": all rounds.
function scoreboard(hat, { mode = "total", highlight = null } = {}) {
  const list = el("div", "hat-board");
  const value = (t) => (mode === "round" ? t.roundScores[String(hat.roundNumber)] || 0 : t.score);
  const sorted = hat.teams.slice().sort((a, b) => value(b) - value(a));
  let rank = 0;
  let prev = null;
  sorted.forEach((t, i) => {
    if (prev === null || value(t) !== prev) {
      rank = i + 1;
      prev = value(t);
    }
    const row = el("div", "hat-board-row" + (t.idx === highlight ? " mine" : ""));
    const rounds = [1, 2, 3]
      .filter((r) => t.roundScores[String(r)] !== undefined)
      .map((r) => `Р${r} ${signed(t.roundScores[String(r)])}`)
      .join(" · ");
    row.innerHTML = `
      <span class="hat-rank">${MEDALS[rank] && value(t) > 0 ? MEDALS[rank] : rank}</span>
      ${teamAvatars(t)}
      <span class="hat-board-who"><b>${escapeHtml(teamNames(t))}</b>${
        mode === "total" && rounds ? `<small>${rounds}</small>` : ""
      }</span>
      <span class="hat-board-points">${value(t)}</span>
    `;
    list.appendChild(row);
  });
  return list;
}

function lastTurnCard(hat) {
  const lt = hat.lastTurn;
  if (!lt) return null;
  const team = hat.teams.find((t) => t.idx === lt.teamIdx);
  const card = el("div", "hat-last");
  const reason = lt.reason === "hat_empty" ? " Шляпа опустела." : lt.reason === "skipped" ? " Ход пропущен." : "";
  const words = lt.guessed.length
    ? `<div class="hat-chips">${lt.guessed.map((w) => `<span>${escapeHtml(w)}</span>`).join("")}</div>`
    : "";
  card.innerHTML = `
    <b>Прошлый ход: ${escapeHtml(team ? teamNames(team) : "")}</b>
    <small>Угадано ${lt.guessed.length}, пропущено ${lt.skipped}, нарушений ${lt.violations}: ${signed(lt.points)}.${reason}</small>
    ${words}
  `;
  return card;
}

// A word typed by a player: one word, letters only (the server checks again).
function checkWord(raw) {
  const w = raw.trim();
  if (!w) return "Заполните все слова";
  if (/\s/.test(w)) return `«${w}»: нужно одно слово`;
  if (w.length < 2) return `«${w}» слишком короткое`;
  if (w.length > 25) return "Слишком длинное слово";
  if (!/^[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*$/.test(w)) return `«${w}»: только буквы`;
  return "";
}

// ---- the page ----

export function mountHatRoomPage(container, code) {
  let pollTimer = null;
  let stopped = false;
  let lastState = null;
  let lastStatus = null;
  let sessionToken = null;
  let menuOpen = false;
  let closeArmedUntil = 0; // "close the room for everyone" needs a second tap
  let lastKey = null;
  let updater = null;
  let editingWords = false; // a player who already sent words changes them
  let timers = [];
  let endingTurn = false;

  function teardownView() {
    timers.forEach((id) => clearInterval(id));
    timers = [];
    updater = null;
  }

  function stop() {
    stopped = true;
    if (pollTimer) clearTimeout(pollTimer);
    teardownView();
    clearClaimRequests();
    closePlayersPanel();
    document.removeEventListener("click", closeMenuOnOutsideTap);
  }

  // A tap anywhere outside the open menu closes it.
  function closeMenuOnOutsideTap(e) {
    if (!menuOpen) return;
    if (e.target.closest(".pl-menu") || e.target.closest(".pl-menu-btn")) return;
    menuOpen = false;
    const host = document.querySelector(".pl-top-host");
    if (host && lastState) drawTopBar(host, lastState, sessionToken);
  }
  document.addEventListener("click", closeMenuOnOutsideTap);
  window.addEventListener("vecherinka:navigate", stop, { once: true });

  const session = loadSession(code);
  if (session) {
    startPolling(session.token);
  } else if (testJoinMode() === "auto") {
    joinAsTestPlayer();
  } else {
    renderJoinForm();
  }

  // ?test=auto: a throwaway player for trying the game alone (see devTools.js).
  async function joinAsTestPlayer() {
    container.innerHTML = `<div class="screen center-screen"><p>Заходим тестовым игроком...</p></div>`;
    try {
      const info = await api.getTakenEmojis(code);
      const me = pickTestPlayer(info.taken);
      const res = await api.joinRoom(code, { ...me, deviceId: getDeviceId() });
      saveSession(code, { token: res.token, playerId: res.playerId });
      startPolling(res.token);
    } catch (e) {
      renderJoinForm();
    }
  }

  async function renderJoinForm() {
    const body = mountWizardFrame(container, {
      current: 1,
      total: 0,
      title: `Комната ${code}`,
      onBack: () => navigate("/"),
    });

    let takenEmojis = [];
    let roomStatus = "lobby";
    try {
      const res = await api.getTakenEmojis(code);
      takenEmojis = res.taken || [];
      roomStatus = res.status;
    } catch (e) {
      takenEmojis = [];
    }

    // The game is already on: new players can't join, but someone who lost
    // their session can ask the host for their old seat back.
    if (roomStatus !== "lobby") {
      if (roomStatus === "finished") {
        body.appendChild(p("wz-note", "Эта игра уже завершена."));
        return;
      }
      let seats = [];
      try {
        seats = (await api.getSeats(code)).seats;
      } catch (e) {
        // an empty list
      }
      renderSeatClaim(body, { code, seats, onApproved: (token) => startPolling(token), onBack: () => navigate("/") });
      return;
    }

    let profile = null;
    try {
      const sess = await authApi.session();
      if (sess.authenticated && sess.profileComplete) profile = sess;
    } catch (e) {
      // guest
    }

    const form = el("div", "wz-form");
    body.appendChild(form);

    const nameLabel = el("label", "wz-field", `<span>Как вас зовут?</span>`);
    const nameInput = el("input", "text-input");
    nameInput.placeholder = "Ваше имя";
    nameInput.maxLength = 20;
    nameInput.autocomplete = "nickname";
    if (profile) nameInput.value = profile.name;
    nameLabel.appendChild(nameInput);

    const avatarField = el("div", "wz-field", `<span>Аватар</span>`);
    const initial =
      profile && !takenEmojis.includes(parseAvatarValue(profile.avatarValue).emoji)
        ? { avatarType: profile.avatarType, avatarValue: profile.avatarValue }
        : null;
    const picker = createAvatarPicker(initial, takenEmojis);
    avatarField.appendChild(picker.element);

    const errorEl = el("div", "error-msg");
    const btn = el("button", "wz-cta");
    btn.type = "button";
    btn.textContent = "Присоединиться";
    btn.addEventListener("click", async () => {
      const name = nameInput.value.trim();
      if (!name) {
        errorEl.textContent = "Введите имя";
        nameInput.focus();
        return;
      }
      if (picker.isUploading()) {
        errorEl.textContent = "Дождитесь загрузки фото";
        return;
      }
      btn.disabled = true;
      errorEl.textContent = "";
      try {
        const res = await api.joinRoom(code, { name, ...picker.getValue(), deviceId: getDeviceId() });
        saveSession(code, { token: res.token, playerId: res.playerId });
        startPolling(res.token);
      } catch (e) {
        errorEl.textContent = e.message;
        btn.disabled = false;
      }
    });
    form.append(nameLabel, avatarField, errorEl, btn);
  }

  // ---- polling and redrawing ----

  // What the screen shows changes only when this key changes; between changes
  // the DOM is left alone (a half-typed word or a running timer must not be
  // torn down by every poll) and a small `updater` patches the live bits.
  function viewKey(state) {
    const status = state.room.status;
    if (status === "lobby") {
      const who = state.players.map((pl) => `${pl.id}${pl.online ? "+" : "-"}`).join(",");
      return `lobby:${who}:${state.canStart}:${state.me.isHost}`;
    }
    const hat = state.hat;
    if (!hat) return "playing";
    if (status === "finished") return "finished";
    switch (hat.phase) {
      case "writing":
        return hat.writing.meDone && !editingWords ? `writing:wait:${hat.writing.doneCount}:${hat.writing.total}` : "writing:form";
      case "teams":
        return `teams:${state.me.isHost}`;
      case "round_intro":
        return `intro:${hat.roundNumber}:${state.me.isHost}`;
      case "turn_ready":
        return `ready:${hat.turnNumber}:${hat.currentTeam}:${hat.explainerId}`;
      case "turn_running":
        return `running:${hat.turnNumber}:${hat.isExplainer ? hat.currentWord : ""}`;
      case "round_result":
        return `result:${hat.roundNumber}:${state.me.isHost}`;
      default:
        return hat.phase;
    }
  }

  function startPolling(token) {
    sessionToken = token;
    async function tick() {
      if (stopped) return;
      try {
        const state = await hatApi.getState(code, token);
        apply(state, token);
      } catch (e) {
        // Only a definitive "you're not in this room" ends the session —
        // a dropped connection has no e.status and just retries next tick.
        if (e.status === 401 || e.status === 403 || e.status === 404) {
          clearSession(code);
          teardownView();
          container.innerHTML = `<div class="screen center-screen"><p class="error-msg">${escapeHtml(
            lastStatus === "finished" ? "Игра завершена, комната закрыта" : e.message
          )}</p><button class="btn" id="back-home">На главную</button></div>`;
          const backBtn = document.getElementById("back-home");
          if (backBtn) backBtn.addEventListener("click", () => navigate("/"));
          return;
        }
      }
      if (!stopped) pollTimer = setTimeout(tick, POLL_MS);
    }
    tick();
  }

  function apply(state, token) {
    lastState = state;
    lastStatus = state.room.status;
    if (state.me.isHost) {
      syncClaimRequests({ code, token, claims: state.pendingClaims });
      refreshPlayersPanel();
    }
    const key = viewKey(state);
    if (key !== lastKey) {
      lastKey = key;
      renderFull(state, token);
    } else if (updater) {
      updater(state);
    }
  }

  // after an action: take the fresh state at once instead of waiting for the poll
  async function refresh() {
    try {
      apply(await hatApi.getState(code, sessionToken), sessionToken);
    } catch (e) {
      // the poll will catch up
    }
  }

  async function act(button, fn) {
    if (button) button.disabled = true;
    try {
      await fn();
      await refresh();
    } catch (e) {
      alert(e.message);
      if (button) button.disabled = false;
      refresh();
    }
  }

  // ---- the top bar ----

  function drawTopBar(host, state, token) {
    host.innerHTML = "";
    const bar = el("div", "pl-top");
    bar.appendChild(
      el(
        "div",
        "pl-me",
        `<span class="pl-me-avatar">${avatarHtml(state.me)}</span><span class="pl-me-name">${escapeHtml(state.me.name)}</span>`
      )
    );
    const toggle = el("button", "pl-menu-btn");
    toggle.type = "button";
    toggle.setAttribute("aria-label", "Меню комнаты");
    toggle.setAttribute("aria-expanded", String(menuOpen));
    toggle.textContent = "⚙️";
    toggle.addEventListener("click", () => {
      menuOpen = !menuOpen;
      drawTopBar(host, state, token);
    });
    bar.appendChild(toggle);
    host.appendChild(bar);
    if (!menuOpen) return;

    const menu = el("div", "pl-menu");
    const item = (text, onClick, className) => {
      const b = document.createElement("button");
      b.type = "button";
      if (className) b.className = className;
      b.textContent = text;
      b.addEventListener("click", onClick);
      menu.appendChild(b);
      return b;
    };
    const closeMenu = () => {
      menuOpen = false;
      drawTopBar(host, state, token);
    };

    const playing = state.room.status === "playing";
    // In the lobby the player list on the screen already does this.
    if (state.me.isHost && playing) {
      item("👥 Игроки", () => {
        closeMenu();
        openPlayersPanel({
          code,
          token,
          getState: () => lastState,
          onChanged: async () => {
            lastState = await hatApi.getState(code, token);
            lastKey = null;
            apply(lastState, token);
          },
        });
      });
    }
    const phase = state.hat && state.hat.phase;
    if (state.me.isHost && (phase === "turn_ready" || phase === "turn_running")) {
      item("⏭ Пропустить ход", async () => {
        if (!confirm("Пропустить ход без очков? Ход перейдёт следующей команде.")) return;
        closeMenu();
        try {
          await hatApi.skipTurn(code, token);
          await refresh();
        } catch (e) {
          alert(e.message);
        }
      });
    }
    if (state.me.isHost && playing && phase !== "writing") {
      item("🏁 Завершить игру", async () => {
        if (!confirm("Завершить игру и показать итоги?")) return;
        closeMenu();
        try {
          await hatApi.end(code, token);
          await refresh();
        } catch (e) {
          alert(e.message);
        }
      });
    }
    item(
      "🚪 Выйти из комнаты",
      async function () {
        this.disabled = true;
        const left = await leaveRoom(state, token, code);
        if (!left) this.disabled = false;
      },
      "danger"
    );
    // the most drastic action goes last
    if (state.me.isHost) {
      const armed = Date.now() < closeArmedUntil;
      const closeBtn = item(
        armed ? "⚠️ Точно закрыть для всех?" : "🗑 Закрыть комнату",
        async function () {
          if (Date.now() >= closeArmedUntil) {
            closeArmedUntil = Date.now() + 6000;
            drawTopBar(host, state, token);
            return;
          }
          this.disabled = true;
          try {
            await api.discardRoom(code, token);
            clearSession(code);
            navigate("/");
          } catch (e) {
            closeArmedUntil = 0;
            alert(e.message);
            this.disabled = false;
          }
        },
        "danger"
      );
      closeBtn.disabled = false;
    }
    host.appendChild(menu);
  }

  // ---- drawing a screen ----

  function renderFull(state, token) {
    teardownView();
    container.innerHTML = "";
    const page = el("div", "room-page pl-room hat-room");
    const barHost = el("div", "pl-top-host");
    page.appendChild(barHost);
    drawTopBar(barHost, state, token);
    const wrap = el("div", "screen room-screen");
    page.appendChild(wrap);
    container.appendChild(page);

    if (state.room.status === "lobby") return renderLobby(wrap, state, token);
    const hat = state.hat;
    if (!hat) return;
    if (state.room.status === "finished") return renderFinished(wrap, state, token);
    const screens = {
      writing: renderWriting,
      teams: renderTeams,
      round_intro: renderIntro,
      turn_ready: renderReady,
      turn_running: renderRunning,
      round_result: renderRoundResult,
    };
    if (screens[hat.phase]) screens[hat.phase](wrap, state, token, hat);
  }

  function renderLobby(wrap, state, token) {
    renderLobbyView(wrap, state, token, code, {
      roomPath: `/hat/r/${code}`,
      gameTitle: "Шляпа",
      showSteps: true,
      startGame: () => hatApi.start(code, token),
      notes: [`✍️ Каждый напишет по ${WORDS} слов. Играют от ${state.minPlayers} до ${state.maxPlayers} человек.`],
    });
  }

  // ---- writing the words ----

  function renderWriting(wrap, state, token, hat) {
    const w = hat.writing;
    if (w.meDone && !editingWords) return renderWordsSent(wrap, state, token, hat);

    wrap.appendChild(heading(`Напишите ${WORDS} слов`));
    wrap.appendChild(
      p(
        "tagline",
        "Только существительные, по одному слову в строке: стол, море, Гагарин. Другие игроки их не увидят, пока слова не вытянут из шляпы."
      )
    );
    const form = el("div", "hat-words");
    const inputs = [];
    for (let i = 0; i < WORDS; i++) {
      const row = el("label", "hat-word-row");
      row.innerHTML = `<span>${i + 1}</span>`;
      const input = el("input", "text-input");
      input.type = "text";
      input.maxLength = 25;
      input.placeholder = ["Например: чайник", "Например: море", "Например: Гагарин", "Например: зонт", "Например: лифт"][i];
      input.autocomplete = "off";
      input.setAttribute("autocapitalize", "none");
      input.setAttribute("autocorrect", "off");
      input.value = (w.myWords && w.myWords[i]) || "";
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          (inputs[i + 1] || send).focus();
        }
      });
      row.appendChild(input);
      inputs.push(input);
      form.appendChild(row);
    }
    wrap.appendChild(form);

    const err = el("div", "error-msg");
    wrap.appendChild(err);
    const send = el("button", "wz-cta");
    send.type = "button";
    send.textContent = "Отправить в шляпу";
    send.addEventListener("click", async () => {
      const values = inputs.map((i) => i.value.trim());
      for (const v of values) {
        const problem = checkWord(v);
        if (problem) {
          err.textContent = problem;
          return;
        }
      }
      const lower = values.map((v) => v.toLowerCase());
      if (new Set(lower).size !== lower.length) {
        err.textContent = "Слова не должны повторяться";
        return;
      }
      send.disabled = true;
      err.textContent = "";
      try {
        await hatApi.submitWords(code, token, values);
        editingWords = false;
        lastKey = null;
        await refresh();
      } catch (e) {
        err.textContent = e.message;
        send.disabled = false;
      }
    });
    wrap.appendChild(send);
    if (editingWords) {
      const back = el("button", "wz-link");
      back.type = "button";
      back.textContent = "Оставить как было";
      back.addEventListener("click", () => {
        editingWords = false;
        lastKey = null;
        renderFull(state, token);
        lastKey = viewKey(state);
      });
      wrap.appendChild(back);
    }
    setTimeout(() => inputs.find((i) => !i.value) && inputs.find((i) => !i.value).focus(), 50);
  }

  function renderWordsSent(wrap, state, token, hat) {
    const w = hat.writing;
    wrap.appendChild(heading("Слова в шляпе"));
    wrap.appendChild(hatArt({ slips: 6 }));
    wrap.appendChild(p("tagline", `Написали ${w.doneCount} из ${w.total}. Игра начнётся, когда напишут все.`));
    const bar = el("div", "wz-bar", `<i style="width:${Math.round((w.doneCount / w.total) * 100)}%"></i>`);
    wrap.appendChild(bar);

    const list = el("div", "wz-seats");
    state.players
      .filter((pl) => !pl.isDisplay)
      .forEach((pl) => {
        const done = (w.players.find((x) => x.id === pl.id) || {}).done;
        const row = el(
          "div",
          "wz-seat" + (done ? "" : " offline"),
          `<span class="wz-seat-avatar">${avatarHtml(pl)}</span>
           <span class="wz-seat-who"><span class="wz-seat-name">${escapeHtml(pl.name)}</span></span>
           <span class="wz-seat-tag${done ? " me" : ""}">${done ? "✓ написал(а)" : "пишет…"}</span>`
        );
        list.appendChild(row);
      });
    wrap.appendChild(list);

    const mine = el("div", "hat-mine");
    mine.innerHTML = `<small>Ваши слова (их видите только вы)</small><div class="hat-chips">${w.myWords
      .map((x) => `<span>${escapeHtml(x)}</span>`)
      .join("")}</div>`;
    wrap.appendChild(mine);
    const edit = el("button", "wz-link");
    edit.type = "button";
    edit.textContent = "Изменить мои слова";
    edit.addEventListener("click", () => {
      editingWords = true;
      lastKey = viewKey(state);
      renderFull(state, token);
    });
    wrap.appendChild(edit);
  }

  // ---- the teams ----

  function renderTeams(wrap, state, token, hat) {
    wrap.appendChild(heading("Шляпа перемешана"));
    wrap.appendChild(hatArt({ slips: 8, shake: true }));
    wrap.appendChild(p("tagline", `В шляпе ${hat.wordsTotal} слов. Игроки разделились на команды.`));

    const list = el("div", "hat-teams");
    hat.teams.forEach((t, i) => {
      const card = el("div", "hat-team-card" + (t.idx === hat.myTeam ? " mine" : ""));
      card.style.animationDelay = `${1.4 + i * 0.35}s`;
      card.innerHTML = `
        <small>Команда ${t.idx + 1}${t.idx === hat.myTeam ? " · ваша" : ""}</small>
        <div class="hat-team-people">${t.players
          .map((pl) => `<span class="hat-person">${avatarHtml(pl)}<b>${escapeHtml(pl.name)}</b></span>`)
          .join("")}</div>`;
      list.appendChild(card);
    });
    wrap.appendChild(list);

    if (state.me.isHost) {
      const go = el("button", "wz-cta");
      go.type = "button";
      go.textContent = "К правилам первого раунда";
      go.addEventListener("click", () => act(go, () => hatApi.advance(code, token)));
      wrap.appendChild(go);
    } else {
      wrap.appendChild(p("wz-note", "Ждём, пока хост начнёт игру…"));
    }
  }

  // ---- a round's rules ----

  function renderIntro(wrap, state, token, hat) {
    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber} из ${hat.totalRounds}`));
    wrap.appendChild(heading(hat.round.title));
    wrap.appendChild(hatArt({ small: true }));
    const rule = el("div", "hat-rule");
    rule.innerHTML = `<p>${escapeHtml(hat.round.rule)}</p><small>Нарушение: ${escapeHtml(
      hat.round.violation.toLowerCase()
    )}. Слово пропускается, минус 1 очко.</small>`;
    wrap.appendChild(rule);
    wrap.appendChild(p("tagline", `В шляпе ${hat.wordsInHat} слов. Каждый ход длится ${hat.turnSeconds} секунд.`));

    if (hat.roundNumber > 1) {
      wrap.appendChild(heading("Счёт"));
      wrap.appendChild(scoreboard(hat, { mode: "total", highlight: hat.myTeam }));
    }
    if (state.me.isHost) {
      const go = el("button", "wz-cta");
      go.type = "button";
      go.textContent = "Начать раунд";
      go.addEventListener("click", () => act(go, () => hatApi.advance(code, token)));
      wrap.appendChild(go);
    } else {
      wrap.appendChild(p("wz-note", "Ждём, пока хост начнёт раунд…"));
    }
  }

  // ---- before a turn ----

  function renderReady(wrap, state, token, hat) {
    const team = hat.teams.find((t) => t.idx === hat.currentTeam);
    const explainer = team.players.find((pl) => pl.id === hat.explainerId);
    const mineTurn = hat.myTeam === hat.currentTeam;

    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber}: ${hat.round.title}`));
    const last = lastTurnCard(hat);
    if (last) wrap.appendChild(last);

    const card = el("div", "hat-stage" + (mineTurn ? " mine" : ""));
    card.innerHTML = `
      <small>Ход команды</small>
      <b>${escapeHtml(teamNames(team))}</b>
      <div class="hat-explainer"><span class="hat-big-avatar">${avatarHtml(explainer)}</span>
        <span><small>Загадывает</small><strong>${escapeHtml(explainer.name)}${hat.isExplainer ? " (вы)" : ""}</strong></span></div>`;
    wrap.appendChild(card);

    const rule = el("div", "hat-rule slim");
    rule.innerHTML = `<small>${escapeHtml(hat.round.rule)}</small>`;
    wrap.appendChild(rule);

    if (hat.isExplainer) {
      wrap.appendChild(p("tagline", `Отвернитесь от чужих глаз: слово увидите только вы. На ход ${hat.turnSeconds} секунд.`));
      const go = el("button", "wz-cta");
      go.type = "button";
      go.textContent = "Я готов(а), начать";
      go.addEventListener("click", () => act(go, () => hatApi.startTurn(code, token)));
      wrap.appendChild(go);
    } else if (mineTurn) {
      wrap.appendChild(p("tagline", `Приготовьтесь отгадывать слова, которые будет объяснять ${explainer.name}.`));
    } else {
      wrap.appendChild(p("tagline", "Следите за нарушениями. Сейчас объясняет другая команда."));
    }
    wrap.appendChild(hatCount(hat));
  }

  function hatCount(hat) {
    const box = el("div", "hat-count");
    box.appendChild(hatArt({ small: true }));
    const text = el("span", "", `В шляпе <b>${hat.wordsInHat}</b> ${plural(hat.wordsInHat, "слово", "слова", "слов")}`);
    box.appendChild(text);
    return box;
  }

  // ---- a turn ----

  function renderRunning(wrap, state, token, hat) {
    const team = hat.teams.find((t) => t.idx === hat.currentTeam);
    const explainer = team.players.find((pl) => pl.id === hat.explainerId);
    const mineTurn = hat.myTeam === hat.currentTeam;
    // the phone's clock may differ from the server's: count from the server's
    const skew = hat.serverNow - Date.now() / 1000;
    const endsAt = hat.turnStartedAt + hat.turnSeconds - skew; // in this phone's time, seconds

    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber}: ${hat.round.title}`));
    const timer = el("div", "hat-timer");
    wrap.appendChild(timer);

    const tally = el("div", "hat-tally");
    const hatLine = el("div", "hat-hatline");

    if (hat.isExplainer) {
      const card = el("div", "hat-word");
      card.innerHTML = hat.currentWord
        ? `<small>Объясните</small><b>${escapeHtml(hat.currentWord)}</b>`
        : `<small>Шляпа пуста</small>`;
      wrap.appendChild(card);
      wrap.appendChild(el("div", "hat-rule slim", `<small>${escapeHtml(hat.round.rule)}</small>`));

      const ok = el("button", "hat-ok");
      ok.type = "button";
      ok.innerHTML = "Угадали <b>+1</b>";
      ok.addEventListener("click", () => act(ok, () => hatApi.guess(code, token)));
      const row = el("div", "hat-skips");
      const skip = el("button", "hat-skip");
      skip.type = "button";
      skip.innerHTML = "Другое слово <b>−1</b>";
      skip.addEventListener("click", () => act(skip, () => hatApi.skipWord(code, token, false)));
      const bad = el("button", "hat-skip bad");
      bad.type = "button";
      bad.innerHTML = "Нарушение <b>−1</b>";
      bad.title = hat.round.violation;
      bad.addEventListener("click", () => act(bad, () => hatApi.skipWord(code, token, true)));
      row.append(skip, bad);
      wrap.appendChild(ok);
      wrap.appendChild(row);
      wrap.appendChild(p("hint", `Нарушение: ${hat.round.violation.toLowerCase()}.`));
    } else {
      const who = el("div", "hat-stage" + (mineTurn ? " mine" : ""));
      who.innerHTML = `
        <small>${mineTurn ? "Ваша команда отгадывает" : "Ход команды"}</small>
        <b>${escapeHtml(teamNames(team))}</b>
        <div class="hat-explainer"><span class="hat-big-avatar">${avatarHtml(explainer)}</span>
          <span><small>Объясняет</small><strong>${escapeHtml(explainer.name)}</strong></span></div>`;
      wrap.appendChild(who);
      wrap.appendChild(
        p(
          "tagline",
          mineTurn
            ? "Называйте слова вслух. Угадали — загадывающий нажмёт кнопку."
            : `Следите за нарушениями: ${hat.round.violation.toLowerCase()}.`
        )
      );
    }
    wrap.appendChild(tally);
    wrap.appendChild(hatLine);

    const paintLive = (h) => {
      const t = h.turn || { guessed: [], skipped: 0, violations: 0, points: 0 };
      tally.innerHTML = `
        <div class="hat-tally-head"><b>${t.guessed.length}</b> угадано · ${t.skipped + t.violations} пропущено · <b>${signed(t.points)}</b> за ход</div>
        ${t.guessed.length ? `<div class="hat-chips">${t.guessed.map((x) => `<span>${escapeHtml(x)}</span>`).join("")}</div>` : ""}`;
      hatLine.innerHTML = `В шляпе ещё <b>${h.wordsInHat}</b> ${plural(h.wordsInHat, "слово", "слова", "слов")}`;
    };
    paintLive(hat);
    updater = (s) => {
      if (s.hat && s.hat.phase === "turn_running") paintLive(s.hat);
    };

    endingTurn = false;
    const drawTimer = () => {
      const left = Math.max(0, endsAt - Date.now() / 1000);
      timer.textContent = left > 0 ? String(Math.ceil(left)) : "Время!";
      timer.classList.toggle("low", left <= 10 && left > 0);
      timer.classList.toggle("out", left <= 0);
      if (left <= 0 && hat.isExplainer && !endingTurn) {
        endingTurn = true;
        // the explainer's phone closes the turn; if it fails, the server does it a few seconds later
        hatApi
          .endTurn(code, token)
          .catch(() => {})
          .then(refresh);
      }
    };
    drawTimer();
    timers.push(setInterval(drawTimer, 200));
  }

  // ---- between rounds ----

  function renderRoundResult(wrap, state, token, hat) {
    const last = hat.roundNumber >= hat.totalRounds;
    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber} из ${hat.totalRounds}`));
    wrap.appendChild(heading(last ? "Все раунды сыграны" : "Раунд сыгран"));
    wrap.appendChild(hatArt({ small: true }));
    const lt = lastTurnCard(hat);
    if (lt) wrap.appendChild(lt);
    wrap.appendChild(el("h3", "hat-h3", "За этот раунд"));
    wrap.appendChild(scoreboard(hat, { mode: "round", highlight: hat.myTeam }));
    wrap.appendChild(el("h3", "hat-h3", "Всего"));
    wrap.appendChild(scoreboard(hat, { mode: "total", highlight: hat.myTeam }));

    if (state.me.isHost) {
      const go = el("button", "wz-cta");
      go.type = "button";
      go.textContent = last ? "Показать итоги игры" : `К правилам раунда ${hat.roundNumber + 1}`;
      go.addEventListener("click", () => act(go, () => hatApi.advance(code, token)));
      wrap.appendChild(go);
    } else {
      wrap.appendChild(p("wz-note", "Ждём, пока хост продолжит…"));
    }
  }

  // ---- the end ----

  function renderFinished(wrap, state, token) {
    const hat = state.hat;
    wrap.innerHTML = `<h1 class="logo">🏆 Игра окончена!</h1>`;
    const best = Math.max(...hat.teams.map((t) => t.score));
    const winners = hat.teams.filter((t) => t.score === best);
    const banner = el("div", "winner-banner hat-winners");
    banner.innerHTML = `${winners.map(teamAvatars).join("")}<div>Победители: <b>${escapeHtml(
      winners.map(teamNames).join(" и ")
    )}</b><small>${best} ${plural(best, "очко", "очка", "очков")}</small></div>`;
    wrap.appendChild(banner);
    wrap.appendChild(scoreboard(hat, { mode: "total", highlight: hat.myTeam }));

    const home = el("button", "wz-cta");
    home.type = "button";
    home.textContent = "На главную";
    home.addEventListener("click", async () => {
      home.disabled = true;
      const left = await leaveFinishedRoom(state, token, code);
      if (!left) home.disabled = false;
    });
    wrap.appendChild(home);
  }
}
