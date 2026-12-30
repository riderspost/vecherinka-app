import { rematchButton, followRematch } from "../../onlineUi.js";
import { api, authApi, reverseApi } from "../../api.js";
import { loadSession, saveSession, clearSession, getDeviceId } from "../../storage.js";
import { pickTestPlayer, testJoinMode } from "../../devTools.js";
import { renderLobbyView } from "../../lobby.js";
import { mountWizardFrame } from "../../wizard.js";
import { navigate } from "../../router.js";
import { createAvatarPicker, avatarHtml, parseAvatarValue } from "../../avatarPicker.js";
import { avatarWithBadge, decorateScoreRow, friendCtx, withRelations } from "../../friendBadges.js";
import { escapeHtml } from "../../utils.js";
import { secretBanner, SECRET_TEXTS } from "../../secretBanner.js";
import {
  createPlayButton,
  stopAllAudio,
  MAX_CHUNK_SECONDS,
  MAX_RECORD_SECONDS,
  MIN_OWN_PHRASE_SECONDS,
} from "../../audioTools.js";
import { createRecorderPanel } from "./recorderPanel.js";
import { playInterlude, interludeKind } from "./interludes.js";
import { createRecordingPlayer } from "../../recordingPlayer.js";
import { shareAllAudioFiles } from "../../audioShare.js";
import { renderSeatClaim } from "../../seatClaim.js";
import {
  clearClaimRequests,
  closePlayersPanel,
  refreshPlayersPanel,
  syncClaimRequests,
} from "../../hostTools.js";
import { openRulesSheet } from "../../gameRules.js";
import { drawGameBar, endBanner, leftMark, showGoneScreen, watchDepartures, closeGameMenu, gameMenuIsOpen } from "../../gameMenu.js";

const POLL_MS = 1500;
const RANK_MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

// The funny recording of a round (the repeat turned back) is what gets sent
// on. The file is named after the player, never after the phrase, so the
// answer isn't given away.
const SHARE_TEXT = "Угадай, что я сказал(а)? 🎧 Играем в PLYNGER";

function funnyFilename(roundNumber, name) {
  const clean = String(name || "").replace(/[\\/:*?"<>|]+/g, "").trim() || "игрок";
  return `Реверс — раунд ${roundNumber} — ${clean}.wav`;
}

function shareText() {
  return `${SHARE_TEXT} ${window.location.origin}`;
}

function funnyPlayer(url, roundNumber, name) {
  return createRecordingPlayer(url, funnyFilename(roundNumber, name), {
    title: "🎧 Смешная запись раунда",
    text: shareText(),
  });
}

function isOwn(state) {
  return state.room.reverseMode === "own";
}

// Same rules as the other games' leave button: a guest's room can't be
// found again once they're gone, so the host gets a warning and the room is
// discarded; a logged-in host's room stays resumable.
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

function leaderboardEl(players, ctx, final) {
  const sorted = players
    .filter((p) => !p.isDisplay)
    .slice()
    .sort((a, b) => b.totalScore - a.totalScore);
  const list = document.createElement("div");
  list.className = "score-list";
  withRanks(sorted).forEach(({ player: p, rank }) => {
    // nobody has a medal before anybody has a point
    const medal = p.totalScore > 0 ? RANK_MEDALS[rank] : null;
    const row = document.createElement("div");
    row.className = "score-row" + (medal ? ` score-row-top rank-${rank}` : "");
    row.innerHTML = `<span class="rank">${medal || rank}</span>${avatarWithBadge(p)}<span class="sc-name">${escapeHtml(
      p.name
    )}${leftMark(p)}</span><span class="score-points">${p.totalScore}</span>`;
    if (ctx) decorateScoreRow(row, p, ctx, { inline: !!final });
    list.appendChild(row);
  });
  return list;
}

function nameOf(state, playerId) {
  const p = state.players.concat(state.leftPlayers || []).find((x) => x.id === playerId);
  return p ? p.name : "?";
}

function p(className, text) {
  const el = document.createElement("p");
  el.className = className;
  el.textContent = text;
  return el;
}

function heading(text) {
  const h = document.createElement("h2");
  h.textContent = text;
  h.style.textAlign = "center";
  h.style.margin = "0";
  return h;
}

// What the screen shows changes only when this key changes; between changes
// the existing DOM is left alone (a recorder mid-recording or a clip mid-play
// would otherwise be torn down by every poll tick) and only a small
// `updater` patches the live bits, like the answered counter.
function viewKey(state, introDoneRound) {
  const status = state.room.status;
  if (status === "lobby") {
    const who = state.players.map((p) => `${p.id}${p.online ? "+" : "-"}`).join(",");
    return `lobby:${who}:${state.canStart}:${state.me.isHost}`;
  }
  if (status === "finished") return "finished";
  const rv = state.reverse;
  if (!rv) return "playing";
  const role = rv.isSpeaker ? "speaker" : rv.isImitator ? "imitator" : "other";
  const answered = rv.myAnswer === null || rv.myAnswer === undefined ? "open" : "answered";
  const intro = rv.isImitator && rv.imitationDone === 0 && introDoneRound !== rv.roundNumber ? "intro" : "parts";
  const voted = rv.myVote === null || rv.myVote === undefined ? "open" : "voted";
  const gaveUp = rv.gaveUp ? "gaveup" : "tried";
  return `round${rv.roundNumber}:${rv.phase}:${role}:${answered}:${rv.originalDone}:${rv.imitationDone}:${intro}:${voted}:${gaveUp}`;
}

export function mountReverseRoomPage(container, code) {
  closeGameMenu();
  let pollTimer = null;
  let stopped = false;
  let lastState = null;
  let lastStatus = null;
  let sessionToken = null;
  let lastKey = null;
  let updater = null;
  // The imitator first hears the whole reversed recording, then goes through
  // it piece by piece. That step is purely local — remembered per round.
  let introDoneRound = null;
  let panels = [];
  // Отбивки между этапами раунда: что было на прошлом опросе и какая сейчас играет.
  let prevSnap = null;
  let activeInterlude = null;

  function teardownView() {
    panels.forEach((panel) => panel.destroy());
    panels = [];
    updater = null;
  }

  function showInterlude(kind, state) {
    if (activeInterlude) activeInterlude.cancel();
    const rv = state.reverse;
    const speaker = nameOf(state, rv.speakerId);
    const imitator = nameOf(state, rv.imitatorId);
    if (kind === "start") {
      const mine = rv.isSpeaker;
      activeInterlude = playInterlude("start", {
        title: mine ? "Говорите!" : `${speaker} говорит`,
        sub: mine ? "Сейчас запись исходника" : "Приготовьтесь слушать",
      });
      return;
    }
    if (kind === "vote") {
      const sub = rv.isImitator
        ? rv.gaveUp
          ? "Остальные решают, была ли загадка честной"
          : "Остальные решают, засчитать ли вашу отгадку. Голоса скрыты до конца"
        : rv.isSpeaker
        ? "Слушатели оценивают, поняли ли вашу фразу"
        : "Слушайте по порядку и решайте, засчитать ли отгадку";
      activeInterlude = playInterlude("vote", { title: rv.isImitator || rv.isSpeaker ? "Три записи на столе" : "Сравниваем три записи", sub });
      return;
    }
    if (kind !== "result") {
      activeInterlude = playInterlude(kind);
      return;
    }
    if (rv.mode === "own" && rv.gaveUp) {
      const total = (rv.yesCount || 0) + (rv.noCount || 0);
      activeInterlude = playInterlude("jury", {
        yes: rv.yesCount || 0,
        total,
        accepted: Boolean(rv.accepted),
        sub: rv.accepted
          ? `${speaker} получает +1 очко за нормальную загадку. ${imitator} без очков`
          : "Слишком сложная загадка: очков в раунде нет",
      });
    } else if (rv.mode === "own") {
      activeInterlude = playInterlude("stamp", {
        good: Boolean(rv.accepted),
        word: rv.accepted ? "ЗАСЧИТАНО!" : "МИМО",
        title: rv.accepted ? `${imitator} угадал(а): +2 очка` : "Отгадку не засчитали",
        sub: rv.accepted ? `${speaker} получает +1 очко за понятную фразу` : "Слушатели решили, что смысл не совпал. Очков нет",
      });
    } else {
      const rightCount = (rv.answers || []).filter((a) => a.correct).length;
      activeInterlude = playInterlude("stamp", {
        good: rightCount > 0,
        word: rightCount > 0 ? "УГАДАЛИ!" : "МИМО",
        title: rightCount > 0 ? `Угадали: ${rightCount} из ${(rv.answers || []).length}` : "Никто не угадал",
        sub: rightCount > 0 ? `Угадавшим по +1 очку, ${speaker} +${rightCount} за чёткую речь` : "Очков в раунде нет",
      });
    }
  }

  function stop() {
    stopped = true;
    if (activeInterlude) activeInterlude.cancel();
    if (pollTimer) clearTimeout(pollTimer);
    teardownView();
    stopAllAudio();
    clearClaimRequests();
    closePlayersPanel();
    document.removeEventListener("click", closeMenuOnOutsideTap);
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
        body.appendChild(Object.assign(document.createElement("p"), { className: "wz-note", textContent: "Эта игра уже завершена." }));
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
      const session = await authApi.session();
      if (session.authenticated && session.profileComplete) profile = session;
    } catch (e) {
      // guest
    }

    const form = document.createElement("div");
    form.className = "wz-form";
    body.appendChild(form);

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
    sessionToken = token;
    async function tick() {
      if (stopped) return;
      try {
        const state = await reverseApi.getState(code, token);
        lastState = state;
        lastStatus = state.room.status;
        watchDepartures(state, code);
        if (followRematch(state, code)) return;
        if (state.me.isHost) {
          syncClaimRequests({ code, token, claims: state.pendingClaims });
          refreshPlayersPanel();
        }
        const key = viewKey(state, introDoneRound);
        const snap = { status: state.room.status, round: state.reverse ? state.reverse.roundNumber : 0, phase: state.reverse ? state.reverse.phase : null };
        const kind = interludeKind(prevSnap, snap);
        prevSnap = snap;
        if (key !== lastKey) {
          lastKey = key;
          renderFull(state, token);
          if (kind && state.reverse) showInterlude(kind, state);
        } else if (updater) {
          updater(state);
        }
      } catch (e) {
        if (e.removed) {
          teardownView();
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

  // The header: the game and its round on the left, the menu "⋯" on the right.
  function drawTopBar(host, state, token) {
    const round = state.reverse && state.reverse.roundNumber;
    drawGameBar(host, {
      gameType: "reverse",
      code,
      token,
      state,
      roundText: state.room.status === "playing" && round ? `Раунд ${round}` : null,
      getState: () => lastState,
      onChanged: async () => {
        lastState = await reverseApi.getState(code, token);
        lastKey = null;
        renderFull(lastState, token);
      },
      endGame: () => reverseApi.end(code, token),
      extraItems:
        state.room.together && !state.me.isDisplay
          ? [
              {
                text: "📺 Ссылка для ТВ-экрана",
                run: () => navigator.clipboard.writeText(`${window.location.origin}/reverse/r/${code}/display`).catch(() => {}),
              },
            ]
          : [],
    });
  }

  function renderFull(state, token) {
    teardownView();
    stopAllAudio();
    container.innerHTML = "";

    const page = document.createElement("div");
    page.className = "room-page pl-room";

    const barHost = document.createElement("div");
    barHost.className = "pl-top-host";
    page.appendChild(barHost);
    drawTopBar(barHost, state, token);

    const wrap = document.createElement("div");
    wrap.className = "screen room-screen";
    page.appendChild(wrap);
    container.appendChild(page);

    const status = state.room.status;
    if (status === "lobby") renderLobby(wrap, state, token);
    else if (status === "finished") renderFinished(wrap, state, token);
    else if (state.reverse) renderRound(wrap, state, token);
  }

  // --- lobby ---

  function renderLobby(wrap, state, token) {
    const players = state.players.filter((pl) => !pl.isDisplay);
    const notes = [
      isOwn(state)
        ? "Режим: свои фразы. Один игрок загадывает и записывает фразу голосом, второй отгадывает, остальные слушают и голосуют."
        : "Режим: загадывает компьютер. Один игрок говорит фразу, второй повторяет её задом наперёд, остальные выбирают ответ.",
      "🎙 Каждому понадобится микрофон на своём телефоне.",
    ];
    if (players.length >= state.minPlayers) {
      notes.push("Раундов сколько угодно: играйте, пока не надоест. Хост завершает игру кнопкой «Завершить игру» и показывает итоги.");
    }
    renderLobbyView(wrap, state, token, code, {
      roomPath: `/reverse/r/${code}`,
      gameTitle: "Реверс",
      gameType: "reverse",
      showSteps: false,
      startGame: () => reverseApi.start(code, token),
      notes,
    });
  }

  // --- round ---

  function roundLabel(rv) {
    const el = document.createElement("div");
    el.className = "pl-round";
    const limited = Boolean(rv.totalRounds);
    const pct = limited ? Math.round((rv.roundNumber / rv.totalRounds) * 100) : 0;
    el.innerHTML = limited
      ? `<div class="pl-round-row"><b>Раунд ${rv.roundNumber} из ${rv.totalRounds}</b></div>
      <div class="wz-bar"><i style="width:${pct}%"></i></div>`
      : `<div class="pl-round-row"><b>Раунд ${rv.roundNumber}</b></div>`;
    return el;
  }

  // Лента шагов раунда и карточка «что сейчас делать» — на каждом экране раунда.
  function stepsStrip(rv) {
    const own = rv.mode === "own";
    const names = own ? ["Исходник", "Эхо", "Угадай", "Голосование"] : ["Исходник", "Эхо", "Угадай"];
    const now = { recording_original: 0, recording_imitation: 1, guessing: 2, recording_guess: 2, voting: 3, reveal: names.length }[rv.phase];
    const el = document.createElement("div");
    el.className = "rv-steps";
    const row = names.map((_, i) => `<i class="${i < now ? "done" : i === now ? "now" : ""}"></i>`).join("");
    const labels = names.map((n, i) => (i === now ? `<b>${n}</b>` : `<span>${n}</span>`)).join("");
    el.innerHTML = `<div class="rv-steps-row">${row}</div><div class="rv-steps-lab">${labels}</div>`;
    return el;
  }

  function roleCard(state, rv) {
    const speaker = nameOf(state, rv.speakerId);
    const imitator = nameOf(state, rv.imitatorId);
    let icon = "🎙";
    let title = "";
    let sub = "";
    let you = false;
    if (rv.phase === "recording_original") {
      you = rv.isSpeaker;
      icon = "🎙";
      title = you ? "Твоя очередь: говори" : `${speaker} записывает фразу`;
      sub = you ? "Скажи фразу один раз, чётко" : "Приготовьтесь слушать";
    } else if (rv.phase === "recording_imitation") {
      you = rv.isImitator;
      icon = you ? "🎧" : "👂";
      title = you ? "Твоя очередь: повторяй" : `${imitator} повторяет запись`;
      sub = you ? "Слушай и записывай то, что услышал(а)" : "Вы смотрите и слушаете";
    } else if (rv.phase === "recording_guess") {
      you = rv.isImitator;
      icon = "🎯";
      title = you ? "Что было загадано?" : `${imitator} записывает отгадку`;
      sub = you ? "Послушай запись и скажи свой вариант" : "Скоро узнаем, что получилось";
    } else if (rv.phase === "guessing") {
      you = !rv.isSpeaker;
      icon = "🎯";
      title = rv.isSpeaker ? "Остальные отгадывают" : "Выбери ответ";
      sub = rv.isSpeaker ? "Ждём, пока все выберут" : "Что звучало на самом деле?";
    } else if (rv.phase === "voting") {
      const voter = !rv.isSpeaker && !rv.isImitator;
      you = voter;
      icon = "🗳";
      title = rv.gaveUp ? "Загадка была нормальной?" : "Засчитать отгадку?";
      sub = voter
        ? rv.gaveUp
          ? `${imitator} сдался(лась). Если «нормальная» наберёт половину, ${speaker} получит 1 очко`
          : "Сравни оригинал и отгадку"
        : "Остальные игроки голосуют";
    } else {
      return null;
    }
    const el = document.createElement("div");
    el.className = "rv-role" + (you ? " you" : "");
    el.innerHTML = `<span class="ic">${icon}</span><div><b>${escapeHtml(title)}</b><span>${escapeHtml(sub)}</span></div>`;
    return el;
  }

  function renderRound(wrap, state, token) {
    const rv = state.reverse;
    if (rv.totalRounds) wrap.appendChild(roundLabel(rv));
    wrap.appendChild(stepsStrip(rv));
    const rulesBtn = document.createElement("button");
    rulesBtn.type = "button";
    rulesBtn.className = "link-btn rv-rules-btn";
    rulesBtn.textContent = "📖 Правила";
    rulesBtn.addEventListener("click", () => openRulesSheet("reverse"));
    wrap.appendChild(rulesBtn);
    const roleEl = roleCard(state, rv);
    if (roleEl) wrap.appendChild(roleEl);

    if (rv.phase === "recording_original") renderRecordingOriginal(wrap, state, token, rv);
    else if (rv.phase === "recording_imitation") renderRecordingImitation(wrap, state, token, rv);
    else if (rv.phase === "recording_guess") renderRecordingGuess(wrap, state, token, rv);
    else if (rv.phase === "voting") renderVoting(wrap, state, token, rv);
    else if (rv.phase === "guessing") renderGuessing(wrap, state, token, rv);
    else if (rv.phase === "reveal") renderReveal(wrap, state, token, rv);

    if (state.me.isHost && rv.phase !== "reveal") {
      const skipBtn = document.createElement("button");
      skipBtn.className = "btn host-ctl";
      skipBtn.textContent = "Пропустить раунд";
      skipBtn.addEventListener("click", async () => {
        if (!confirm("Пропустить этот раунд без очков?")) return;
        skipBtn.disabled = true;
        try {
          await reverseApi.skip(code, token);
        } catch (e) {
          alert(e.message);
          skipBtn.disabled = false;
        }
      });
      wrap.appendChild(skipBtn);
    }

    if (state.me.isHost) {
      const endBtn = document.createElement("button");
      endBtn.className = "btn danger host-ctl";
      endBtn.textContent = "Завершить игру";
      endBtn.addEventListener("click", async () => {
        if (!confirm("Завершить игру и показать итоги?")) return;
        endBtn.disabled = true;
        try {
          await reverseApi.end(code, token);
        } catch (e) {
          alert(e.message);
          endBtn.disabled = false;
        }
      });
      wrap.appendChild(endBtn);
    }
  }

  // Who does what in this round: the same seats as in the lobby, each with
  // a tag for the part (and "ты" on one's own seat).
  function rolesCard(state, rv) {
    const list = document.createElement("div");
    list.className = "wz-seats rv-roles";
    const players = state.players.filter((pl) => !pl.isDisplay);
    const order = [rv.speakerId, rv.imitatorId].concat(
      players.map((pl) => pl.id).filter((id) => id !== rv.speakerId && id !== rv.imitatorId)
    );
    order.forEach((id) => {
      const pl = players.find((x) => x.id === id);
      if (!pl) return;
      const role =
        id === rv.speakerId ? "загадывает" : id === rv.imitatorId ? (isOwn(state) ? "отгадывает" : "повторяет") : isOwn(state) ? "слушает" : "угадывает";
      const item = document.createElement("div");
      item.className = "wz-seat";
      item.innerHTML = `<span class="wz-seat-avatar">${avatarHtml(pl)}</span><span class="wz-seat-who"><span class="wz-seat-name">${escapeHtml(
        pl.name
      )}</span></span><span class="wz-seat-tag${pl.id === state.me.id ? " me" : ""}">${role}${
        pl.id === state.me.id ? " · ты" : ""
      }</span>`;
      list.appendChild(item);
    });
    return list;
  }

  // Stands out on purpose: if the group is sitting together and the speaker
  // records out loud next to them, the whole round is spoiled.
  function secretWarning(html) {
    const el = document.createElement("div");
    el.className = "secret-warning";
    el.innerHTML = html;
    return el;
  }

  function progressDots(done, total) {
    const el = document.createElement("div");
    el.className = "chunk-progress";
    for (let i = 0; i < total; i++) {
      const dot = document.createElement("span");
      dot.className = "chunk-dot" + (i < done ? " done" : i === done ? " current" : "");
      el.appendChild(dot);
    }
    return el;
  }

  function renderRecordingOriginal(wrap, state, token, rv) {
    if (rv.isSpeaker && rv.mode === "own") {
      wrap.appendChild(heading("🎙 Придумай фразу"));
      {
        const secret = secretBanner(code, SECRET_TEXTS.reverse);
        if (secret) wrap.appendChild(secret);
      }
      wrap.appendChild(
        p(
          "tagline",
          "Скажи в микрофон любую фразу или спой строчку, хотя бы 2,4 секунды. Печатать ничего не нужно. Остальные услышат её только задом наперёд."
        )
      );
      const panel = createRecorderPanel({
        idleLabel: "🎙 Записать фразу",
        submitLabel: "✅ Отправить",
        maxSeconds: MAX_RECORD_SECONDS,
        minSeconds: MIN_OWN_PHRASE_SECONDS,
        onSubmit: (blob) => reverseApi.uploadOriginal(code, token, blob),
      });
      panels.push(panel);
      wrap.appendChild(panel.element);
      return;
    }
    if (rv.isSpeaker) {
      wrap.appendChild(heading("Твоя фраза"));
      {
        const secret = secretBanner(code, SECRET_TEXTS.reverse);
        if (secret) wrap.appendChild(secret);
      }

      const card = document.createElement("div");
      card.className = "prompt-text phrase-card";
      rv.chunks.forEach((text, i) => {
        const piece = document.createElement("span");
        piece.className = "phrase-piece";
        piece.textContent = text;
        card.appendChild(piece);
        if (i < rv.chunks.length - 1) {
          const mark = document.createElement("span");
          mark.className = "phrase-pause";
          mark.textContent = " | ";
          mark.setAttribute("aria-label", "пауза");
          card.appendChild(mark);
        }
      });
      wrap.appendChild(card);
      wrap.appendChild(
        p(
          "tagline",
          rv.chunks.length > 1
            ? "Прочитай всю фразу вслух за один раз, чётко и не торопясь. На отметке | сделай маленькую паузу — так запись правильно разделится на две части. Остальные услышат её только задом наперёд."
            : "Прочитай фразу вслух чётко и не торопясь. Остальные услышат её только задом наперёд."
        )
      );
      const panel = createRecorderPanel({
        idleLabel: "🎙 Записать фразу",
        submitLabel: "✅ Отправить",
        maxSeconds: MAX_RECORD_SECONDS,
        onSubmit: (blob) => reverseApi.uploadOriginal(code, token, blob),
      });
      panels.push(panel);
      wrap.appendChild(panel.element);
      return;
    }
    wrap.appendChild(heading("🎙 Запись фразы"));
    wrap.appendChild(
      p("tagline", `${nameOf(state, rv.speakerId)} ${rv.mode === "own" ? "придумывает и записывает фразу" : "записывает загаданную фразу"}…`)
    );
    wrap.appendChild(rolesCard(state, rv));
    wrap.appendChild(
      secretWarning("<b>🤫 Не подслушивайте!</b><br/>Пока идёт запись, фразу не должен слышать никто, кроме загадывающего.")
    );
    if (rv.isImitator) {
      wrap.appendChild(
        p("tagline", "Дальше ты послушаешь эту запись задом наперёд и повторишь её по частям. Приготовься!")
      );
    }
  }

  function renderRecordingImitation(wrap, state, token, rv) {
    if (rv.isImitator) {
      const inIntro = rv.imitationDone === 0 && introDoneRound !== rv.roundNumber;
      if (inIntro) {
        wrap.appendChild(heading("Послушай запись задом наперёд"));
        wrap.appendChild(
          p(
            "tagline",
            "Сначала послушай всю запись целиком — просто чтобы поймать общее впечатление. Потом будешь слушать и повторять её по частям."
          )
        );
        wrap.appendChild(createPlayButton(rv.reversedUrl, "Прослушать всю запись", "btn btn-primary"));
        const startBtn = document.createElement("button");
        startBtn.className = "btn";
        startBtn.textContent = `Дальше — по частям (${rv.chunkCount}) →`;
        startBtn.addEventListener("click", () => {
          introDoneRound = rv.roundNumber;
          lastKey = viewKey(state, introDoneRound);
          renderFull(state, token);
        });
        wrap.appendChild(startBtn);
        return;
      }

      const index = rv.imitationDone;
      wrap.appendChild(heading(`Часть ${index + 1} из ${rv.chunkCount}`));
      wrap.appendChild(progressDots(index, rv.chunkCount));
      wrap.appendChild(
        p(
          "tagline",
          "Послушай этот кусок сколько нужно и сразу повтори его на запись. Повторяй звуки, а не смысл — чем точнее, тем лучше."
        )
      );
      wrap.appendChild(createPlayButton(rv.portions[index], "Прослушать эту часть", "btn btn-primary"));
      const isLast = index === rv.chunkCount - 1;
      const panel = createRecorderPanel({
        idleLabel: "🎙 Записать, как я услышал(а)",
        submitLabel: isLast ? "✅ Отправить последнюю часть" : "✅ Отправить и дальше",
        maxSeconds: MAX_CHUNK_SECONDS,
        onSubmit: (blob) => reverseApi.uploadImitation(code, token, blob, index),
      });
      panels.push(panel);
      wrap.appendChild(panel.element);
      wrap.appendChild(createPlayButton(rv.reversedUrl, "Послушать всю запись ещё раз", "link-btn"));
      return;
    }
    wrap.appendChild(heading("👂 Слушаем наоборот"));
    wrap.appendChild(
      p("tagline", `${nameOf(state, rv.imitatorId)} слушает запись задом наперёд и повторяет её по частям…`)
    );
    wrap.appendChild(progressDots(rv.imitationDone, rv.chunkCount));
    appendWatch(wrap, rv);
    wrap.appendChild(rolesCard(state, rv));
    if (rv.isSpeaker && rv.phrase) {
      wrap.appendChild(p("hint", `Твоя фраза: «${rv.phrase}»`));
    }
  }

  // Everybody else waits while the guesser works. Playing on separate phones, they
  // would be bored, so they get the recordings to follow along (the server only
  // sends them when it is safe: never the original to the guesser).
  function appendWatch(wrap, rv) {
    const w = rv.watch;
    if (!w) return;
    const box = document.createElement("div");
    box.className = "rv-watch";
    box.appendChild(p("hint", "Пока ждёте, можно послушать то же, что слышит отгадывающий:"));
    if (w.reversedUrl) box.appendChild(clipRow("Запись задом наперёд", w.reversedUrl, false));
    (w.pieces || []).forEach((url, i) => box.appendChild(clipRow(`Кусок ${i + 1}: как повторил(а) отгадывающий`, url, false)));
    if (w.finalUrl) box.appendChild(clipRow("Итог: склейка, перевёрнутая обратно", w.finalUrl, true));
    else if (w.pieces) box.appendChild(p("hint", "Итоговая склейка появится, когда запишут все куски. Оригинал услышите при голосовании."));
    wrap.appendChild(box);
  }

  // «Свои фразы»: the one who repeated the recording says what they think it was.
  function renderRecordingGuess(wrap, state, token, rv) {
    if (rv.isImitator) {
      wrap.appendChild(heading("Что было загадано?"));
      wrap.appendChild(
        p(
          "tagline",
          "Ты повторил запись по частям. Послушай, что получилось, и скажи в микрофон, что, по-твоему, было загадано."
        )
      );
      // «Не могу угадать» shows up only after listening at least once
      const giveUpBtn = document.createElement("button");
      giveUpBtn.type = "button";
      giveUpBtn.className = "btn rv-giveup";
      giveUpBtn.textContent = "🤷 Не могу угадать";
      giveUpBtn.hidden = true;
      if (rv.listenUrl) {
        const listenBtn = createPlayButton(rv.listenUrl, "Прослушать запись", "btn btn-primary");
        listenBtn.addEventListener("click", () => {
          giveUpBtn.hidden = false;
        });
        wrap.appendChild(listenBtn);
      }
      const panel = createRecorderPanel({
        idleLabel: "🎙 Записать отгадку",
        submitLabel: "✅ Отправить отгадку",
        maxSeconds: MAX_RECORD_SECONDS,
        onSubmit: (blob) => reverseApi.uploadGuess(code, token, blob),
      });
      panels.push(panel);
      wrap.appendChild(panel.element);
      giveUpBtn.addEventListener("click", async () => {
        if (!confirm("Сдаться? Очков в этом раунде у тебя не будет, но ты сможешь послушать оригинал и сравнить.")) return;
        giveUpBtn.disabled = true;
        try {
          await reverseApi.giveUp(code, token);
        } catch (e) {
          alert(e.message);
          giveUpBtn.disabled = false;
        }
      });
      wrap.appendChild(giveUpBtn);
      return;
    }
    wrap.appendChild(heading("🎙 Записывает отгадку"));
    wrap.appendChild(p("tagline", `${nameOf(state, rv.imitatorId)} записывает отгадку…`));
    appendWatch(wrap, rv);
    wrap.appendChild(rolesCard(state, rv));
  }

  // «Свои фразы»: everyone but the guesser listens to the three recordings and votes.
  // If the guesser gave up, only the listeners vote — on whether the riddle was fair.
  function renderVoting(wrap, state, token, rv) {
    const progress = document.createElement("p");
    progress.className = "tagline";
    const renderProgress = (r) => {
      progress.textContent = `Проголосовали ${r.votedCount} из ${r.voterCount}`;
    };
    const imitatorName = nameOf(state, rv.imitatorId);
    const speakerName = nameOf(state, rv.speakerId);
    // the options differ: accept the guess, or call the riddle fair
    const options = rv.gaveUp
      ? [
          { accept: true, label: "👍 Нормальная", cls: "btn rv-vote-yes" },
          { accept: false, label: "🤯 Слишком сложная", cls: "btn rv-vote-no" },
        ]
      : [
          { accept: true, label: "✅ Засчитать", cls: "btn rv-vote-yes" },
          { accept: false, label: "❌ Нет", cls: "btn rv-vote-no" },
        ];

    if (rv.isImitator) {
      if (rv.gaveUp) {
        wrap.appendChild(heading("Не получилось — бывает"));
        wrap.appendChild(
          p("tagline", "Очков в этом раунде нет. Послушай оригинал и свою запись, чтобы сравнить, пока остальные оценивают загадку.")
        );
        wrap.appendChild(clipRow(`1. Оригинал (${speakerName})`, rv.originalUrl, true));
        wrap.appendChild(clipRow("2. Твоя запись, перевёрнутая обратно", rv.funnyUrl, false));
      } else {
        wrap.appendChild(heading("Решаем, засчитать ли"));
        wrap.appendChild(p("tagline", "Остальные слушают исходник и твою отгадку. Голоса скрыты до конца, сам ты не голосуешь."));
        wrap.appendChild(clipRow("Твоя отгадка", rv.guessAudioUrl, true));
      }
    } else if (rv.gaveUp && rv.isSpeaker) {
      wrap.appendChild(heading("Оцениваем твою загадку"));
      wrap.appendChild(
        p("tagline", `${imitatorName} не смог(ла) угадать. Остальные решают, была ли загадка нормальной. Если «нормальная» набирает половину голосов и больше, ты получишь 1 очко.`)
      );
      wrap.appendChild(clipRow("Твой оригинал", rv.originalUrl, false));
    } else {
      if (rv.gaveUp) {
        wrap.appendChild(heading("Загадка была нормальной?"));
        wrap.appendChild(
          p("tagline", `${imitatorName} не смог(ла) угадать. Послушайте оригинал и запись отгадывающего: загадка была честной или слишком сложной?`)
        );
        wrap.appendChild(clipRow(`1. Оригинал (${speakerName})`, rv.originalUrl, true));
        wrap.appendChild(clipRow(`2. Запись ${imitatorName}, перевёрнутая обратно`, rv.funnyUrl, false));
      } else {
        wrap.appendChild(heading("Засчитываем отгадку?"));
        wrap.appendChild(
          p(
            "tagline",
            rv.voterCount === 1
              ? "Решаете вдвоём: послушайте три записи и скажите, совпадает ли смысл."
              : "Послушайте три записи и решите, совпадает ли смысл."
          )
        );
        wrap.appendChild(clipRow(`1. Исходник (${speakerName})`, rv.originalUrl, true));
        wrap.appendChild(clipRow("2. Перевёрнутая запись", rv.funnyUrl, false));
        wrap.appendChild(clipRow(`3. Отгадка (${imitatorName})`, rv.guessAudioUrl, false));
      }

      const voted = rv.myVote !== null && rv.myVote !== undefined;
      const row = document.createElement("div");
      row.className = "row-actions";
      options.forEach((v) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = v.cls + (voted && rv.myVote === v.accept ? " selected" : "");
        btn.textContent = v.label;
        btn.disabled = voted;
        btn.addEventListener("click", async () => {
          row.querySelectorAll("button").forEach((b) => (b.disabled = true));
          btn.classList.add("selected");
          try {
            await reverseApi.vote(code, token, v.accept);
          } catch (e) {
            alert(e.message);
            row.querySelectorAll("button").forEach((b) => (b.disabled = false));
            btn.classList.remove("selected");
          }
        });
        row.appendChild(btn);
      });
      wrap.appendChild(row);
    }

    renderProgress(rv);
    wrap.appendChild(progress);
    updater = (s) => {
      if (s.reverse && s.reverse.phase === "voting") renderProgress(s.reverse);
    };

    // The vote can't be cut short: when someone stalls, the host removes them
    // from the players (the list in the game menu), and the vote closes by itself.
    if (state.me.isHost) {
      wrap.appendChild(
        p("hint", "Кто-то завис и не голосует? Уберите его из списка игроков в меню игры: голосование завершится само.")
      );
    }
  }

  // A labelled recording with its play button.
  function clipRow(label, url, primary) {
    const box = document.createElement("div");
    box.className = "rec-player";
    const title = document.createElement("span");
    title.className = "rec-player-title";
    title.textContent = label;
    box.appendChild(title);
    if (url) box.appendChild(createPlayButton(url, "Слушать", primary ? "btn btn-primary" : "btn"));
    return box;
  }

  function renderGuessing(wrap, state, token, rv) {
    wrap.appendChild(heading("Что было загадано?"));
    wrap.appendChild(
      p(
        "tagline",
        rv.isSpeaker
          ? `Игроки слушают то, что получилось у ${nameOf(state, rv.imitatorId)}, и выбирают фразу.`
          : "Послушай запись и выбери фразу, которую загадали."
      )
    );
    wrap.appendChild(createPlayButton(rv.guessUrl, "Прослушать запись", "btn btn-primary"));

    const answered = rv.myAnswer !== null && rv.myAnswer !== undefined;
    if (!rv.isSpeaker) {
      const options = document.createElement("div");
      options.className = "guess-options";
      rv.options.forEach((text, index) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "guess-option" + (answered && rv.myAnswer === index ? " selected" : "");
        btn.textContent = text;
        btn.disabled = answered;
        btn.addEventListener("click", async () => {
          options.querySelectorAll("button").forEach((b) => (b.disabled = true));
          btn.classList.add("selected");
          try {
            await reverseApi.answer(code, token, index);
          } catch (e) {
            alert(e.message);
            options.querySelectorAll("button").forEach((b) => (b.disabled = false));
            btn.classList.remove("selected");
          }
        });
        options.appendChild(btn);
      });
      wrap.appendChild(options);
    }

    const progress = document.createElement("p");
    progress.className = "tagline";
    const renderProgress = (r) => {
      const waiting = rv.isSpeaker || answered ? "Ждём ответов: " : "Ответили: ";
      progress.textContent = `${waiting}${r.answeredCount} из ${r.guesserCount}`;
    };
    renderProgress(rv);
    wrap.appendChild(progress);
    updater = (s) => {
      if (s.reverse && s.reverse.phase === "guessing") renderProgress(s.reverse);
    };

    if (state.me.isHost) {
      const revealBtn = document.createElement("button");
      revealBtn.className = "btn";
      revealBtn.textContent = "Показать ответ, не дожидаясь всех";
      revealBtn.addEventListener("click", async () => {
        revealBtn.disabled = true;
        try {
          await reverseApi.reveal(code, token);
        } catch (e) {
          alert(e.message);
          revealBtn.disabled = false;
        }
      });
      wrap.appendChild(revealBtn);
    }
  }

  // «Очки за раунд»: кто сколько получил и за что (как в Миражах).
  function pointsList(state, rv) {
    const gains = rv.gains || {};
    const everyone = state.players.concat(state.leftPlayers || []).filter((pl) => !pl.isDisplay);
    const ids = new Set(Object.keys(gains));
    const rows = everyone
      .filter((pl) => !pl.left || ids.has(pl.id))
      .slice()
      .sort((a, b) => (gains[b.id] ? gains[b.id].points : 0) - (gains[a.id] ? gains[a.id].points : 0) || b.totalScore - a.totalScore);
    const list = document.createElement("div");
    list.className = "rv-points";
    rows.forEach((pl) => {
      const g = gains[pl.id] || { points: 0, reasons: [] };
      const row = document.createElement("div");
      row.className = "rv-prow" + (pl.id === state.me.id ? " me" : "") + (g.points > 0 ? " got" : "");
      const why = g.reasons.length ? g.reasons.join(", ") : "в этом раунде слушал(а)";
      row.innerHTML = `<span class="rv-av">${avatarHtml(pl)}</span>
        <span class="rv-prow-who"><b>${escapeHtml(pl.name)}${leftMark(pl)}</b><small>${escapeHtml(why)}</small></span>
        <span class="rv-prow-pts"><b class="rv-gain">${g.points > 0 ? "+" + g.points : "0"}</b><small>всего ${pl.totalScore}</small></span>`;
      list.appendChild(row);
    });
    return list;
  }

  function renderRevealOwn(wrap, state, token, rv) {
    const speaker = nameOf(state, rv.speakerId);
    const imitator = nameOf(state, rv.imitatorId);
    const total = rv.yesCount + rv.noCount;
    wrap.appendChild(heading("Результат раунда"));
    const res = document.createElement("div");
    res.className = "guess-result" + (rv.accepted ? " correct" : " wrong");
    let line;
    let detail;
    if (rv.gaveUp) {
      line = `🤷 ${imitator} не смог(ла) угадать`;
      detail = total
        ? `Загадку назвали нормальной ${rv.yesCount} из ${total} слушателей${rv.accepted ? "" : ", этого мало"}`
        : "Слушателей нет, загадку не оценивали";
    } else if (rv.accepted) {
      line = "✅ Отгадку засчитали";
      detail = `«Засчитать» нажали ${rv.yesCount} из ${total}`;
    } else {
      line = "❌ Отгадку не засчитали";
      detail = total ? `«Засчитать» нажали только ${rv.yesCount} из ${total}` : "Никто не проголосовал";
    }
    res.innerHTML = `<div class="guess-result-text">${escapeHtml(line)}<br><small>${escapeHtml(detail)}</small></div>`;
    wrap.appendChild(res);
    wrap.appendChild(clipRow(`1. Оригинал (${speaker})`, rv.originalUrl, false));
    wrap.appendChild(clipRow("2. Перевёрнутая запись", rv.funnyUrl, false));
    if (rv.guessAudioUrl) wrap.appendChild(clipRow(`3. Отгадка (${imitator})`, rv.guessAudioUrl, false));
    if (rv.funnyUrl) wrap.appendChild(funnyPlayer(rv.funnyUrl, rv.roundNumber, speaker));
    wrap.appendChild(heading("Очки за раунд"));
    wrap.appendChild(pointsList(state, rv));
    appendNextButton(wrap, state, token, rv);
  }

  function appendNextButton(wrap, state, token, rv) {
    if (state.me.isHost) {
      const isLast = Boolean(rv.totalRounds) && rv.roundNumber >= rv.totalRounds;
      const nextBtn = document.createElement("button");
      nextBtn.className = "btn btn-primary";
      nextBtn.textContent = isLast ? "Показать итоги" : "Следующий раунд";
      nextBtn.addEventListener("click", async () => {
        nextBtn.disabled = true;
        try {
          await reverseApi.next(code, token);
        } catch (e) {
          alert(e.message);
          nextBtn.disabled = false;
        }
      });
      wrap.appendChild(nextBtn);
    } else {
      wrap.appendChild(p("tagline", "Ждём, пока хост продолжит…"));
    }
  }

  function renderReveal(wrap, state, token, rv) {
    if (rv.mode === "own") return renderRevealOwn(wrap, state, token, rv);
    wrap.appendChild(heading("Ответ"));

    const list = document.createElement("div");
    list.className = "guess-options";
    rv.options.forEach((text, index) => {
      const isCorrect = index === rv.correctIndex;
      const picked = rv.answers.filter((a) => a.optionIndex === index);
      const row = document.createElement("div");
      row.className = "guess-result" + (isCorrect ? " correct" : "") + (picked.length && !isCorrect ? " wrong" : "");
      const label = document.createElement("div");
      label.className = "guess-result-text";
      label.textContent = `${isCorrect ? "✅ " : ""}${text}`;
      row.appendChild(label);
      if (picked.length) {
        const chips = document.createElement("div");
        chips.className = "guess-result-chips";
        picked.forEach((a) => {
          const pl = state.players.find((x) => x.id === a.playerId);
          if (!pl) return;
          const chip = document.createElement("span");
          chip.className = "mini-chip";
          chip.innerHTML = `${avatarHtml(pl)}<span>${escapeHtml(pl.name)}</span>`;
          chips.appendChild(chip);
        });
        row.appendChild(chips);
      }
      list.appendChild(row);
    });
    wrap.appendChild(list);

    const speakerName = nameOf(state, rv.speakerId);

    const clips = document.createElement("div");
    clips.className = "row-actions";
    clips.appendChild(createPlayButton(rv.originalUrl, "Оригинал"));
    clips.appendChild(createPlayButton(rv.guessUrl, "Что услышали все"));
    wrap.appendChild(clips);
    if (rv.funnyUrl) wrap.appendChild(funnyPlayer(rv.funnyUrl, rv.roundNumber, speakerName));

    wrap.appendChild(heading("Очки за раунд"));
    wrap.appendChild(pointsList(state, rv));
    appendNextButton(wrap, state, token, rv);
  }

  // --- finished ---

  // Before leaving: the recordings are gone with the room, so offer to send them first.
  function confirmLeaveWithRecordings(recordings) {
    return new Promise((resolve) => {
      const overlay = document.createElement("div");
      overlay.className = "rv-sheet-overlay";
      overlay.innerHTML = `
        <div class="rv-sheet" role="dialog" aria-modal="true">
          <b>Выйти на главную?</b>
          <span>Записи раундов пропадут после выхода из игры. Сохраните понравившиеся.</span>
        </div>`;
      const sheet = overlay.firstElementChild;
      const close = (result) => {
        overlay.remove();
        resolve(result);
      };
      const shareBtn = document.createElement("button");
      shareBtn.type = "button";
      shareBtn.className = "btn btn-primary";
      shareBtn.textContent = "📤 Поделиться всеми записями";
      shareBtn.addEventListener("click", () => shareAllAudioFiles(recordings, shareText()));
      const leaveBtn = document.createElement("button");
      leaveBtn.type = "button";
      leaveBtn.className = "btn";
      leaveBtn.textContent = "Всё равно выйти";
      leaveBtn.addEventListener("click", () => close(true));
      const stayBtn = document.createElement("button");
      stayBtn.type = "button";
      stayBtn.className = "link-btn";
      stayBtn.textContent = "Остаться";
      stayBtn.addEventListener("click", () => close(false));
      sheet.appendChild(shareBtn);
      sheet.appendChild(leaveBtn);
      sheet.appendChild(stayBtn);
      document.body.appendChild(overlay);
    });
  }

  function renderFinished(wrap, state, token) {
    wrap.innerHTML = `<h1 class="logo">🏆 Игра окончена!</h1>`;
    const banner = endBanner(state);
    if (banner) wrap.appendChild(banner);
    // those who left stay in the table, marked «вышел»
    const everyone = state.players.concat(state.leftPlayers || []);
    const ranked = everyone
      .filter((pl) => !pl.isDisplay)
      .slice()
      .sort((a, b) => b.totalScore - a.totalScore);
    const best = ranked.find((pl) => !pl.left);
    if (best && best.totalScore > 0) {
      const win = document.createElement("div");
      win.className = "winner-banner";
      win.innerHTML = `${avatarHtml(best)}<div>Победитель: <b>${escapeHtml(best.name)}</b></div>`;
      wrap.appendChild(win);
    }
    wrap.appendChild(leaderboardEl(withRelations(state, everyone), friendCtx(state, code, token), true));

    (state.summary || []).forEach((r) => {
      const card = document.createElement("div");
      card.className = "fanty-summary-card";
      const who = r.correctNames.length ? r.correctNames.map(escapeHtml).join(", ") : "никто не угадал";
      const own = isOwn(state);
      card.innerHTML = `
        <p class="round-label">Раунд ${r.roundNumber} · ${escapeHtml(r.speakerName)}</p>
        ${r.phrase ? `<p class="prompt-text" style="font-size:16px">${escapeHtml(r.phrase)}</p>` : ""}
        <p class="hint" style="margin:8px 0 0">${own ? "Отгадал(а)" : "Угадали"}: ${who}</p>
      `;
      if (r.funnyUrl) card.appendChild(funnyPlayer(r.funnyUrl, r.roundNumber, r.speakerName));
      wrap.appendChild(card);
    });

    const recordings = (state.summary || [])
      .filter((r) => r.funnyUrl)
      .map((r) => ({ url: r.funnyUrl, filename: funnyFilename(r.roundNumber, r.speakerName) }));
    if (recordings.length) {
      const shareAllBtn = document.createElement("button");
      shareAllBtn.className = "btn";
      shareAllBtn.textContent = `📤 Поделиться всеми записями (${recordings.length})`;
      shareAllBtn.addEventListener("click", () => shareAllAudioFiles(recordings, shareText()));
      wrap.appendChild(shareAllBtn);
      wrap.appendChild(p("hint", "Записи пропадут после выхода из игры. Сохраните то, что понравилось."));
    }

    const again = rematchButton("reverse", state, code, token);
    if (again) wrap.appendChild(again);
    const homeBtn = document.createElement("button");
    homeBtn.className = "wz-cta";
    homeBtn.textContent = "На главную";
    homeBtn.addEventListener("click", async () => {
      if (recordings.length && !(await confirmLeaveWithRecordings(recordings))) return;
      homeBtn.disabled = true;
      const left = await leaveFinishedRoom(state, token, code);
      if (!left) homeBtn.disabled = false;
    });
    wrap.appendChild(homeBtn);
  }
}
