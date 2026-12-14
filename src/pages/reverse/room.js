import { api, authApi, reverseApi } from "../../api.js";
import { loadSession, saveSession, clearSession, getDeviceId } from "../../storage.js";
import { pickTestPlayer, testJoinMode } from "../../devTools.js";
import { renderLobbyView } from "../../lobby.js";
import { mountWizardFrame } from "../../wizard.js";
import { navigate } from "../../router.js";
import { createAvatarPicker, avatarHtml, parseAvatarValue } from "../../avatarPicker.js";
import { escapeHtml } from "../../utils.js";
import { createPlayButton, stopAllAudio, MAX_CHUNK_SECONDS, MAX_RECORD_SECONDS } from "../../audioTools.js";
import { createRecorderPanel } from "./recorderPanel.js";
import { createRecordingPlayer } from "../../recordingPlayer.js";
import { shareAllAudioFiles } from "../../audioShare.js";
import { renderSeatClaim } from "../../seatClaim.js";
import {
  clearClaimRequests,
  closePlayersPanel,
  openPlayersPanel,
  refreshPlayersPanel,
  syncClaimRequests,
} from "../../hostTools.js";

const POLL_MS = 1500;
const RANK_MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

// The funny recording of a round (the repeat turned back) is what gets sent
// on. The file is named after the player, never after the phrase, so the
// answer isn't given away.
const SHARE_TEXT = "Угадай, что я сказал(а)? 🎧 Играем в PLYNGER";

function funnyFilename(roundNumber, name) {
  const clean = String(name || "").replace(/[\\/:*?"<>|]+/g, "").trim() || "игрок";
  return `Наоборот — раунд ${roundNumber} — ${clean}.wav`;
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

function leaderboardEl(players) {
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
    row.innerHTML = `<span class="rank">${medal || rank}</span>${avatarHtml(p)}<span>${escapeHtml(
      p.name
    )}</span><span class="score-points">${p.totalScore}</span>`;
    list.appendChild(row);
  });
  return list;
}

function nameOf(state, playerId) {
  const p = state.players.find((x) => x.id === playerId);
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
  return `round${rv.roundNumber}:${rv.phase}:${role}:${answered}:${rv.originalDone}:${rv.imitationDone}:${intro}:${voted}`;
}

export function mountReverseRoomPage(container, code) {
  let pollTimer = null;
  let stopped = false;
  let lastState = null;
  let lastStatus = null;
  let sessionToken = null;
  let menuOpen = false;
  let closeArmedUntil = 0; // "close the room for everyone" needs a second tap
  let lastKey = null;
  let updater = null;
  // The imitator first hears the whole reversed recording, then goes through
  // it piece by piece. That step is purely local — remembered per round.
  let introDoneRound = null;
  let panels = [];

  function teardownView() {
    panels.forEach((panel) => panel.destroy());
    panels = [];
    updater = null;
  }

  function stop() {
    stopped = true;
    if (pollTimer) clearTimeout(pollTimer);
    teardownView();
    stopAllAudio();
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
        if (state.me.isHost) {
          syncClaimRequests({ code, token, claims: state.pendingClaims });
          refreshPlayersPanel();
        }
        const key = viewKey(state, introDoneRound);
        if (key !== lastKey) {
          lastKey = key;
          renderFull(state, token);
        } else if (updater) {
          updater(state);
        }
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

  // Who I am, plus a menu with the rarely needed actions.
  function drawTopBar(host, state, token) {
    host.innerHTML = "";
    const bar = document.createElement("div");
    bar.className = "pl-top";
    const me = document.createElement("div");
    me.className = "pl-me";
    me.innerHTML = `<span class="pl-me-avatar">${avatarHtml(state.me)}</span><span class="pl-me-name">${escapeHtml(state.me.name)}</span>`;
    bar.appendChild(me);
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "pl-menu-btn";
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

    const menu = document.createElement("div");
    menu.className = "pl-menu";
    // In the lobby the player list on the screen already does this.
    if (state.me.isHost && state.room.status !== "lobby") {
      const playersBtn = document.createElement("button");
      playersBtn.type = "button";
      playersBtn.textContent = "👥 Игроки";
      playersBtn.addEventListener("click", () => {
        menuOpen = false;
        drawTopBar(host, state, token);
        openPlayersPanel({
          code,
          token,
          getState: () => lastState,
          onChanged: async () => {
            lastState = await reverseApi.getState(code, token);
            lastKey = null;
            renderFull(lastState, token);
          },
        });
      });
      menu.appendChild(playersBtn);
    }
    const leaveBtn = document.createElement("button");
    leaveBtn.type = "button";
    leaveBtn.className = "danger";
    leaveBtn.textContent = "🚪 Выйти из комнаты";
    leaveBtn.addEventListener("click", async () => {
      leaveBtn.disabled = true;
      const left = await leaveRoom(state, token, code);
      if (!left) leaveBtn.disabled = false;
    });
    menu.appendChild(leaveBtn);
    // the most drastic action goes last
    if (state.me.isHost) {
      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "danger";
      closeBtn.textContent = Date.now() < closeArmedUntil ? "⚠️ Точно закрыть для всех?" : "🗑 Закрыть комнату";
      closeBtn.addEventListener("click", async () => {
        if (Date.now() >= closeArmedUntil) {
          closeArmedUntil = Date.now() + 6000;
          drawTopBar(host, state, token);
          return;
        }
        closeBtn.disabled = true;
        try {
          await api.discardRoom(code, token);
          clearSession(code);
          navigate("/");
        } catch (e) {
          closeArmedUntil = 0;
          alert(e.message);
          closeBtn.disabled = false;
        }
      });
      menu.appendChild(closeBtn);
    }
    host.appendChild(menu);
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
      isOwn(state) ? "Режим: свои фразы. Фразы придумываете вы сами и записываете голосом." : "Режим: загадывает компьютер.",
      "🎙 Каждому понадобится микрофон на своём телефоне.",
    ];
    if (players.length >= state.minPlayers) {
      const rounds = players.length * (players.length - 1);
      notes.push(`Каждый загадает каждому: раундов будет ${rounds}. Хост может завершить игру раньше.`);
    }
    renderLobbyView(wrap, state, token, code, {
      roomPath: `/reverse/r/${code}`,
      gameTitle: "Наоборот",
      showSteps: true,
      stepsTotal: 4,
      startGame: () => reverseApi.start(code, token),
      notes,
    });
  }

  // --- round ---

  function roundLabel(rv) {
    const el = document.createElement("div");
    el.className = "pl-round";
    const pct = Math.round((rv.roundNumber / rv.totalRounds) * 100);
    el.innerHTML = `
      <div class="pl-round-row"><b>Раунд ${rv.roundNumber} из ${rv.totalRounds}</b></div>
      <div class="wz-bar"><i style="width:${pct}%"></i></div>
    `;
    return el;
  }

  function renderRound(wrap, state, token) {
    const rv = state.reverse;
    wrap.appendChild(roundLabel(rv));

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
      const role = id === rv.speakerId ? "загадывает" : id === rv.imitatorId ? "повторяет" : "угадывает";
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
      wrap.appendChild(
        secretWarning(
          "<b>🤫 Никто не должен слышать, как ты записываешь!</b><br/>Если вы сидите рядом — отойди в другую комнату или хотя бы подальше от всех."
        )
      );
      wrap.appendChild(
        p(
          "tagline",
          "Скажи в микрофон любую короткую фразу или спой строчку. Печатать ничего не нужно. Остальные услышат её только задом наперёд."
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
    if (rv.isSpeaker) {
      wrap.appendChild(heading("Твоя фраза"));
      wrap.appendChild(
        secretWarning(
          "<b>🤫 Никто не должен слышать, как ты записываешь!</b><br/>Если вы сидите рядом — отойди в другую комнату или хотя бы подальше от всех. Иначе остальные узнают фразу ещё до игры."
        )
      );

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
    wrap.appendChild(rolesCard(state, rv));
    if (rv.isSpeaker && rv.phrase) {
      wrap.appendChild(p("hint", `Твоя фраза: «${rv.phrase}»`));
    }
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
      if (rv.listenUrl) wrap.appendChild(createPlayButton(rv.listenUrl, "Прослушать запись", "btn btn-primary"));
      const panel = createRecorderPanel({
        idleLabel: "🎙 Записать отгадку",
        submitLabel: "✅ Отправить отгадку",
        maxSeconds: MAX_RECORD_SECONDS,
        onSubmit: (blob) => reverseApi.uploadGuess(code, token, blob),
      });
      panels.push(panel);
      wrap.appendChild(panel.element);
      return;
    }
    wrap.appendChild(heading("🎙 Записывает отгадку"));
    wrap.appendChild(p("tagline", `${nameOf(state, rv.imitatorId)} записывает отгадку…`));
    wrap.appendChild(rolesCard(state, rv));
  }

  // «Свои фразы»: everyone but the guesser listens to the three recordings and votes.
  function renderVoting(wrap, state, token, rv) {
    const progress = document.createElement("p");
    progress.className = "tagline";
    const renderProgress = (r) => {
      progress.textContent = `Проголосовали ${r.votedCount} из ${r.voterCount}`;
    };

    if (rv.isImitator) {
      wrap.appendChild(heading("Решаем, засчитать ли"));
      wrap.appendChild(p("tagline", "Остальные слушают исходник и твою отгадку. Голоса скрыты до конца, сам ты не голосуешь."));
      wrap.appendChild(clipRow("Твоя отгадка", rv.guessAudioUrl, true));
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
      wrap.appendChild(clipRow(`1. Исходник (${nameOf(state, rv.speakerId)})`, rv.originalUrl, true));
      wrap.appendChild(clipRow("2. Перевёрнутая запись", rv.funnyUrl, false));
      wrap.appendChild(clipRow(`3. Отгадка (${nameOf(state, rv.imitatorId)})`, rv.guessAudioUrl, false));

      const voted = rv.myVote !== null && rv.myVote !== undefined;
      const row = document.createElement("div");
      row.className = "row-actions";
      [
        { accept: true, label: "✅ Засчитать", cls: "btn rv-vote-yes" },
        { accept: false, label: "❌ Нет", cls: "btn rv-vote-no" },
      ].forEach((v) => {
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

    if (state.me.isHost) {
      const endBtn = document.createElement("button");
      endBtn.className = "btn";
      endBtn.textContent = "Завершить голосование";
      endBtn.addEventListener("click", async () => {
        endBtn.disabled = true;
        try {
          await reverseApi.reveal(code, token);
        } catch (e) {
          alert(e.message);
          endBtn.disabled = false;
        }
      });
      wrap.appendChild(endBtn);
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

  function renderRevealOwn(wrap, state, token, rv) {
    wrap.appendChild(heading("Ответ"));
    const res = document.createElement("div");
    res.className = "guess-result" + (rv.accepted ? " correct" : " wrong");
    const total = rv.yesCount + rv.noCount;
    res.innerHTML = `<div class="guess-result-text">${
      rv.accepted ? "✅ Засчитано" : "❌ Не засчитано"
    } · ${rv.yesCount} из ${total} «за»</div>`;
    wrap.appendChild(res);
    wrap.appendChild(
      p(
        "tagline",
        rv.accepted
          ? `${nameOf(state, rv.imitatorId)} получает 2 очка, ${nameOf(state, rv.speakerId)} — 1.`
          : "Очков в этом раунде нет."
      )
    );
    wrap.appendChild(clipRow("1. Исходник", rv.originalUrl, false));
    wrap.appendChild(clipRow("2. Перевёрнутая запись", rv.funnyUrl, false));
    wrap.appendChild(clipRow("3. Отгадка", rv.guessAudioUrl, false));
    if (rv.funnyUrl) wrap.appendChild(funnyPlayer(rv.funnyUrl, rv.roundNumber, nameOf(state, rv.speakerId)));
    wrap.appendChild(heading("Очки"));
    wrap.appendChild(leaderboardEl(state.players));
    appendNextButton(wrap, state, token, rv);
  }

  function appendNextButton(wrap, state, token, rv) {
    if (state.me.isHost) {
      const isLast = rv.roundNumber >= rv.totalRounds;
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

    const correctCount = rv.answers.filter((a) => a.correct).length;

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
    if (correctCount > 0) {
      wrap.appendChild(
        p(
          "tagline",
          `Угадавшие получают по 1 очку, а ${speakerName} — ещё ${correctCount} за чёткую речь.`
        )
      );
    } else {
      wrap.appendChild(p("tagline", "Никто не угадал — очков в этом раунде нет."));
    }

    const clips = document.createElement("div");
    clips.className = "row-actions";
    clips.appendChild(createPlayButton(rv.originalUrl, "Оригинал"));
    clips.appendChild(createPlayButton(rv.guessUrl, "Что услышали все"));
    wrap.appendChild(clips);
    if (rv.funnyUrl) wrap.appendChild(funnyPlayer(rv.funnyUrl, rv.roundNumber, speakerName));

    wrap.appendChild(heading("Очки"));
    wrap.appendChild(leaderboardEl(state.players));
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
          <span>Записи раундов пропадут после выхода из комнаты. Сохраните понравившиеся.</span>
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
    const ranked = state.players
      .filter((pl) => !pl.isDisplay)
      .slice()
      .sort((a, b) => b.totalScore - a.totalScore);
    if (ranked.length && ranked[0].totalScore > 0) {
      const win = document.createElement("div");
      win.className = "winner-banner";
      win.innerHTML = `${avatarHtml(ranked[0])}<div>Победитель: <b>${escapeHtml(ranked[0].name)}</b></div>`;
      wrap.appendChild(win);
    }
    wrap.appendChild(leaderboardEl(state.players));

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
      wrap.appendChild(p("hint", "Записи пропадут после выхода из комнаты. Сохраните то, что понравилось."));
    }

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
