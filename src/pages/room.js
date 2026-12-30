import { rematchButton, followRematch } from "../onlineUi.js";
import { api, authApi } from "../api.js";
import { loadSession, saveSession, clearSession, getDeviceId } from "../storage.js";
import { navigate } from "../router.js";
import { sameSig, forgetSig } from "../renderGuard.js";
import { createAvatarPicker, avatarHtml, parseAvatarValue } from "../avatarPicker.js";
import { avatarWithBadge, decorateScoreRow, friendCtx, withRelations } from "../friendBadges.js";
import { escapeHtml } from "../utils.js";
import { secretBanner, SECRET_TEXTS } from "../secretBanner.js";
import { mountWizardFrame } from "../wizard.js";
import { pickTestPlayer, testJoinMode } from "../devTools.js";
import { renderSeatClaim } from "../seatClaim.js";
import { renderLobbyView } from "../lobby.js";
import {
  clearClaimRequests,
  closePlayersPanel,
  refreshPlayersPanel,
  syncClaimRequests,
} from "../hostTools.js";
import { drawGameBar, endBanner, leftMark, showGoneScreen, watchDepartures, closeGameMenu, gameMenuIsOpen } from "../gameMenu.js";

const POLL_MS = 1500;

// Shared by the persistent "Выйти из комнаты" button and the final-results
// screen's "На главную". Anonymous play has no account to resume a room
// from, so for the host specifically, leaving really does mean losing it
// for good — hence the confirmation, and the room is discarded right then
// since there's no other way back into it anyway. A logged-in host's room
// stays — that's the whole point of being able to resume it later via
// "Вернуться в комнату" — so no prompt and no discard call for them.
// Returns whether the user actually left (so a caller can re-enable its
// button on cancel).
// The game is over and its results have been seen: the host leaving closes the
// room for good (so it never lingers in anybody's list); anyone else just goes.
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


export function mountRoomPage(container, code, opts) {
  closeGameMenu();
  // контейнер мог остаться с прошлым экраном игры: подпись «ничего не изменилось» от него не годится
  forgetSig(container);
  const asDisplay = Boolean(opts && opts.asDisplay);
  let pollTimer = null;
  let lastAnsweringKey = null;
  let stopped = false;
  let lastStatus = null;
  let prevStatus = null; // the status this screen drew last time
  let lastState = null;
  let lastView = null; // { state, token } of the latest render, for redrawing the top bar

  // A tap anywhere outside the open menu closes it.
  function closeMenuOnOutsideTap(e) {
    if (!gameMenuIsOpen()) return;
    if (e.target.closest(".pl-menu") || e.target.closest(".pl-menu-btn")) return;
    closeGameMenu();
    const host = document.querySelector(".pl-top-host");
    if (host && lastView) drawTopBar(host);
  }
  document.addEventListener("click", closeMenuOnOutsideTap);

  function stop() {
    stopped = true;
    stopDrumIntro();
    if (pollTimer) clearTimeout(pollTimer);
    document.removeEventListener("click", closeMenuOnOutsideTap);
    clearClaimRequests();
    closePlayersPanel();
  }
  window.addEventListener("vecherinka:navigate", stop, { once: true });

  const session = loadSession(code);
  if (session) {
    startPolling(session.token);
  } else if (asDisplay) {
    joinAsDisplay();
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

  async function joinAsDisplay() {
    container.innerHTML = `<div class="screen center-screen"><p>Подключаем экран...</p></div>`;
    try {
      const res = await api.joinRoom(code, { name: "Экран", isDisplay: true });
      saveSession(code, { token: res.token, playerId: res.playerId });
      startPolling(res.token);
    } catch (e) {
      container.innerHTML = `<div class="screen center-screen"><p class="error-msg">${e.message}</p></div>`;
    }
  }

  async function renderJoinForm() {
    const body = mountWizardFrame(container, {
      current: 1,
      total: 0,
      title: `Игра ${code}`,
      onBack: () => navigate("/"),
    });
    const form = document.createElement("div");
    form.className = "wz-form";
    body.appendChild(form);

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
      body.innerHTML = "";
      if (roomStatus === "final_results" || roomStatus === "finished") {
        const done = document.createElement("p");
        done.className = "wz-note";
        done.textContent = "Эта игра уже завершена.";
        body.appendChild(done);
        return;
      }
      let seats = [];
      try {
        seats = (await api.getSeats(code)).seats;
      } catch (e) {
        // fall through with an empty list
      }
      renderSeatClaim(body, {
        code,
        seats,
        onApproved: (token) => startPolling(token),
        onBack: () => navigate("/"),
      });
      return;
    }

    let profile = null;
    try {
      const session = await authApi.session();
      if (session.authenticated && session.profileComplete) profile = session;
    } catch (e) {
      // guest — a blank form
    }

    const nameLabel = document.createElement("label");
    nameLabel.className = "wz-field";
    nameLabel.innerHTML = `<span>Как вас зовут?</span>`;
    const nameInput = document.createElement("input");
    nameInput.className = "text-input";
    nameInput.placeholder = "Ваше имя";
    nameInput.maxLength = 20;
    nameInput.autocomplete = "nickname";
    if (profile) nameInput.value = profile.name;
    nameLabel.appendChild(nameInput);

    const avatarField = document.createElement("div");
    avatarField.className = "wz-field";
    avatarField.innerHTML = `<span>Аватар</span>`;
    const initial =
      profile && !takenEmojis.includes(parseAvatarValue(profile.avatarValue).emoji)
        ? { avatarType: profile.avatarType, avatarValue: profile.avatarValue }
        : null;
    const picker = createAvatarPicker(initial, takenEmojis);
    avatarField.appendChild(picker.element);

    const errorEl = document.createElement("div");
    errorEl.className = "error-msg";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "wz-cta";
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
        const avatar = picker.getValue();
        const res = await api.joinRoom(code, { name, ...avatar, deviceId: getDeviceId() });
        saveSession(code, { token: res.token, playerId: res.playerId });
        startPolling(res.token);
      } catch (e) {
        errorEl.textContent = e.message;
        btn.disabled = false;
      }
    });

    form.appendChild(nameLabel);
    form.appendChild(avatarField);
    form.appendChild(errorEl);
    form.appendChild(btn);
  }

  function startPolling(token) {
    async function tick() {
      if (stopped) return;
      try {
        const state = await api.getState(code, token);
        lastState = state;
        lastStatus = state.room.status;
        watchDepartures(state, code);
        if (followRematch(state, code)) return;
        if (state.me.isHost) {
          syncClaimRequests({ code, token, claims: state.pendingClaims });
          refreshPlayersPanel();
        }
        render(state, token);
      } catch (e) {
        if (showGoneScreen(container, code, e)) return;
        // Only a definitive "you're not in this room" response from the
        // server ends the session here — a dropped connection or a
        // momentary server hiccup throws too, but with no e.status (fetch
        // never got a response), and should just retry next tick instead
        // of wiping a perfectly fine session.
        if (e.status === 401 || e.status === 403 || e.status === 404) {
          clearSession(code);
          container.innerHTML = `<div class="screen center-screen"><p class="error-msg">${lastStatus === "final_results" ? "Игра завершена" : e.message}</p><button class="btn" id="back-home">На главную</button></div>`;
          const backBtn = document.getElementById("back-home");
          if (backBtn) backBtn.addEventListener("click", () => navigate("/"));
          return;
        }
      }
      if (!stopped) pollTimer = setTimeout(tick, POLL_MS);
    }
    tick();
  }

  // The header: the game and its round on the left, the menu "⋯" on the right.
  // It lives in its own host so opening the menu redraws only this bar, not the
  // screen below it (which may hold a half-typed answer).
  function drawTopBar(host) {
    const { state, token } = lastView;
    const room = state.room;
    drawGameBar(host, {
      gameType: "sentence",
      code,
      token,
      state,
      roundText: room.currentRound ? `Раунд ${room.currentRound} из ${room.totalRounds}` : null,
      getState: () => lastState,
      onChanged: async () => {
        lastState = await api.getState(code, token);
        render(lastState, token, true);
      },
      endGame: () => api.endGame(code, token),
      // ТВ-экран есть только когда все сидят вместе
      extraItems: room.together && !state.me.isDisplay
        ? [
            {
              text: "📺 Ссылка для ТВ-экрана",
              run: () => navigator.clipboard.writeText(`${window.location.origin}/r/${code}/display`).catch(() => {}),
            },
          ]
        : [],
    });
  }

  function render(state, token, force) {
    const status = state.room.status;

    // Everybody has just answered (seen live, not after a reload): the drum spins once, before the first phrase of the round.
    if (status === "voting" && prevStatus === "answering") {
      const subs = (state.voting && state.voting.submissions) || [];
      playDrumIntro(subs.map((x) => x.text));
    }
    prevStatus = status;

    if (status === "answering" && !state.me.isDisplay && state.answering && !state.answering.waiting) {
      const key = "answering:" + state.answering.currentPrompt.id;
      if (key === lastAnsweringKey) return;
      lastAnsweringKey = key;
    } else {
      lastAnsweringKey = null;
    }

    // Ничего не изменилось с прошлого опроса: экран не трогаем, аватарки не мигают.
    lastView = { state, token };
    if (!force && sameSig(container, [token, state]) && container.firstChild) return;
    if (force) sameSig(container, [token, state]);

    container.innerHTML = "";
    const page = document.createElement("div");
    page.className = "room-page" + (state.me.isDisplay ? " display-page" : " pl-room");
    lastView = { state, token };

    if (!state.me.isDisplay) {
      const barHost = document.createElement("div");
      barHost.className = "pl-top-host";
      page.appendChild(barHost);
      drawTopBar(barHost);
    } else {
      page.appendChild(renderDisplayHeader(state, code));
    }

    const wrap = document.createElement("div");
    wrap.className = "screen room-screen" + (state.me.isDisplay ? " display-mode" : "");
    page.appendChild(wrap);
    container.appendChild(page);

    if (status === "lobby") renderLobby(wrap, state, token, code);
    else if (status === "answering") renderAnswering(wrap, state, token, code);
    else if (status === "voting") renderVoting(wrap, state, token, code);
    else if (status === "voting_results") renderVotingResults(wrap, state, token, code);
    else if (status === "round_results") renderRoundResults(wrap, state, token, code);
    else if (status === "overall_results") renderOverallResults(wrap, state, token, code);
    else if (status === "final_results") renderFinalResults(wrap, state, token, code);
  }
}

// «Барабан» between the last answer and the voting: a slot-machine drum spins and stops on «Голосуем!».
// It plays on every phone by itself, the server waits for nothing, a tap skips it.
let drumOverlay = null;
let drumTimers = [];

function stopDrumIntro() {
  drumTimers.forEach((id) => clearTimeout(id));
  drumTimers = [];
  if (drumOverlay) drumOverlay.remove();
  drumOverlay = null;
}

function playDrumIntro(texts) {
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  stopDrumIntro();
  const short = (t) => {
    const x = String(t || "").trim();
    return x.length > 26 ? x.slice(0, 25) + "…" : x;
  };
  const pool = texts.map(short).filter(Boolean).slice(0, 4);
  while (pool.length < 4) pool.push("Ответ");
  const faces = [pool[0], "?", pool[1], "?", pool[2], "?", pool[3], "Голосуем!"]
    .map((t, k) => `<div class="dr-face" style="--k:${k}">${escapeHtml(t)}</div>`)
    .join("");
  const lamps = Array.from({ length: 8 }, (_, i) => `<i style="--i:${i}"></i>`).join("");
  const ov = document.createElement("div");
  ov.className = "dr-intro";
  ov.innerHTML = `<div class="dr-slot"><div class="dr-lamps">${lamps}</div><div class="dr-win"><div class="dr-drum">${faces}</div></div></div>
    <div class="dr-cap">Ответы перемешаны!</div><span class="dr-skip">тап — пропустить</span>`;
  document.body.appendChild(ov);
  drumOverlay = ov;
  const finish = () => {
    ov.classList.add("out");
    drumTimers.push(setTimeout(() => { if (drumOverlay === ov) stopDrumIntro(); }, 450));
  };
  ov.addEventListener("click", () => {
    drumTimers.forEach((id) => clearTimeout(id));
    drumTimers = [];
    finish();
  });
  drumTimers.push(setTimeout(() => {
    if (navigator.vibrate) {
      try { navigator.vibrate(60); } catch (e) { /* not every phone can vibrate */ }
    }
  }, 3200));
  drumTimers.push(setTimeout(finish, 3600));
}

function renderDisplayHeader(state, code) {
  const header = document.createElement("div");
  header.className = "display-header";

  const title = document.createElement("div");
  title.className = "display-header-title";
  title.textContent = `Игра ${code}`;
  header.appendChild(title);

  const scores = state.players
    .filter((p) => !p.isDisplay)
    .slice()
    .sort((a, b) => b.totalScore - a.totalScore);

  const strip = document.createElement("div");
  strip.className = "display-leaderboard";
  withRanks(scores).forEach(({ player: p, rank }) => {
    const medal = RANK_MEDALS[rank];
    const chip = document.createElement("div");
    chip.className = "display-score-chip" + (medal ? " display-score-top" : "");
    chip.innerHTML = `<span class="display-rank">${medal || rank}</span>${avatarHtml(p)}<span>${escapeHtml(
      p.name
    )}</span><span class="display-points">${p.totalScore.toFixed(2)}</span>`;
    strip.appendChild(chip);
  });
  header.appendChild(strip);

  return header;
}

function playersList(players) {
  const list = document.createElement("div");
  list.className = "player-list";
  players
    .filter((p) => !p.isDisplay)
    .forEach((p) => {
      const item = document.createElement("div");
      item.className = "player-chip";
      item.innerHTML = `${avatarHtml(p)}<span>${escapeHtml(p.name)}</span>${
        p.isHost ? '<span class="host-badge">хост</span>' : ""
      }`;
      list.appendChild(item);
    });
  return list;
}

function renderLobby(wrap, state, token, code) {
  renderLobbyView(wrap, state, token, code, {
    roomPath: `/r/${code}`,
    gameTitle: "Панчер",
    gameType: "sentence",
    tvPath: state.room.together ? `/r/${code}/display` : null,
    showSteps: false, // «Кто вы» is the last step of the bar
    startGame: () => api.startGame(code, token),
  });
}

// "Раунд 2 из 5", a row of dots for the rounds, and what part of the round this is.
function roundHeaderHtml(state, partLabel) {
  const total = state.room.totalRounds;
  const current = state.room.currentRound;
  let dots = "";
  for (let i = 1; i <= total; i++) dots += `<i class="${i < current ? "done" : i === current ? "now" : ""}"></i>`;
  return `
    <div class="pl-round">
      <div class="pl-round-row"><b>Раунд ${current} из ${total}</b><span>${escapeHtml(partLabel)}</span></div>
      <div class="pl-round-dots">${dots}</div>
    </div>
  `;
}

function renderAnswering(wrap, state, token, code) {
  const a = state.answering;
  if (state.me.isDisplay) {
    wrap.innerHTML = `
      <h2>Раунд ${state.room.currentRound} из ${state.room.totalRounds}</h2>
      <p class="tagline">Игроки придумывают продолжения фраз...</p>
      <div class="big-progress">${a.answered} / ${a.total}</div>
    `;
    const list = document.createElement("div");
    list.className = "player-progress-list";
    a.players
      .slice()
      .sort((x, y) => x.total - x.answered - (y.total - y.answered))
      .forEach((p) => {
        const done = p.answered >= p.total;
        const row = document.createElement("div");
        row.className = "player-progress-row" + (done ? " player-progress-done" : "");
        row.innerHTML = `${avatarHtml(p)}<span>${escapeHtml(p.name)}</span><span class="progress-count">${
          done ? "✅ готово" : `осталось ${p.total - p.answered}`
        }</span>`;
        list.appendChild(row);
      });
    wrap.appendChild(list);
    return;
  }
  if (a.waiting) {
    const ps = a.players || [];
    const isDone = (p) => p.total > 0 && p.answered >= p.total;
    const doneCount = ps.filter(isDone).length;
    wrap.innerHTML = `
      <h2>Готово!</h2>
      <p class="tagline">Ждём остальных (${doneCount} из ${ps.length})</p>
    `;
    const wl = document.createElement("div");
    wl.className = "wait-list";
    ps.slice()
      .sort((x, y) => isDone(x) - isDone(y))
      .forEach((p) => {
        const done = isDone(p);
        const dots = Array.from({ length: p.total }, (_, k) => `<i class="${k < p.answered ? "on" : ""}"></i>`).join("");
        const row = document.createElement("div");
        row.className = "wait-row" + (done ? " done" : "") + (p.playerId === a.myId ? " me" : "");
        row.innerHTML = `${avatarHtml(p)}<span class="wait-name">${escapeHtml(p.name)}</span>${
          done ? '<span class="wait-st">✅ готово</span>' : `<span class="wait-dots">${dots}</span><span class="wait-st">пишет…</span>`
        }`;
        wl.appendChild(row);
      });
    wrap.appendChild(wl);
    return;
  }
  wrap.innerHTML = `
    ${roundHeaderHtml(state, `Фраза ${a.answeredCount + 1} из ${a.totalCount}`)}
    <h2 class="prompt-text">${escapeHtml(a.currentPrompt.text)}</h2>
  `;
  const secret = secretBanner(code, SECRET_TEXTS.punch);
  if (secret) wrap.appendChild(secret);
  const textarea = document.createElement("textarea");
  textarea.className = "answer-input";
  textarea.maxLength = 300;
  textarea.placeholder = "Ваше продолжение...";
  const btn = document.createElement("button");
  btn.className = "wz-cta";
  btn.textContent = "Ответить";
  const errorEl = document.createElement("div");
  errorEl.className = "error-msg";

  async function submit() {
    const text = textarea.value.trim();
    if (!text) {
      errorEl.textContent = "Введите продолжение фразы";
      return;
    }
    btn.disabled = true;
    textarea.disabled = true;
    try {
      await api.submitAnswer(code, token, a.currentPrompt.id, text);
    } catch (e) {
      errorEl.textContent = e.message;
      btn.disabled = false;
      textarea.disabled = false;
    }
  }
  btn.addEventListener("click", submit);
  textarea.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && (ev.metaKey || ev.ctrlKey)) submit();
  });

  wrap.appendChild(textarea);
  wrap.appendChild(errorEl);
  wrap.appendChild(btn);
  textarea.focus();
}

function renderVoting(wrap, state, token, code) {
  const v = state.voting;
  if (!v) {
    wrap.innerHTML = `<p class="tagline">Голосование завершается...</p>`;
    return;
  }
  wrap.innerHTML = `
    ${roundHeaderHtml(state, `Голосование ${v.index} из ${v.total}`)}
    <h2 class="prompt-text">${escapeHtml(v.promptText)}</h2>
  `;

  if (state.me.isDisplay) {
    wrap.appendChild(optionsWithCounts(v.submissions));
    return;
  }

  if (!v.iCanVote) {
    wrap.appendChild(roleBanner("watch", "👀", "Это ваша фраза, вы наблюдаете", "Свой ответ оценивать нельзя, голосуют другие"));
    wrap.appendChild(optionsWithCounts(v.submissions));
    return;
  }

  if (v.alreadyVoted) {
    wrap.appendChild(roleBanner("voted", "✅", "Голос отдан", "Ждём остальных…"));
    wrap.appendChild(optionsWithCounts(v.submissions));
    return;
  }

  wrap.appendChild(roleBanner("vote", "🗳", "Голосуете вы!", "Нажмите на самый смешной ответ"));

  const list = document.createElement("div");
  list.className = "options-list";
  v.submissions.forEach((s) => {
    const btn = document.createElement("button");
    btn.className = "option-card option-btn";
    btn.textContent = s.text;
    btn.addEventListener("click", async () => {
      list.querySelectorAll("button").forEach((b) => (b.disabled = true));
      btn.classList.add("vote-picked");
      voteFlash();
      try {
        await api.vote(code, token, s.id);
      } catch (e) {
        alert(e.message);
        list.querySelectorAll("button").forEach((b) => (b.disabled = false));
      }
    });
    list.appendChild(btn);
  });
  wrap.appendChild(list);
}

// A colored strip that says what is expected from the player on this screen: vote, watch, or already voted.
function roleBanner(kind, emoji, title, sub) {
  const b = document.createElement("div");
  b.className = "vote-banner " + kind;
  b.innerHTML = `<span class="vb-em">${emoji}</span><div>${escapeHtml(title)}<small>${escapeHtml(sub)}</small></div>`;
  return b;
}

// «+1 голос» flash, the same one the hat game shows when a word is guessed.
function voteFlash() {
  const old = document.querySelector(".hat-flash");
  if (old) old.remove();
  const node = document.createElement("div");
  node.className = "hat-flash ok";
  node.innerHTML = `<div class="hat-flash-card"><b>+1 голос</b><small>голос принят</small></div>`;
  document.body.appendChild(node);
  setTimeout(() => node.remove(), 1400);
  if (navigator.vibrate) {
    try {
      navigator.vibrate(40);
    } catch (e) {
      // not every phone can vibrate
    }
  }
}

function optionsWithCounts(submissions) {
  const list = document.createElement("div");
  list.className = "options-list display-only";
  submissions
    .slice()
    .sort((a, b) => b.votesCount - a.votesCount)
    .forEach((s) => {
      const item = document.createElement("div");
      item.className = "option-card option-with-count";
      item.innerHTML = `<span>${escapeHtml(s.text)}</span><span class="vote-count">🗳 ${s.votesCount}</span>`;
      list.appendChild(item);
    });
  return list;
}

function renderHostNextButton(wrap, state, token, code, label) {
  if (state.me.isDisplay) return;
  if (state.me.isHost) {
    const btn = document.createElement("button");
    btn.className = "wz-cta";
    btn.textContent = label;
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        await api.next(code, token);
      } catch (e) {
        alert(e.message);
        btn.disabled = false;
      }
    });
    wrap.appendChild(btn);
  } else {
    const msg = document.createElement("p");
    msg.className = "tagline";
    msg.textContent = "Ждём, пока хост продолжит игру...";
    wrap.appendChild(msg);
  }
}

function renderVotingResults(wrap, state, token, code) {
  const v = state.votingResults;
  if (!v) {
    wrap.innerHTML = `<p class="tagline">Считаем баллы...</p>`;
    return;
  }
  wrap.innerHTML = `
    ${roundHeaderHtml(state, `Результаты ${v.index} из ${v.total}`)}
    <h2 class="prompt-text">${escapeHtml(v.promptText)}</h2>
  `;
  const list = document.createElement("div");
  list.className = "score-list";
  v.submissions.forEach((s) => {
    const row = document.createElement("div");
    row.className = "score-row";
    row.innerHTML = `<span>${escapeHtml(s.text)}</span><span class="score-points">${s.points.toFixed(2)}</span>`;
    list.appendChild(row);
  });
  wrap.appendChild(list);

  renderHostNextButton(
    wrap,
    state,
    token,
    code,
    v.index >= v.total ? "К итогам раунда" : "Следующая фраза"
  );
}

function renderRoundResults(wrap, state, token, code) {
  const r = state.roundResults;
  wrap.innerHTML = `<h2>Итоги раунда ${r.roundNumber}</h2>`;

  const roundList = document.createElement("div");
  roundList.className = "score-list";
  r.roundScores
    .slice()
    .sort((a, b) => b.points - a.points)
    .forEach((s) => {
      const row = document.createElement("div");
      row.className = "score-row";
      row.innerHTML = `${avatarHtml(s)}<span>${escapeHtml(s.name)}${leftMark(s)}</span><span class="score-points">+${s.points.toFixed(2)}</span>`;
      roundList.appendChild(row);
    });
  wrap.appendChild(roundList);

  renderHostNextButton(wrap, state, token, code, "Общий рейтинг");
}

function renderOverallResults(wrap, state, token, code) {
  const r = state.overallResults;
  wrap.innerHTML = `<h2>Общий рейтинг после раунда ${r.roundNumber}</h2>`;
  wrap.appendChild(leaderboardEl(withRelations(state, r.leaderboard), friendCtx(state, code, token)));

  const isLastRound = r.roundNumber >= state.room.totalRounds;
  renderHostNextButton(wrap, state, token, code, isLastRound ? "Показать победителя" : "Следующий раунд");
}

function renderFinalResults(wrap, state, token, code) {
  const r = state.finalResults;
  const winner = r.leaderboard.find((x) => !x.left) || r.leaderboard[0];
  wrap.innerHTML = `<h1 class="logo">🏆 Игра окончена!</h1>`;
  const banner = endBanner(state);
  if (banner) wrap.appendChild(banner);
  if (winner) {
    const win = document.createElement("div");
    win.className = "winner-banner";
    win.innerHTML = `${avatarHtml(winner)}<div>Победитель: <b>${escapeHtml(winner.name)}</b></div>`;
    wrap.appendChild(win);
  }
  wrap.appendChild(leaderboardEl(withRelations(state, r.leaderboard), friendCtx(state, code, token), true));

  if (!state.me.isDisplay) {
    const again = rematchButton("sentence", state, code, token);
    if (again) wrap.appendChild(again);
    const homeBtn = document.createElement("button");
    homeBtn.className = "wz-cta";
    homeBtn.textContent = "На главную";
    homeBtn.addEventListener("click", async () => {
      homeBtn.disabled = true;
      const left = await leaveFinishedRoom(state, token, code);
      if (!left) homeBtn.disabled = false;
    });
    wrap.appendChild(homeBtn);
  }
}

const RANK_MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

function withRanks(sortedPlayers) {
  let rank = 0;
  let prevScore = null;
  return sortedPlayers.map((p, idx) => {
    if (prevScore === null || p.totalScore !== prevScore) {
      rank = idx + 1;
      prevScore = p.totalScore;
    }
    return { player: p, rank };
  });
}

function leaderboardEl(leaderboard, ctx, final) {
  const list = document.createElement("div");
  list.className = "score-list";
  withRanks(leaderboard).forEach(({ player: p, rank }) => {
    const medal = RANK_MEDALS[rank];
    const row = document.createElement("div");
    row.className = "score-row" + (medal ? ` score-row-top rank-${rank}` : "");
    row.innerHTML = `<span class="rank">${medal || rank}</span>${avatarWithBadge(p)}<span class="sc-name">${escapeHtml(
      p.name
    )}${leftMark(p)}</span><span class="score-points">${p.totalScore.toFixed(2)}</span>`;
    if (ctx) decorateScoreRow(row, p, ctx, { inline: !!final });
    list.appendChild(row);
  });
  return list;
}
