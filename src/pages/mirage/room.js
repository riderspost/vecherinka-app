import { rematchButton, followRematch } from "../../onlineUi.js";
import { sameSig } from "../../renderGuard.js";
import { api, authApi, mirageApi } from "../../api.js";
import { loadSession, saveSession, clearSession, getDeviceId } from "../../storage.js";
import { pickTestPlayer, testJoinMode } from "../../devTools.js";
import { renderLobbyView } from "../../lobby.js";
import { mountWizardFrame } from "../../wizard.js";
import { navigate } from "../../router.js";
import { createAvatarPicker, avatarHtml, parseAvatarValue } from "../../avatarPicker.js";
import { avatarWithBadge, decorateScoreRow, friendCtx, withRelations } from "../../friendBadges.js";
import { escapeHtml } from "../../utils.js";
import { secretBanner, SECRET_TEXTS } from "../../secretBanner.js";
import { renderSeatClaim } from "../../seatClaim.js";
import { openLightbox } from "../../lightbox.js";
import { drawGameBar, endBanner, leftMark, showGoneScreen, watchDepartures, closeGameMenu, gameMenuIsOpen, openTvLinkSheet } from "../../gameMenu.js";
import { startRecording, recordingErrorMessage, createPlayButton, stopAllAudio } from "../../audioTools.js";
import {
  clearClaimRequests,
  closePlayersPanel,
  refreshPlayersPanel,
  syncClaimRequests,
} from "../../hostTools.js";

// Highest score first; equal scores keep a stable order (by name).
const byScoreDesc = (a, b) => b.totalScore - a.totalScore || String(a.name || "").localeCompare(String(b.name || ""), "ru");

const POLL_MS = 1500;
const MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };
const MAX_CLUE_SECONDS = 15;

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

function signed(n) {
  return n > 0 ? `+${n}` : String(n);
}

function avatarsRow(players, className = "mr-avatars") {
  return `<span class="${className}">${players.map((pl) => `<span class="mr-av" title="${escapeHtml(pl.name)}">${avatarHtml(pl)}</span>`).join("")}</span>`;
}

// ---- the page ----

export function mountMirageRoomPage(container, code) {
  closeGameMenu();
  let pollTimer = null;
  let stopped = false;
  let lastState = null;
  let lastStatus = null;
  let sessionToken = null;
  let lastKey = null;
  let updater = null;
  // what a player is in the middle of, kept across redraws
  let selectedId = null; // the card chosen to put on the table
  let draft = { round: 0, cardId: null, text: "" }; // the storyteller's card and clue
  let recStatus = "idle"; // idle | starting | recording | saving
  let recHandle = null;
  let recSeconds = 0;
  let recError = "";
  let resultStep = { round: 0, step: 1 }; // the result of a round is shown in two steps
  let lastRendered = { phase: null, round: 0 }; // what was on screen before this redraw
  let introTimers = []; // the shuffle-and-flip when everybody has put a card down
  let seenRound = 0;
  let votedPending = false; // the last vote has just come in: show «Все проголосовали!»
  let placedPending = false; // the storyteller has just put the card down: toast for the others
  let revealAnim = false; // the votes have just come in: the votes fly to the cards, then the real card is turned
  let introPending = false; // everybody has just put a card down: play the shuffle and flip
  let seenPlaced = new Set(); // cards already on the table (so only a new one drops in)

  function teardownView() {
    updater = null;
    introTimers.forEach((id) => clearTimeout(id));
    introTimers = [];
    document.querySelectorAll(".mr-intro, .mr-allvoted").forEach((n) => n.remove());
    stopAllAudio();
    if (recHandle) {
      recHandle.cancel();
      recHandle = null;
      recStatus = "idle";
    }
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

  // The result of a round is shown in two steps; the step belongs to the round.
  function resultStepFor(m) {
    // The host moves everybody on, so the step comes from the server.
    return { round: m.roundNumber, step: m.result && m.result.step === 2 ? 2 : 1 };
  }

  // What the screen shows changes only when this key changes; between changes
  // the DOM is left alone (a half-typed clue or a playing clip must not be
  // torn down by every poll) and a small `updater` patches the live bits.
  function viewKey(state) {
    const status = state.room.status;
    const m = state.mirage;
    if (status === "lobby") {
      const who = state.players.map((pl) => `${pl.id}${pl.online ? "+" : "-"}`).join(",");
      return `lobby:${who}:${state.canStart}:${state.me.isHost}:${m && m.oneRoom ? 1 : 0}`;
    }
    if (!m) return "playing";
    if (status === "finished" || m.phase === "finished") return "finished";
    switch (m.phase) {
      case "clue":
        return `clue:${m.roundNumber}:${m.isStoryteller}:${m.clueAudioUrl ? 1 : 0}`;
      case "pick":
        return `pick:${m.roundNumber}:${m.isStoryteller}:${m.myCard ? m.myCard.id : 0}`;
      case "vote":
        return `vote:${m.roundNumber}:${m.isStoryteller}:${m.myVote || 0}`;
      case "result":
        return `result:${m.roundNumber}:${resultStepFor(m).step}`;
      default:
        return m.phase;
    }
  }

  function startPolling(token) {
    sessionToken = token;
    async function tick() {
      if (stopped) return;
      try {
        const state = await mirageApi.getState(code, token);
        apply(state, token);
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

  function apply(state, token) {
    lastState = state;
    lastStatus = state.room.status;
    watchDepartures(state, code);
    if (followRematch(state, code)) return;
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
      apply(await mirageApi.getState(code, sessionToken), sessionToken);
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
    const m = state.mirage;
    const phase = m && m.phase;
    const SKIP_TEXT = {
      clue: "Передать ход следующему игроку?",
      pick: "Положить карты за тех, кто ещё не выбрал?",
      vote: "Подвести итоги, не дожидаясь тех, кто не проголосовал?",
    };
    const extraItems = [];
    if (m && m.oneRoom && !state.me.isDisplay) {
      extraItems.push({
        text: "📺 Ссылка для ТВ-экрана",
        run: () => openTvLinkSheet(`/mirage/r/${code}/display`),
      });
    }
    if (state.me.isHost && SKIP_TEXT[phase]) {
      extraItems.push({
        text: "⏭ Не ждать отставших",
        run: async () => {
          if (!confirm(SKIP_TEXT[phase])) return;
          try {
            await mirageApi.skip(code, token);
            await refresh();
          } catch (e) {
            alert(e.message);
          }
        },
      });
    }
    drawGameBar(host, {
      gameType: "mirage",
      code,
      token,
      state,
      roundText: m && m.roundNumber ? `Раунд ${m.roundNumber}` : null,
      getState: () => lastState,
      onChanged: async () => {
        lastState = await mirageApi.getState(code, token);
        lastKey = null;
        apply(lastState, token);
      },
      endGame: () => mirageApi.end(code, token),
      extraItems,
    });
  }

  // ---- drawing a screen ----

  function playersMap(state) {
    // those who left are still named in the results of the rounds they took part in
    return Object.fromEntries(state.players.concat(state.leftPlayers || []).map((pl) => [pl.id, pl]));
  }

  function renderFull(state, token) {
    teardownView();
    selectedId = null;
    container.innerHTML = "";
    const page = el("div", "room-page pl-room hat-room mirage-room");
    const barHost = el("div", "pl-top-host");
    page.appendChild(barHost);
    drawTopBar(barHost, state, token);
    const wrap = el("div", "screen room-screen");
    page.appendChild(wrap);
    container.appendChild(page);

    const before = lastRendered;
    lastRendered = { phase: state.mirage ? state.mirage.phase : "lobby", round: state.mirage ? state.mirage.roundNumber : 0 };
    if (state.room.status === "lobby") return renderLobby(wrap, state, token);
    const m = state.mirage;
    if (!m) return;
    if (m.phase === "pick" && before.phase === "clue" && before.round === m.roundNumber && !m.isStoryteller) placedPending = true;
    if (m.phase === "vote" && before.phase === "pick" && before.round === m.roundNumber) introPending = true;
    if (m.phase === "result" && before.phase === "vote" && before.round === m.roundNumber) votedPending = true;
    if (state.room.status === "finished" || m.phase === "finished") return renderFinished(wrap, state, token, m);
    wrap.appendChild(roundHeader(state, m));
    const screens = { clue: renderClue, pick: renderPick, vote: renderVote, result: renderResult };
    if (screens[m.phase]) screens[m.phase](wrap, state, token, m);
  }

  function renderLobby(wrap, state, token) {
    const m = state.mirage || {};
    renderLobbyView(wrap, state, token, code, {
      roomPath: `/mirage/r/${code}`,
      gameTitle: "Миражи",
      gameType: "mirage",
      tvPath: m.oneRoom ? `/mirage/r/${code}/display` : null,
      showSteps: false,
      startGame: () => mirageApi.start(code, token),
    });
    // The mode under the invitation: the host can change it, the others see it.
    const modes = [
      { icon: "🌐", name: "На расстоянии", text: "Каждый у себя: пишем ассоциацию или записываем голосом" },
      { icon: "🗣", name: "Сидим рядом", text: "Говорим ассоциацию вслух, писать не нужно" },
    ];
    const cur = modes[m.oneRoom ? 1 : 0];
    const hostPl = state.players.find((pl) => pl.isHost);
    const chip = el(
      "div",
      "mm-chip" + (state.me.isHost ? "" : " ro"),
      `<span>${cur.icon} ${escapeHtml(cur.name)}${state.me.isHost ? "" : ` · выбрал(а) ${escapeHtml(hostPl ? hostPl.name : "хост")}`}</span>${
        state.me.isHost ? "<u>Сменить</u>" : ""
      }`
    );
    // у ведущего режим стоит под QR, у остальных (QR нет) под заголовком
    const anchor = wrap.querySelector(".wz-invite") || wrap.querySelector(".wz-nav");
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(chip, anchor.nextSibling);
    if (!state.me.isHost) return;
    chip.addEventListener("click", () => {
      const overlay = el("div", "mm-overlay");
      const sheet = el("div", "mm-sheet", `<div class="mm-sheet-t">Где вы сидите?</div><div class="mm-seg"></div><p class="mm-hint"></p>`);
      const segEl = sheet.querySelector(".mm-seg");
      sheet.querySelector(".mm-hint").textContent = cur.text;
      const close = () => overlay.remove();
      modes.forEach((mode, i) => {
        const btn = el("button", Number(Boolean(m.oneRoom)) === i ? "on" : "", `${mode.icon} ${escapeHtml(mode.name)}`);
        btn.type = "button";
        btn.addEventListener("click", async () => {
          try {
            if (Boolean(i) !== Boolean(m.oneRoom)) await mirageApi.settings(code, token, Boolean(i));
            close();
            await refresh();
          } catch (e) {
            alert(e.message);
          }
        });
        segEl.appendChild(btn);
      });
      overlay.appendChild(sheet);
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) close();
      });
      wrap.appendChild(overlay);
    });
  }

  // The round number, who is telling and everybody's points.
  function roundHeader(state, m) {
    const head = el("div", "mr-head");
    const players = state.players.filter((pl) => !pl.isDisplay).sort(byScoreDesc);
    head.innerHTML = `
      <span class="hat-roundtag">Раунд ${m.roundNumber} · до ${m.winScore} очков</span>
      <div class="mr-scores">${players
        .map(
          (pl) => `<div class="mr-score${pl.id === m.storytellerId ? " teller" : ""}${pl.id === state.me.id ? " me" : ""}">
            <span class="mr-av">${avatarHtml(pl)}</span><b>${pl.totalScore}</b>${pl.id === m.storytellerId ? "<i>🎤</i>" : ""}
          </div>`
        )
        .join("")}</div>`;
    return head;
  }

  // The association: a phrase, a recording, or "said out loud".
  function clueBox(m, teller) {
    const box = el("div", "mr-clue");
    let body = "";
    if (m.clue && m.clue.text) body = `<b>«${escapeHtml(m.clue.text)}»</b>`;
    else if (!(m.clue && m.clue.audioUrl)) body = `<b>🗣 Ассоциация звучит вслух</b>`;
    box.innerHTML = `<small>${escapeHtml(teller ? teller.name : "Ведущий")} загадал(а):</small>${body}`;
    if (m.clue && m.clue.audioUrl) box.appendChild(createPlayButton(m.clue.audioUrl, "Послушать ассоциацию", "btn mr-play"));
    return box;
  }

  // Your cards in a row to swipe through. Tap picks one (when `selectable`), the
  // magnifier opens it full screen.
  function handRibbon(m, { selectable, onSelect, selected, badgeId }) {
    const row = el("div", "mr-ribbon");
    const urls = m.hand.map((c) => c.url);
    m.hand.forEach((c, i) => {
      const card = el("div", "mr-card" + (selected === c.id ? " sel" : ""));
      card.innerHTML = `<img src="${c.url}" alt="Карта ${i + 1}" draggable="false"><button type="button" class="mr-zoom" aria-label="Рассмотреть">🔍</button><span class="mr-num">${i + 1}</span>${c.id === badgeId ? '<span class="mr-ontable">на столе</span>' : ""}`;
      const choose = () => {
        row.querySelectorAll(".mr-card").forEach((n) => n.classList.toggle("sel", n === card));
        onSelect(c.id);
      };
      card.querySelector(".mr-zoom").addEventListener("click", (e) => {
        e.stopPropagation();
        // from the full-screen view the card can be chosen too
        openLightbox(urls, i, selectable ? { label: "Выбрать эту карту", onClick: (k) => {
          const target = row.querySelectorAll(".mr-card")[k];
          if (target) target.scrollIntoView({ behavior: "smooth", inline: "center", block: "nearest" });
          row.querySelectorAll(".mr-card").forEach((n, idx) => n.classList.toggle("sel", idx === k));
          onSelect(m.hand[k].id);
        } } : null);
      });
      card.addEventListener("click", () => {
        if (!selectable) return openLightbox(urls, i);
        choose();
      });
      row.appendChild(card);
    });
    return row;
  }

  function waitingList(placed, byId, doneText, waitText) {
    return (placed || [])
      .map((x) => {
        const pl = byId[x.playerId];
        if (!pl) return "";
        return `<div class="mr-wait ${x.done ? "done" : ""}"><span class="mr-av">${avatarHtml(pl)}</span><span>${escapeHtml(pl.name)}</span><em>${
          x.done ? doneText : waitText
        }</em></div>`;
      })
      .join("");
  }

  // The table: a face-down card with the avatar of whoever put it there, a dashed place for the rest.
  function tableStrip(wrap, slots0, state) {
    const strip = el("div", "mr-table");
    const count = el("div", "mr-deck");
    wrap.appendChild(strip);
    wrap.appendChild(count);
    const paint = (slots, st) => {
      const byId2 = playersMap(st);
      slots = slots.filter((slot) => !(byId2[slot.playerId] && byId2[slot.playerId].isDisplay));
      const ssig = slots.map((slot) => { const pl = byId2[slot.playerId]; return [slot.playerId, slot.done, pl && pl.name, pl && pl.avatarType, pl && pl.avatarValue]; });
      if (sameSig(strip, ssig)) return;
      strip.innerHTML = slots
        .map((slot) => {
          const pl = byId2[slot.playerId];
          if (!pl) return "";
          const fresh = slot.done && !seenPlaced.has(slot.playerId);
          return `<div class="mr-seat">${
            slot.done ? `<div class="mr-back${fresh ? " drop" : ""}"></div>` : '<div class="mr-empty">ждём</div>'
          }<span class="mr-av">${avatarHtml(pl)}</span><small>${escapeHtml(pl.name)}</small></div>`;
        })
        .join("");
      slots.forEach((slot) => slot.done && seenPlaced.add(slot.playerId));
      const done = slots.filter((x) => x.done).length;
      count.textContent =
        done === slots.length ? "Все карты на столе!" : done === 0 ? "Стол пока пуст" : `На столе ${done} из ${slots.length} карт`;
    };
    paint(slots0, state);
    return paint;
  }

  function emptySlots(state) {
    return state.players.filter((pl) => !pl.isDisplay).map((pl) => ({ playerId: pl.id, done: false }));
  }

  // ---- the storyteller picks a card and gives the clue ----

  function renderClue(wrap, state, token, m) {
    const byId = playersMap(state);
    if (draft.round !== m.roundNumber) draft = { round: m.roundNumber, cardId: null, text: "" };
    if (!m.isStoryteller) {
      const teller = byId[m.storytellerId];
      wrap.appendChild(heading(`${teller ? teller.name : "Ведущий"} загадывает карту`));
      wrap.appendChild(
        p(
          "tagline",
          m.oneRoom
            ? "Слушайте ассоциацию вслух. А пока присмотритесь к своим картам."
            : "Скоро появится ассоциация. А пока присмотритесь к своим картам."
        )
      );
      seenPlaced = new Set();
      tableStrip(wrap, emptySlots(state), state);
      wrap.appendChild(el("div", "mr-hint", "Ваши карты, тап: рассмотреть"));
      {
        const secret = secretBanner(code, SECRET_TEXTS.mirage);
        if (secret) wrap.appendChild(secret);
      }
      wrap.appendChild(handRibbon(m, { selectable: false }));
      wrap.appendChild(el("div", "mr-deck", `В колоде ещё ${m.deckLeft}`));
      return;
    }

    seenPlaced = new Set();
    tableStrip(wrap, emptySlots(state), state);
    wrap.appendChild(heading("Ваш ход: загадайте карту"));
    wrap.appendChild(
      p("tagline", "Выберите карту и дайте ассоциацию. Нужно, чтобы её угадали не все, но хоть кто-то.")
    );
    const cta = el("button", "wz-cta");
    cta.type = "button";
    cta.textContent = "Загадать";
    const refreshCta = () => {
      const hasClue = m.oneRoom || draft.text.trim() || m.clueAudioUrl;
      cta.disabled = !(draft.cardId && hasClue);
    };
    {
      const secret = secretBanner(code, SECRET_TEXTS.mirage);
      if (secret) wrap.appendChild(secret);
    }
    wrap.appendChild(
      handRibbon(m, {
        selectable: true,
        selected: draft.cardId,
        onSelect: (id) => {
          draft.cardId = id;
          refreshCta();
        },
      })
    );

    if (m.oneRoom) {
      wrap.appendChild(el("div", "mr-clue-note", "🗣 Скажите ассоциацию вслух, писать её не нужно."));
    } else {
      const input = el("input", "text-input");
      input.type = "text";
      input.placeholder = "Ваша ассоциация";
      input.maxLength = m.clueMaxLen;
      input.autocomplete = "off";
      input.value = draft.text;
      input.addEventListener("input", () => {
        draft.text = input.value;
        refreshCta();
      });
      wrap.appendChild(input);
      wrap.appendChild(recorderBlock(m, token));
    }

    const err = el("div", "error-msg");
    wrap.appendChild(err);
    cta.addEventListener("click", async () => {
      cta.disabled = true;
      err.textContent = "";
      try {
        await mirageApi.clue(code, token, draft.cardId, m.oneRoom ? "" : draft.text);
        await refresh();
      } catch (e) {
        err.textContent = e.message;
        refreshCta();
      }
    });
    wrap.appendChild(cta);
    refreshCta();
  }

  // The clue can also be said into the microphone (up to 15 seconds).
  function recorderBlock(m, token) {
    const box = el("div", "mr-rec");
    let tickEl = null; // the seconds counter; only its text changes while recording
    const tickText = () => `● Запись ${Math.floor(recSeconds)} с из ${MAX_CLUE_SECONDS}`;
    function draw() {
      tickEl = null;
      box.innerHTML = "";
      if (recStatus === "recording") {
        const stopBtn = el("button", "btn mr-rec-stop", "⏹ Готово");
        stopBtn.type = "button";
        stopBtn.addEventListener("click", () => recHandle && recHandle.stop());
        tickEl = el("span", "mr-rec-dot", tickText());
        box.appendChild(tickEl);
        box.appendChild(stopBtn);
      } else if (recStatus === "starting" || recStatus === "saving") {
        box.appendChild(el("span", "mr-rec-dot", recStatus === "saving" ? "Сохраняем запись…" : "Включаем микрофон…"));
      } else if (m.clueAudioUrl) {
        box.appendChild(createPlayButton(m.clueAudioUrl, "Послушать запись", "btn mr-play"));
        const del = el("button", "btn mr-rec-del", "Удалить");
        del.type = "button";
        del.addEventListener("click", async () => {
          del.disabled = true;
          try {
            await mirageApi.clearClueAudio(code, token);
            await refresh();
          } catch (e) {
            alert(e.message);
          }
        });
        box.appendChild(del);
      } else {
        const rec = el("button", "btn mr-rec-start", "🎙 Или запишите голосом");
        rec.type = "button";
        rec.addEventListener("click", begin);
        box.appendChild(rec);
      }
      if (recError) box.appendChild(el("div", "error-msg", escapeHtml(recError)));
    }
    async function begin() {
      recError = "";
      recStatus = "starting";
      draw();
      try {
        recHandle = await startRecording({
          maxSeconds: MAX_CLUE_SECONDS,
          onTick: (s) => {
            recSeconds = s;
            // Redrawing the whole block here replaced the «Готово» button every
            // 100 ms, so a tap on it was lost. Only the counter text is updated.
            if (recStatus === "recording" && tickEl) tickEl.textContent = tickText();
          },
        });
        recStatus = "recording";
        draw();
        recHandle.result
          .then(async ({ blob }) => {
            recStatus = "saving";
            recHandle = null;
            draw();
            try {
              await mirageApi.uploadClue(code, token, blob);
              recStatus = "idle";
              await refresh();
            } catch (e) {
              recStatus = "idle";
              recError = e.message;
              draw();
            }
          })
          .catch((e) => {
            recStatus = "idle";
            recHandle = null;
            recError = recordingErrorMessage(e);
            draw();
          });
      } catch (e) {
        recStatus = "idle";
        recError = recordingErrorMessage(e);
        draw();
      }
    }
    draw();
    return box;
  }

  // ---- everybody else puts in a card ----

  function renderPick(wrap, state, token, m) {
    const byId = playersMap(state);
    const teller = byId[m.storytellerId];
    const clueEl = clueBox(m, teller);
    wrap.appendChild(clueEl);
    if (placedPending) {
      placedPending = false;
      clueEl.classList.add("slide-in");
      playPlaced(teller);
    }
    if (m.roundNumber !== seenRound) {
      seenRound = m.roundNumber;
      seenPlaced = new Set();
    }
    const paintTable = tableStrip(wrap, m.slots || [], state);
    updater = (s2) => s2.mirage && s2.mirage.phase === "pick" && paintTable(s2.mirage.slots || [], s2);

    if (m.isStoryteller) {
      wrap.appendChild(p("tagline", "Вы загадали эту карту. Ждём остальных."));
      return;
    }

    const placedId = m.myCard ? m.myCard.id : null;
    // after putting a card down it stays in the ribbon (marked) so it can be swapped before voting starts
    const all = placedId ? { ...m, hand: [m.myCard, ...m.hand] } : m;
    wrap.appendChild(heading(placedId ? "Ваша карта на столе" : "Какая карта подходит лучше всего?"));
    if (placedId) wrap.appendChild(p("tagline", "Можно поменять, пока не начато голосование."));
    selectedId = placedId;
    const sheet = el("div", "mr-sheet");
    sheet.hidden = true;
    sheet.innerHTML = `<div>${placedId ? "Поменять карту на столе на эту?" : "Положить эту карту на стол? Пока все не положили, её можно поменять."}</div>`;
    const no = el("button", "btn mr-no", "Нет");
    const yes = el("button", "btn mr-yes", placedId ? "Да, поменять" : "Да, на стол");
    no.type = yes.type = "button";
    const buttons = el("div", "mr-sheet-btns");
    buttons.append(no, yes);
    sheet.appendChild(buttons);
    {
      const secret = secretBanner(code, SECRET_TEXTS.mirage);
      if (secret) wrap.appendChild(secret);
    }
    const ribbon = handRibbon(all, {
      selectable: true,
      selected: placedId,
      badgeId: placedId,
      onSelect: (id) => {
        selectedId = id;
        sheet.hidden = id === placedId;
      },
    });
    wrap.appendChild(ribbon);
    wrap.appendChild(el("div", "mr-deck", "Тап по карте выбирает её, 🔍 увеличивает"));
    no.addEventListener("click", () => {
      selectedId = placedId;
      sheet.hidden = true;
      ribbon.querySelectorAll(".mr-card").forEach((n, i) => n.classList.toggle("sel", all.hand[i].id === placedId));
    });
    yes.addEventListener("click", async () => {
      yes.disabled = no.disabled = true;
      try {
        await mirageApi.place(code, token, selectedId);
        await refresh();
      } catch (e) {
        alert(e.message);
        yes.disabled = no.disabled = false;
      }
    });
    wrap.appendChild(sheet);
  }

  // ---- voting ----

  function renderVote(wrap, state, token, m) {
    const teller = playersMap(state)[m.storytellerId];
    wrap.appendChild(clueBox(m, teller));
    const table = m.table;
    wrap.appendChild(heading("Какая карта загадана?"));
    // the cards are laid out like on a table: 2×2 for four cards, three columns for any other number
    const carousel = el("div", `mr-grid ${table.length === 4 ? "cols2" : "cols3"}`);
    wrap.appendChild(carousel);
    const waits = el("div", "mr-waits");
    wrap.appendChild(waits);
    const ctaBox = el("div", "mr-cta");
    wrap.appendChild(ctaBox);

    let current = Math.max(0, table.findIndex((c) => (m.myVote ? c.cardId === m.myVote : !c.mine)));
    const slides = table.map((c, i) => {
      const slide = el(
        "div",
        "mr-slide" + (c.mine ? " mine" : ""),
        `<img src="${c.url}" alt="Карта ${c.pos}" draggable="false"><span class="mr-num">${c.pos}</span>${
          c.mine ? '<span class="mr-own">твоя карта</span>' : ""
        }<button type="button" class="mr-zoom" aria-label="Рассмотреть">🔍</button><div class="mr-chips" data-card="${c.cardId}"></div>`
      );
      // a tap on a card makes it the chosen one (the button below votes); the magnifier opens it full screen
      slide.addEventListener("click", () => setCurrent(i, true));
      slide.querySelector(".mr-zoom").addEventListener("click", (e) => {
        e.stopPropagation();
        openLightbox(
          table.map((x) => x.url),
          i,
          { label: "Выбрать эту карту", show: (k) => !m.isStoryteller && !m.myVote && !table[k].mine, onClick: (k) => setCurrent(k, true) }
        );
      });
      carousel.appendChild(slide);
      return slide;
    });

    function setCurrent(i, scroll) {
      current = i;
      slides.forEach((s2, n) => s2.classList.toggle("cur", n === i));
      paintCta();
      if (scroll) scrollToIndex(i);
    }

    function scrollToIndex(i) {
      const slide = slides[i];
      if (slide) slide.scrollIntoView({ behavior: "smooth", block: "center" });
    }

    function paintCta() {
      ctaBox.innerHTML = "";
      const card = table[current];
      if (m.isStoryteller) {
        ctaBox.appendChild(p("tagline", "Вы загадали эту карту и не голосуете. Смотрите, как голосуют остальные."));
      } else {
        if (m.myVote) {
          const chosen = table.find((c) => c.cardId === m.myVote);
          ctaBox.appendChild(p("tagline", `Голос принят: вы выбрали №${chosen ? chosen.pos : ""}. Ждём остальных.`));
          return;
        }
        const btn = el("button", "wz-cta");
        btn.type = "button";
        if (card.mine) {
          btn.textContent = "Это ваша карта";
          btn.disabled = true;
        } else {
          btn.textContent = `Это она (№${card.pos})`;
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            try {
              await mirageApi.vote(code, token, card.cardId);
              await refresh();
            } catch (e) {
              // a second tap or a race: the server already has my vote, just show it
              if (/уже проголосовали/.test(e.message || "")) await refresh();
              else {
                alert(e.message);
                btn.disabled = false;
              }
            }
          });
        }
        ctaBox.appendChild(btn);
      }
    }

    // live part: who voted for what (only if the server sent it: storyteller, or after my own vote) and who is still thinking
    function paintLive(mm, st) {
      const byId = playersMap(st);
      mm.table.forEach((c) => {
        if (!c.voterIds) return;
        const chips = carousel.querySelector(`.mr-chips[data-card="${c.cardId}"]`);
        const voters = c.voterIds.map((id) => byId[id]).filter(Boolean);
        // те же голосующие: аватарки не пересобираем (не мигают)
        if (chips && !sameSig(chips, voters.map((v) => [v.id, v.name, v.avatarType, v.avatarValue]))) chips.innerHTML = avatarsRow(voters);
      });
      const wsig = (mm.voters || []).map((x) => { const pl = byId[x.playerId]; return [x.playerId, x.done, pl && pl.name, pl && pl.avatarType, pl && pl.avatarValue]; });
      if (!sameSig(waits, wsig)) waits.innerHTML = waitingList(mm.voters, byId, "✓ проголосовал(а)", "думает…");
    }
    paintLive(m, state);
    setCurrent(current, false);
    updater = (s) => s.mirage && s.mirage.phase === "vote" && paintLive(s.mirage, s);
    if (introPending) {
      introPending = false;
      playIntro(m);
    }
  }

  // Everybody has put a card down: the face-down cards are shuffled, then turned over
  // one after another. A tap anywhere skips it.
  function playIntro(m) {
    const cards = m.table.slice().sort((a, b) => a.pos - b.pos);
    const overlay = el("div", "mr-intro");
    overlay.innerHTML = `<div class="mr-intro-grid">${cards
      .map(
        (c) => `<div class="mr-intro-cell"><div class="mr-flip"><div class="mr-flip-in">
          <div class="mr-flip-back"></div><div class="mr-flip-front"><img src="${c.url}" alt=""></div></div></div></div>`
      )
      .join("")}</div><div class="mr-intro-cap">Все карты на столе.<br>Угадайте загаданную!</div>`;
    container.appendChild(overlay);
    const cells = [...overlay.querySelectorAll(".mr-intro-cell")];
    const cap = overlay.querySelector(".mr-intro-cap");
    const at = (ms, fn) => introTimers.push(setTimeout(fn, ms));
    const scatter = (sign) =>
      cells.forEach((c, i) => {
        const dx = (i % 2 ? -1 : 1) * sign * (30 + ((i * 17) % 40));
        const dy = ((i % 3) - 1) * sign * 40;
        c.style.transform = `translate(${dx}px, ${dy}px) rotate(${(i % 2 ? -1 : 1) * sign * 9}deg)`;
      });
    const finish = () => {
      overlay.classList.add("out");
      introTimers.push(setTimeout(() => overlay.remove(), 450));
    };
    overlay.addEventListener("click", () => {
      introTimers.forEach((id) => clearTimeout(id));
      introTimers = [];
      finish();
    });
    at(300, () => scatter(1));
    at(800, () => scatter(-1));
    at(1300, () => cells.forEach((c) => (c.style.transform = "")));
    cells.forEach((c, i) => at(1800 + i * 320, () => c.querySelector(".mr-flip").classList.add("on")));
    const flipped = 1800 + cells.length * 320;
    at(flipped + 200, () => {
      cap.classList.add("on");
      if (navigator.vibrate) {
        try {
          navigator.vibrate(60);
        } catch (e) {
          // not every phone can vibrate
        }
      }
    });
    at(flipped + 1700, finish);
  }

  // The storyteller has put the card down: a toast slides in from the top for
  // the others, the card drops onto the table, the phone buzzes once.
  function playPlaced(teller) {
    const toast = el(
      "div",
      "mr-toast",
      `<span class="mr-toast-ic">🃏</span><span>${escapeHtml(teller ? teller.name : "Ведущий")} загадал(а) карту!<br><small>Теперь ваш ход</small></span>`
    );
    container.appendChild(toast);
    if (navigator.vibrate) {
      try {
        navigator.vibrate(60);
      } catch (e) {
        // not every phone can vibrate
      }
    }
    const done = () => {
      toast.classList.add("out");
      introTimers.push(setTimeout(() => toast.remove(), 400));
    };
    toast.addEventListener("click", done);
    introTimers.push(setTimeout(done, 2600));
  }

  // ---- the result of a round, in two steps ----

  // The last vote is in: a short stop with a banner before the result.
  function playVoted() {
    const ov = el("div", "mr-allvoted", `<div class="mr-allvoted-t">Все проголосовали!</div>`);
    container.appendChild(ov);
    if (navigator.vibrate) {
      try {
        navigator.vibrate([50, 30, 50]);
      } catch (e) {
        // not every phone can vibrate
      }
    }
    const done = () => {
      ov.classList.add("out");
      introTimers.push(setTimeout(() => ov.remove(), 450));
    };
    ov.addEventListener("click", done);
    introTimers.push(setTimeout(done, 1800));
  }

  function renderResult(wrap, state, token, m) {
    const byId = playersMap(state);
    const r = m.result;
    if (!r) return;
    const step = resultStepFor(m);
    if (votedPending) {
      votedPending = false;
      revealAnim = true;
      playVoted();
    }
    if (step.step === 1) return renderReveal(wrap, state, token, m, r, byId);
    renderPoints(wrap, state, token, m, r, byId);
  }

  function renderReveal(wrap, state, token, m, r, byId) {
    const animate = revealAnim && !(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    revealAnim = false;
    wrap.appendChild(clueBox(m, byId[m.storytellerId]));
    const cards = r.cards.slice().sort((a, b) => a.pos - b.pos);
    const urls = cards.map((c) => c.url);
    const target = cards.find((c) => c.cardId === r.targetCardId) || cards[0];
    const teller = byId[target.ownerId] || byId[m.storytellerId];
    const total = cards.reduce((n, c) => n + c.voterIds.length, 0);
    const right = target.voterIds.length;
    const voters = (ids) => ids.map((id) => byId[id]).filter(Boolean);

    // the card that was meant, big (turned face down until the votes have landed)
    const hero = el("div", "mr-hero");
    hero.innerHTML = `<span class="mr-pill gold">⭐ Это была карта ${escapeHtml(teller ? teller.name : "ведущего")}</span>
      <div class="mr-hero-card"><div class="mr-flip"><div class="mr-flip-in">
        <div class="mr-flip-back"></div>
        <div class="mr-flip-front"><img src="${target.url}" alt="Загаданная карта"><span class="mr-num">${target.pos}</span></div>
      </div></div></div>`;
    const heroCard = hero.querySelector(".mr-hero-card");
    const flip = hero.querySelector(".mr-flip");
    heroCard.addEventListener("click", () => {
      if (flip.classList.contains("on")) openLightbox(urls, cards.indexOf(target));
    });
    const guessed = el("div", "mr-guessed");
    guessed.innerHTML =
      r.kind === "none"
        ? `<span class="mr-pill bad">Никто не угадал</span>`
        : `<span class="mr-pill ok">✔ ${r.kind === "all" ? "Угадали все" : `Угадали ${right} из ${total}`}</span>${voters(target.voterIds)
            .map(
              (pl) =>
                `<span class="mr-guesser"><span class="mr-av">${avatarHtml(pl)}</span>${escapeHtml(pl.name)}</span>`
            )
            .join("")}`;
    hero.appendChild(guessed);
    wrap.appendChild(hero);

    // the other cards: whose they are and who voted for them
    wrap.appendChild(el("div", "mr-others-t", "Остальные карты и кто за них голосовал"));
    const others = el("div", "mr-others");
    cards
      .filter((c) => c !== target)
      .forEach((c) => {
        const owner = byId[c.ownerId];
        const box = el(
          "div",
          "mr-ocard",
          `<div class="mr-img"><img src="${c.url}" alt="Карта ${c.pos}"><span class="mr-num">${c.pos}</span></div>
           <div class="mr-owner">${escapeHtml(owner ? owner.name : "")}</div>
           <div class="mr-voted">${
             c.voterIds.length
               ? voters(c.voterIds)
                   .map((pl) => `<span class="mr-av" data-voter="1" title="${escapeHtml(pl.name)}">${avatarHtml(pl)}</span>`)
                   .join("")
               : "<small>никто</small>"
           }</div>`
        );
        box.querySelector(".mr-img").addEventListener("click", () => openLightbox(urls, cards.indexOf(c)));
        others.appendChild(box);
      });
    wrap.appendChild(others);

    const text = {
      partial: `Угадали ${right} из ${total}: загадывающему +3.`,
      all: "Угадали все: загадывающему очков нет, а каждому отгадавшему +1.",
      none: "Никто не угадал: загадывающему очков нет, очки только за голоса за вашу карту.",
    }[r.kind];
    wrap.appendChild(p("tagline", text));
    if (state.me.isHost) {
      const next = el("button", "wz-cta");
      next.type = "button";
      next.textContent = "Дальше: очки";
      next.addEventListener("click", () => act(next, () => mirageApi.showPoints(code, token, m.roundNumber)));
      wrap.appendChild(next);
    } else {
      wrap.appendChild(p("wz-note", "Хост покажет очки, когда все рассмотрят карты."));
    }

    const finalState = () => {
      flip.classList.add("on");
      heroCard.classList.add("gold");
      others.classList.add("dim");
      hero.classList.remove("pre");
    };
    if (!animate) return finalState();

    // The votes fly up from the bottom of the screen to the cards they went to;
    // then the meant card turns over and glows, the others fade back.
    hero.classList.add("pre");
    const START = 2000; // after the «Все проголосовали!» banner
    const chips = [...wrap.querySelectorAll("[data-voter]")];
    const anims = chips.map((chip, k) => {
      const rc = chip.getBoundingClientRect();
      const dx = window.innerWidth / 2 + (k - (chips.length - 1) / 2) * 40 - (rc.left + rc.width / 2);
      const dy = window.innerHeight - 30 - (rc.top + rc.height / 2);
      return chip.animate(
        [
          { transform: `translate(${dx}px, ${dy}px) scale(.6)`, opacity: 0 },
          { transform: `translate(${dx * 0.6}px, ${dy * 0.6}px) scale(.9)`, opacity: 1, offset: 0.3 },
          { transform: "none", opacity: 1 },
        ],
        { duration: 900, delay: START + k * 260, easing: "cubic-bezier(.2,.8,.2,1)", fill: "backwards" }
      );
    });
    const end = START + chips.length * 260 + 900;
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      introTimers.forEach((id) => clearTimeout(id));
      introTimers = [];
      anims.forEach((a) => a.cancel());
      finalState();
    };
    introTimers.push(setTimeout(() => flip.classList.add("on"), end + 100));
    introTimers.push(
      setTimeout(() => {
        finalState();
        done = true;
        if (navigator.vibrate) {
          try {
            navigator.vibrate(60);
          } catch (e) {
            // not every phone can vibrate
          }
        }
      }, end + 800)
    );
    wrap.addEventListener("click", () => !done && finish());
  }

  function renderPoints(wrap, state, token, m, r, byId) {
    wrap.appendChild(heading("Очки за раунд"));
    const players = state.players
      .filter((pl) => !pl.isDisplay)
      .concat((state.leftPlayers || []).filter((pl) => r.gains[pl.id]))
      .sort(byScoreDesc);
    const list = el("div", "mr-points");
    players.forEach((pl) => {
      const g = r.gains[pl.id] || { points: 0, reasons: [] };
      const before = Math.max(0, pl.totalScore - g.points);
      const pct = (n) => Math.min(100, Math.round((n / m.winScore) * 100));
      const row = el(
        "div",
        "mr-prow" + (pl.id === state.me.id ? " me" : ""),
        `<div class="mr-prow-top"><span class="mr-av">${avatarHtml(pl)}</span>
           <span class="mr-prow-who"><b>${escapeHtml(pl.name)}${leftMark(pl)}</b><small>${
             g.reasons.length ? escapeHtml(g.reasons.join(", ")) : "в этом раунде без очков"
           }</small></span>
           <span class="mr-gain">${g.points ? signed(g.points) : "0"}</span></div>
         <div class="mr-bar"><i class="base" style="width:${pct(before)}%"></i><i class="add" style="width:${
           pct(before + g.points) - pct(before)
         }%"></i></div>
         <small class="mr-total">${pl.totalScore} из ${m.winScore}</small>`
      );
      list.appendChild(row);
    });
    wrap.appendChild(list);

    const all = state.players.filter((pl) => !pl.isDisplay);
    const nextTeller = all[(all.findIndex((pl) => pl.id === m.storytellerId) + 1) % all.length];
    const btn = el("button", "wz-cta");
    btn.type = "button";
    btn.textContent = m.gameOver ? "Показать итоги" : "Следующий раунд";
    btn.addEventListener("click", () =>
      act(btn, () => mirageApi.advance(code, token, m.roundNumber))
    );
    if (!m.gameOver && nextTeller && all.some((pl) => pl.id === m.storytellerId)) wrap.appendChild(p("tagline", `Дальше загадывает ${nextTeller.name}.`));
    if (state.me.isHost) wrap.appendChild(btn);
    else wrap.appendChild(p("wz-note", m.gameOver ? "Хост покажет итоги игры." : "Хост начнёт следующий раунд."));
  }

  // ---- the end ----

  function renderFinished(wrap, state, token, m) {
    // those who left stay in the table, marked «вышел»
    const players = withRelations(state, state.players.filter((pl) => !pl.isDisplay).concat(state.leftPlayers || [])).sort(
      byScoreDesc
    );
    const contenders = players.filter((pl) => !pl.left);
    const top = contenders.length ? contenders[0].totalScore : 0;
    const winners = contenders.filter((pl) => pl.totalScore === top && top > 0);
    wrap.appendChild(heading("Игра окончена"));
    const endNote = endBanner(state);
    if (endNote) wrap.appendChild(endNote);
    wrap.appendChild(el("div", "mr-trophy", "🏆"));
    wrap.appendChild(
      p(
        "tagline",
        winners.length > 1
          ? `Ничья на первом месте: ${winners.map((w) => w.name).join(" и ")}`
          : winners.length
          ? `Победил(а) ${winners[0].name}!`
          : "Никто не набрал очков."
      )
    );
    const board = el("div", "hat-board");
    let rank = 0;
    let prev = null;
    players.forEach((pl, i) => {
      if (prev === null || pl.totalScore !== prev) {
        rank = i + 1;
        prev = pl.totalScore;
      }
      const boardRow = el(
        "div",
        "hat-board-row" + (pl.id === state.me.id ? " mine" : ""),
        `<span class="hat-rank">${MEDALS[rank] && pl.totalScore > 0 ? MEDALS[rank] : rank}</span>
           <span class="hat-team-avatars"><span>${avatarWithBadge(pl)}</span></span>
           <span class="hat-board-who"><b>${escapeHtml(pl.name)}${leftMark(pl)}</b></span>
           <span class="hat-board-points">${pl.totalScore}</span>`
      );
      decorateScoreRow(boardRow, pl, friendCtx(state, code, token), { inline: true });
      board.appendChild(boardRow);
    });
    wrap.appendChild(board);
    const again = rematchButton("mirage", state, code, token);
    if (again) wrap.appendChild(again);
    const leave = el("button", "wz-cta");
    leave.type = "button";
    leave.textContent = "Выйти";
    leave.addEventListener("click", async () => {
      leave.disabled = true;
      await leaveFinishedRoom(state, token, code);
    });
    wrap.appendChild(leave);
  }
}
