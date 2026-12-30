import { api, authApi, hatApi } from "../../api.js";
import { loadSession, saveSession, clearSession, getDeviceId } from "../../storage.js";
import { pickTestPlayer, testJoinMode } from "../../devTools.js";
import { renderLobbyView } from "../../lobby.js";
import { mountWizardFrame } from "../../wizard.js";
import { navigate } from "../../router.js";
import { createAvatarPicker, avatarHtml, parseAvatarValue } from "../../avatarPicker.js";
import { escapeHtml } from "../../utils.js";
import { secretBanner, SECRET_TEXTS } from "../../secretBanner.js";
import { renderSeatClaim } from "../../seatClaim.js";
import {
  clearClaimRequests,
  closePlayersPanel,
  refreshPlayersPanel,
  syncClaimRequests,
} from "../../hostTools.js";
import { hatArt } from "./hatArt.js";
import { drawGameBar, endBanner, showGoneScreen, watchDepartures, closeGameMenu, gameMenuIsOpen } from "../../gameMenu.js";
import { openBottomSheet } from "../../swipeSheet.js";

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
  if (team.name) return team.name;
  const names = team.players.map((pl) => (pl.left ? `${pl.name} (вышел)` : pl.name));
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
    const row = el("div", "hat-board-row" + (t.idx === highlight ? " mine" : "") + (t.frozen ? " hat-frozen" : ""));
    const rounds = [1, 2, 3]
      .filter((r) => t.roundScores[String(r)] !== undefined)
      .map((r) => `Р${r} ${signed(t.roundScores[String(r)])}`)
      .join(" · ");
    row.innerHTML = `
      <span class="hat-rank">${MEDALS[rank] && value(t) > 0 ? MEDALS[rank] : rank}</span>
      ${teamAvatars(t)}
      <span class="hat-board-who"><b>${escapeHtml(teamNames(t))}</b>${
        mode === "total" && rounds ? `<small>${rounds}</small>` : ""
      }${t.frozen ? "<small>распалась, больше не ходит</small>" : ""}</span>
      <span class="hat-board-points">${value(t)}</span>
    `;
    list.appendChild(row);
  });
  return list;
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
  closeGameMenu();
  let pollTimer = null;
  let stopped = false;
  let lastState = null;
  let rebalanceEl = null; // the pause card for a player left alone in a pair
  let rebalanceSheet = null;
  let rebalanceKey = "";
  let lastStatus = null;
  let sessionToken = null;
  let lastKey = null;
  let updater = null;
  let editingWords = false; // a player who already sent words changes them
  let timers = [];
  let endingTurn = false;
  let flashTimer = null;

  // 3A: a brief center overlay every time a word's outcome changes the tally.
  // Shown to everyone except the explainer (who already knows they tapped).
  function flash(kind, main, sub) {
    if (flashTimer) {
      clearTimeout(flashTimer);
      flashTimer = null;
    }
    const old = document.querySelector(".hat-flash");
    if (old) old.remove();
    const node = document.createElement("div");
    node.className = "hat-flash " + kind;
    node.innerHTML = `<div class="hat-flash-card"><b>${main}</b>${sub ? `<small>${escapeHtml(sub)}</small>` : ""}</div>`;
    container.appendChild(node);
    flashTimer = setTimeout(() => {
      node.remove();
      flashTimer = null;
    }, 1400);
  }

  function teardownView() {
    timers.forEach((id) => clearInterval(id));
    timers = [];
    updater = null;
    if (flashTimer) {
      clearTimeout(flashTimer);
      flashTimer = null;
    }
    const old = document.querySelector(".hat-flash");
    if (old) old.remove();
  }

  function stop() {
    stopped = true;
    if (pollTimer) clearTimeout(pollTimer);
    teardownView();
    clearClaimRequests();
    closePlayersPanel();
    document.removeEventListener("click", closeMenuOnOutsideTap);
    closeRebalance();
  }

  // A tap anywhere outside the open menu closes it.
  function closeMenuOnOutsideTap(e) {
    if (!gameMenuIsOpen()) return;
    if (e.target.closest(".pl-menu") || e.target.closest(".pl-menu-btn")) return;
    closeGameMenu();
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
      title: `Игра ${code}`,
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
        if (e.removed) {
          teardownView();
          closeRebalance();
          if (showGoneScreen(container, code, e)) return;
        }
        // Only a definitive "you're not in this room" ends the session —
        // a dropped connection has no e.status and just retries next tick.
        if (e.status === 401 || e.status === 403 || e.status === 404) {
          clearSession(code);
          teardownView();
          container.innerHTML = `<div class="screen center-screen"><p class="error-msg">${escapeHtml(
            lastStatus === "finished" ? "Игра завершена" : e.message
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
    watchDepartures(state, code);
    syncRebalance(state, token);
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
    const hat = state.hat;
    const playing = state.room.status === "playing";
    const extraItems = [];
    const phase = hat && hat.phase;
    if (state.room.together && !state.me.isDisplay) {
      extraItems.push({
        text: "📺 Ссылка для ТВ-экрана",
        run: () => navigator.clipboard.writeText(`${window.location.origin}/hat/r/${code}/display`).catch(() => {}),
      });
    }
    if (state.me.isHost && playing && (phase === "turn_ready" || phase === "turn_running")) {
      extraItems.push({
        text: "⏭ Пропустить ход",
        run: async () => {
          if (!confirm("Пропустить ход без очков? Ход перейдёт следующей команде.")) return;
          try {
            await hatApi.skipTurn(code, token);
            await refresh();
          } catch (e) {
            alert(e.message);
          }
        },
      });
    }
    // after the teams are drawn: who would be left alone in a pair if I went
    let hatPartner = null;
    if (hat && phase !== "writing" && hat.myTeam !== null && hat.myTeam !== undefined) {
      const mine = (hat.teams || []).find((t) => t.idx === hat.myTeam);
      if (mine && mine.players.length === 2) hatPartner = (mine.players.find((pl) => pl.id !== state.me.id) || {}).name || null;
    }
    drawGameBar(host, {
      gameType: "hat",
      code,
      token,
      state,
      roundText: hat && hat.roundNumber ? `Раунд ${hat.roundNumber} из ${hat.totalRounds}` : null,
      getState: () => lastState,
      onChanged: async () => {
        lastState = await hatApi.getState(code, token);
        lastKey = null;
        apply(lastState, token);
      },
      endGame: () => hatApi.end(code, token),
      extraItems,
      hatPartner,
    });
  }

  // ---- a player was left alone in a pair ----

  function closeRebalance() {
    if (rebalanceEl) rebalanceEl.remove();
    rebalanceEl = null;
    if (rebalanceSheet) rebalanceSheet.close();
    rebalanceSheet = null;
    rebalanceKey = "";
  }

  function teamLabel(t) {
    return t.name || teamNames({ name: null, players: (t.players || []).map((n) => ({ name: n })) });
  }

  // The host picks the team; the others just see that the game waits.
  function syncRebalance(state, token) {
    const rb = state.hat && state.room.status === "playing" ? state.hat.rebalance : null;
    if (!rb) {
      closeRebalance();
      return;
    }
    const key = `${rb.playerId}`;
    if (key !== rebalanceKey) {
      closeRebalance();
      rebalanceKey = key;
    }
    if (!rebalanceEl) {
      rebalanceEl = el("div", "hat-pause hat-pause-bar");
      document.body.appendChild(rebalanceEl);
    }
    if (state.me.isHost) {
      rebalanceEl.innerHTML = `<b>${escapeHtml(rb.name)} остался без напарника</b><span>Игра ждёт вашего выбора</span>`;
      const btn = el("button", "gm-btn primary");
      btn.type = "button";
      btn.textContent = "Выбрать команду";
      btn.addEventListener("click", () => openRebalanceSheet(state, token));
      rebalanceEl.appendChild(btn);
      if (!rebalanceSheet && !rebalanceEl.__asked) {
        rebalanceEl.__asked = true;
        openRebalanceSheet(state, token);
      }
    } else {
      rebalanceEl.textContent = `Пауза: ждём, пока ведущий выберет команду для ${rb.name}`;
    }
  }

  function openRebalanceSheet(state, token) {
    if (rebalanceSheet) return;
    const rb = state.hat.rebalance;
    let chosen = null;
    rebalanceSheet = openBottomSheet({
      title: `${rb.name} остался без напарника`,
      onClose: () => {
        rebalanceSheet = null;
      },
      build: (content, close) => {
        content.appendChild(p("gm-sheet-text", `В какую команду перевести ${rb.name}? Игра подождёт вашего выбора.`));
        const list = el("div", "rb-list");
        const buttons = [];
        rb.options.forEach((t) => {
          const b = el("button", "rb-team");
          b.type = "button";
          b.innerHTML = `<span>${escapeHtml(teamLabel(t))}<small>${t.players.map(escapeHtml).join(", ")}</small></span><b>${t.score} ${plural(
            t.score,
            "очко",
            "очка",
            "очков"
          )}</b>`;
          b.addEventListener("click", () => {
            chosen = t.idx;
            buttons.forEach((x) => x.classList.toggle("chosen", x === b));
            go.disabled = false;
          });
          buttons.push(b);
          list.appendChild(b);
        });
        content.appendChild(list);
        if (rb.oldTeam) {
          content.appendChild(
            p(
              "rb-note",
              `Очки прежней команды «${teamLabel(rb.oldTeam)}» (${rb.oldTeam.score}) останутся в таблице. Дальше она не ходит.`
            )
          );
        }
        const go = el("button", "gm-btn primary");
        go.type = "button";
        go.disabled = true;
        go.textContent = `Перевести ${rb.name}`;
        go.addEventListener("click", async () => {
          go.disabled = true;
          try {
            await hatApi.rebalance(code, token, rb.playerId, chosen);
            close();
            await refresh();
          } catch (e) {
            alert(e.message);
            go.disabled = false;
          }
        });
        content.appendChild(go);
      },
    });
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
      turn_result: renderTurnResult,
      round_result: renderRoundResult,
    };
    if (screens[hat.phase]) screens[hat.phase](wrap, state, token, hat);
  }

  function renderLobby(wrap, state, token) {
    renderLobbyView(wrap, state, token, code, {
      roomPath: `/hat/r/${code}`,
      gameTitle: "Шляпа",
      gameType: "hat",
      showSteps: false,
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
    const secret = secretBanner(code, SECRET_TEXTS.hat);
    if (secret) wrap.appendChild(secret);
    const form = el("div", "hat-words");
    const inputs = [];
    for (let i = 0; i < WORDS; i++) {
      const row = el("label", "hat-word-row");
      row.innerHTML = `<span>${i + 1}</span>`;
      const input = el("input", "text-input");
      input.type = "text";
      input.maxLength = 25;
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

  const TEAM_NAME_IDEAS = [
    "Шустрые хомяки", "Тихие омуты", "Команда мечты", "Хитрые лисы", "Громкие совы", "Весёлые пингвины",
    "Ночные пельмени", "Дикие капибары", "Сладкая парочка", "Ленивые гепарды", "Отчаянные ёжики", "Звёздные коты",
  ];

  function renderTeams(wrap, state, token, hat) {
    wrap.appendChild(heading("Шляпа перемешана"));
    wrap.appendChild(hatArt({ slips: 8, shake: true }));
    wrap.appendChild(p("tagline", `В шляпе ${hat.wordsTotal} слов. Игроки разделились на команды: назовите свою.`));

    const list = el("div", "hat-teams");
    const titles = {};
    hat.teams.forEach((t, i) => {
      const mine = t.idx === hat.myTeam;
      const card = el("div", "hat-team-card" + (mine ? " mine" : ""));
      card.style.animationDelay = `${1.4 + i * 0.35}s`;
      card.innerHTML = `
        <small>Команда ${t.idx + 1}${mine ? " · ваша" : ""}</small>
        <b class="hat-team-title">${t.name ? escapeHtml(t.name) : ""}</b>
        <div class="hat-team-people">${t.players
          .map((pl) => `<span class="hat-person">${avatarHtml(pl)}<b>${escapeHtml(pl.name)}</b></span>`)
          .join("")}</div>`;
      titles[t.idx] = card.querySelector(".hat-team-title");
      if (mine) {
        const row = el("div", "hat-name-row");
        const input = el("input", "text-input");
        input.type = "text";
        input.maxLength = 24;
        input.placeholder = "Название команды";
        input.autocomplete = "off";
        input.value = t.name || "";
        const note = el("small", "hat-name-note", "");
        const save = async () => {
          const value = input.value.trim();
          if (value === (t.name || "")) return;
          try {
            await hatApi.teamName(code, token, value);
            t.name = value || null;
            titles[t.idx].textContent = value;
            note.textContent = value ? "Сохранено ✓" : "";
          } catch (e) {
            note.textContent = e.message;
          }
        };
        input.addEventListener("blur", save);
        input.addEventListener("keydown", (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            input.blur();
          }
        });
        const dice = el("button", "hat-dice");
        dice.type = "button";
        dice.textContent = "🎲 Случайное название";
        dice.addEventListener("click", () => {
          const taken = new Set(hat.teams.map((x) => x.name));
          const pool = TEAM_NAME_IDEAS.filter((n) => !taken.has(n));
          const pick = (pool.length ? pool : TEAM_NAME_IDEAS)[Math.floor(Math.random() * (pool.length || TEAM_NAME_IDEAS.length))];
          input.value = pick;
          save();
        });
        row.append(input, dice, note);
        card.appendChild(row);
      }
      list.appendChild(card);
    });
    wrap.appendChild(list);
    // other teams' names appear as they are typed in; our own box is left alone
    updater = (s) => {
      if (!s.hat || s.hat.phase !== "teams") return;
      s.hat.teams.forEach((t) => {
        if (t.idx !== s.hat.myTeam && titles[t.idx]) titles[t.idx].textContent = t.name || "";
      });
    };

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

  const ROUND_ICONS = ["💬", "🙌", "☝️"];

  function renderIntro(wrap, state, token, hat) {
    const box = el("div", "hat-intro");
    box.innerHTML = `
      <div class="hat-intro-kicker">РАУНД ИЗ ${hat.totalRounds}</div>
      <div class="hat-intro-num">${hat.roundNumber}</div>
      <div class="hat-intro-title">${ROUND_ICONS[hat.roundNumber - 1] || "🎩"} ${escapeHtml(hat.round.title)}</div>
      <p class="hat-intro-rule">${escapeHtml(hat.round.rule)}</p>
      <p class="hat-intro-bad">Нарушение: ${escapeHtml(hat.round.violation.toLowerCase())}. Слово пропускается, минус 1 очко.</p>
      <div class="hat-chips"><span>⏱ ${hat.turnSeconds} сек на ход</span><span>🎩 ${hat.wordsInHat} ${plural(hat.wordsInHat, "слово", "слова", "слов")}</span></div>`;
    wrap.appendChild(box);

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
  // The word is explained to one teammate: a pair "explainer -> guesser".

  function pairOf(hat) {
    const team = hat.teams.find((t) => t.idx === hat.currentTeam);
    const explainer = team.players.find((pl) => pl.id === hat.explainerId);
    const guesser = team.players.find((pl) => pl.id === hat.guesserId) || null;
    return { team, explainer, guesser };
  }

  function renderReady(wrap, state, token, hat) {
    const { team, explainer, guesser } = pairOf(hat);
    const mineTurn = hat.myTeam === hat.currentTeam;
    const gName = guesser ? guesser.name : "команде";
    const faceOf = (pl, cls) =>
      `<span class="hat-big-avatar xl ${cls}">${pl ? avatarHtml(pl) : "👥"}</span>`;

    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber}: ${hat.round.title}`));
    const card = el("div", "hat-turn");
    if (hat.isExplainer) {
      card.innerHTML = `
        <small>Ваш ход</small>
        <h2>Объясняете</h2>
        ${faceOf(guesser, "ex")}
        <b>${escapeHtml(gName)}</b>
        <span>${guesser ? "будет отгадывать ваше слово" : "будет отгадывать ваши слова"}</span>`;
    } else if (hat.isGuesser) {
      card.innerHTML = `
        <small>Ваша очередь угадывать</small>
        <h2>Отгадываете</h2>
        ${faceOf(explainer, "gu")}
        <b>${escapeHtml(explainer.name)}</b>
        <span>объясняет вам слово</span>`;
    } else {
      card.innerHTML = `
        <small>${mineTurn ? "Играет ваша команда" : "Сейчас играют"}</small>
        <div class="hat-turn-pair">${faceOf(explainer, "")}${guesser ? faceOf(guesser, "") : ""}</div>
        <b>${escapeHtml(teamNames(team))}</b>
        <span>${escapeHtml(explainer.name)} объясняет${guesser ? `, ${escapeHtml(guesser.name)} отгадывает` : ""}</span>`;
    }
    wrap.appendChild(card);

    if (hat.isExplainer) {
      wrap.appendChild(el("div", "hat-rule slim", `<small>${escapeHtml(hat.round.rule)} · ${hat.turnSeconds} сек</small>`));
      const go = el("button", "wz-cta");
      go.type = "button";
      go.textContent = "Начать ход";
      go.addEventListener("click", () => act(go, () => hatApi.startTurn(code, token)));
      wrap.appendChild(go);
      wrap.appendChild(p("hint", "Спрячьте экран от остальных: на нём будет слово."));
    } else if (hat.isGuesser) {
      wrap.appendChild(p("wz-note", "Слушайте и называйте ответ вслух."));
    } else if (mineTurn) {
      wrap.appendChild(p("wz-note", "Ваша очередь придёт позже."));
    } else {
      wrap.appendChild(p("wz-note", "Заметите нарушение, отметьте его кнопкой во время хода."));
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
  // Explainer: the word and one big "Угадано". Guesser: who explains + slips.
  // Everyone else: who plays, the tally, and the violation button.
  function renderRunning(wrap, state, token, hat) {
    const { team, explainer, guesser } = pairOf(hat);
    const mineTurn = hat.myTeam === hat.currentTeam;
    // the phone's clock may differ from the server's: count from the server's
    const skew = hat.serverNow - Date.now() / 1000;
    const endsAt = hat.turnStartedAt + hat.turnSeconds - skew; // in this phone's time, seconds
    const gName = guesser ? guesser.name : "команде";

    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber}: ${hat.round.title}`));
    const timer = el("div", "hat-timer");
    wrap.appendChild(timer);
    const live = el("div", "hat-live");
    let violationBtn = null;

    const backLine = (t) => {
      const lb = t.lastBack;
      if (!lb) return "";
      const why =
        lb.kind === "violation"
          ? `нарушение${lb.note ? `: отметили ${escapeHtml(lb.note)}` : ""}`
          : `${escapeHtml(explainer.name)} вернул(а) слово`;
      return `<div class="hat-journal"><b>−1</b> · 🎩 слово вернулось в шляпу<small>${why}</small></div>`;
    };
    const slips = (n) =>
      `<div class="hat-paper-row">${"📜".repeat(Math.min(n, 12))}${n > 12 ? `<span>+${n - 12}</span>` : ""}${
        n === 0 ? `<span class="hat-paper-empty">пока пусто</span>` : ""
      }</div>`;

    let paintLive;
    if (hat.isExplainer) {
      wrap.appendChild(el("div", "hat-tag-line", `Вы объясняете: ${escapeHtml(gName)} отгадывает`));
      const card = el("div", "hat-word");
      card.innerHTML = hat.currentWord
        ? `<small>Объясните</small><b>${escapeHtml(hat.currentWord)}</b>`
        : `<small>Шляпа пуста</small>`;
      wrap.appendChild(card);
      wrap.appendChild(el("div", "hat-rule slim", `<small>${escapeHtml(hat.round.rule)}</small>`));
      const ok = el("button", "hat-ok");
      ok.type = "button";
      ok.innerHTML = "✓ Угадано <b>+1</b>";
      ok.addEventListener("click", () => act(ok, () => hatApi.guess(code, token)));
      const back = el("button", "hat-skip wide");
      back.type = "button";
      back.innerHTML = "🎩 Вернуть слово в шляпу <b>−1</b>";
      back.addEventListener("click", () => act(back, () => hatApi.skipWord(code, token, false)));
      wrap.append(ok, back);
      if (hat.roundNumber === 1) {
        // round 1 only: a word that may break the rules is set aside, the host decides after the turn
        const bad = el("button", "hat-skip wide hat-bad");
        bad.type = "button";
        bad.textContent = "🚫 Плохое слово (отложить)";
        bad.addEventListener("click", () => act(bad, () => hatApi.badWord(code, token)));
        wrap.appendChild(bad);
      }
      wrap.appendChild(live);
      paintLive = (h) => {
        const t = h.turn || { guessed: [], points: 0 };
        live.innerHTML = `<div class="hat-tally">Угадано <b>${t.guessed.length}</b> · за ход <b>${signed(t.points)}</b></div>${backLine(t)}`;
      };
    } else if (hat.isGuesser) {
      const who = el("div", "hat-who");
      who.innerHTML = `<div class="hat-who-face"><span class="hat-big-avatar xl">${avatarHtml(explainer)}</span><i>📣</i></div>
        <b>${escapeHtml(explainer.name)}</b><small>объясняет вам слово</small>`;
      wrap.appendChild(who);
      wrap.appendChild(el("div", "hat-role-caption", "ВЫ ОТГАДЫВАЕТЕ"));
      wrap.appendChild(el("div", "hat-role-line"));
      wrap.appendChild(live);
      paintLive = (h) => {
        const t = h.turn || { guessed: [], points: 0 };
        const n = t.guessed.length;
        live.innerHTML = `${slips(n)}<div class="hat-tally">Угадано <b>${n}</b> ${plural(n, "слово", "слова", "слов")}</div>${backLine(t)}`;
      };
    } else {
      const box = el("div", "hat-outline" + (mineTurn ? " mine" : ""));
      box.innerHTML = `<small>${mineTurn ? "Играет ваша команда" : "Играет команда"}</small>
        <b>${escapeHtml(teamNames(team))}</b>
        <div class="hat-outline-pair">🗣 ${escapeHtml(explainer.name)} объясняет → 👂 ${escapeHtml(gName)} отгадывает</div>`;
      wrap.appendChild(box);
      const v = hat.violation || {};
      wrap.appendChild(
        el("div", "hat-watch", v.canVote ? "👀 Вы следите за нарушениями" : "Ждём, пока пара доиграет ход")
      );
      wrap.appendChild(live);
      if (v.canVote) {
        violationBtn = el("button", "hat-violation");
        violationBtn.type = "button";
        violationBtn.addEventListener("click", () => act(violationBtn, () => hatApi.violation(code, token)));
        wrap.appendChild(violationBtn);
      }
      paintLive = (h) => {
        const t = h.turn || { guessed: [], skipped: 0, violations: 0 };
        live.innerHTML = `<div class="hat-score-row">
            <div><b>${t.guessed.length}</b>угадано</div>
            <div><b>${t.skipped}</b>пропуск</div>
            <div><b>${t.violations}</b>нарушений</div></div>${backLine(t)}`;
        if (violationBtn && h.violation) {
          violationBtn.disabled = h.violation.voted;
          violationBtn.innerHTML = `⚠ Нарушение<small>${
            h.violation.voted ? "вы отметили · " : ""
          }нужно голосов: ${h.violation.votes} из ${h.violation.need}</small>`;
        }
      };
    }

    // 3A: remember the tally we last showed, so a guessed word can flash +1
    // for everyone except the explainer (who already knows they tapped).
    let lastTally = null;
    const paint = (h) => {
      paintLive(h);
      const t = h.turn || { guessed: [] };
      const prev = lastTally;
      lastTally = t.guessed.length;
      if (!h.isExplainer && prev !== null && t.guessed.length > prev) {
        const delta = t.guessed.length - prev;
        flash("ok", delta > 1 ? `+${delta}` : "+1", "угадано");
      }
    };
    paint(hat);
    updater = (s) => {
      if (s.hat && s.hat.phase === "turn_running") paint(s.hat);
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

  // Words set aside in round 1. The host marks each one (normal / bad + why);
  // everybody else sees the marks without the buttons.
  const REVIEW_REASONS = [
    ["proper", "Имя собственное"],
    ["not_noun", "Не существительное"],
    ["invented", "Выдуманное"],
  ];

  function renderReview(hat, token) {
    const box = el("div", "hat-review");
    const paint = (h) => {
      const r = h.review;
      if (!r) return;
      box.innerHTML = "";
      box.appendChild(
        el(
          "div",
          "hat-review-intro",
          `🔍 Есть подозрение, что ${r.words.length === 1 ? "это слово написано" : "эти слова написаны"} не по правилам (имя собственное, не существительное или выдуманное). Если хост подтвердит, слово исключится из шляпы навсегда.`
        )
      );
      r.words.forEach((w) => {
        const bad = w.verdict !== "normal";
        const card = el("div", "hat-review-card" + (bad ? " bad" : ""));
        card.innerHTML = `<b>${escapeHtml(w.text)}</b>${w.author ? `<small>✍ ${escapeHtml(w.author)}</small>` : ""}`;
        const seg = el("div", "hat-seg");
        const mk = (label, verdict, on) => {
          const b = el("button", "hat-seg-btn" + (on ? " on" : ""));
          b.type = "button";
          b.textContent = label;
          if (r.canReview) b.addEventListener("click", () => act(b, () => hatApi.reviewWord(code, token, w.id, verdict)));
          else b.disabled = true;
          return b;
        };
        seg.append(mk("Нормальное", "normal", !bad), mk("Плохое", "bad", bad));
        card.appendChild(seg);
        if (bad) {
          const chips = el("div", "hat-reasons");
          REVIEW_REASONS.forEach(([key, label]) => {
            const c = el("button", "hat-chip" + (w.verdict === key ? " on" : ""));
            c.type = "button";
            c.textContent = label;
            if (r.canReview) c.addEventListener("click", () => act(c, () => hatApi.reviewWord(code, token, w.id, key)));
            else c.disabled = true;
            chips.appendChild(c);
          });
          card.appendChild(chips);
        }
        box.appendChild(card);
      });
      const out = r.words.filter((w) => w.verdict !== "normal").length;
      box.appendChild(el("div", "hat-review-sum", `Исключить: <b>${out}</b> · вернуть в шляпу: <b>${r.words.length - out}</b>`));
    };
    paint(hat);
    updater = (s) => {
      if (s.hat && s.hat.phase === "turn_result") paint(s.hat);
    };
    return box;
  }

  // ---- after a turn (Variant C: dedicated interstitial screen) ----
  // The host's "Далее" is what releases everyone to the next turn (or, when
  // the hat is empty, to the round's overall results). Non-hosts see a note
  // with the team whose turn is next.
  function renderTurnResult(wrap, state, token, hat) {
    const lt = hat.lastTurn;
    if (!lt) {
      // Server should always set last_turn_json on TURN_RESULT; if it's
      // missing (mid-migration or a hand-crafted DB), fall back to the
      // host's plain "Далее" so the game can continue.
      if (state.me.isHost) {
        const go = el("button", "wz-cta");
        go.type = "button";
        go.textContent = "Далее";
        go.addEventListener("click", () => act(go, () => hatApi.advance(code, token)));
        wrap.appendChild(go);
      } else {
        wrap.appendChild(p("wz-note", "Ждём, пока хост продолжит…"));
      }
      return;
    }
    const finishedTeam = hat.teams.find((t) => t.idx === lt.teamIdx);
    const roundOver = hat.wordsInHat === 0;
    const delta = lt.points;
    const deltaClass = delta > 0 ? "pos" : delta < 0 ? "neg" : "zero";
    const kicker =
      lt.reason === "skipped"
        ? "Ход пропущен"
        : roundOver
        ? "Последний ход раунда"
        : "Ход завершён";

    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber}: ${hat.round.title}`));
    const card = el("div", "hat-turn-result");
    card.innerHTML = `
      <div class="kicker">${kicker}</div>
      <div class="delta ${deltaClass}">${signed(delta)}</div>
      <div class="team">
        ${teamAvatars(finishedTeam)}
        <b>${escapeHtml(finishedTeam ? teamNames(finishedTeam) : "")}</b>
      </div>
      <div class="stats"><b>${lt.guessed.length}</b> угадано · <b>${lt.skipped}</b> пропуск · <b>${lt.violations}</b> нарушений</div>`;
    wrap.appendChild(card);

    const hasReview = !!(hat.review && hat.review.words.length);
    if (hasReview) wrap.appendChild(renderReview(hat, token));
    if (state.me.isHost) {
      const go = el("button", "wz-cta");
      go.type = "button";
      go.textContent = hasReview ? "Подтвердить и дальше" : roundOver ? "Показать итоги раунда" : "Далее →";
      go.addEventListener("click", () => act(go, () => hatApi.advance(code, token)));
      wrap.appendChild(go);
    } else {
      const nextTeam = hat.teams.find((t) => t.idx === hat.currentTeam);
      wrap.appendChild(
        p(
          "wz-note",
          roundOver
            ? "Ждём, пока хост покажет итоги…"
            : `Ждём, пока хост начнёт ход команды ${nextTeam ? teamNames(nextTeam) : "…"}`
        )
      );
    }
  }

  // ---- between rounds ----

  function renderRoundResult(wrap, state, token, hat) {
    const last = hat.roundNumber >= hat.totalRounds;
    wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber} из ${hat.totalRounds}`));
    wrap.appendChild(heading(last ? "Все раунды сыграны" : "Раунд сыгран"));
    wrap.appendChild(hatArt({ small: true }));
    // No per-turn summary here — each turn had its own turn_result screen.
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
    const endNote = endBanner(state);
    if (endNote) wrap.appendChild(endNote);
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
