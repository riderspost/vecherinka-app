import { api } from "./api.js";
import { avatarHtml, createAvatarPicker } from "./avatarPicker.js";
import { openBottomSheet } from "./swipeSheet.js";
import { escapeHtml } from "./utils.js";
import { renderTestLinks } from "./devTools.js";
import { stepsBarHtml } from "./wizard.js";
import { createShareBlock } from "./shareBlock.js";
import { avatarWithBadge, openPlayerCard, openInviteSheet, watchInviteDeclines, friendCtx } from "./friendBadges.js";
import { lobbySignature } from "./lobbySignature.js";
import { openRulesSheet, hasRules } from "./gameRules.js";
import { ensureOnlineRules, onlineRulesAccepted } from "./onlineUi.js";

// The lobby of a game where everyone plays on their own phone: invite (QR,
// code, share buttons), how many players are in and whether that is enough,
// the player list with remove buttons for the host, and the start button.
// The same for every such game; each passes what differs.
//   roomPath   the room's own path, e.g. /r/ABCDE
//   gameTitle  used in the text that is shared
//   showSteps  show the "step 3 of 3" bar (the game's setup is a 3-step wizard)
//   startGame  async function the host's start button calls
//   notes      extra lines of text above the start button

// The lobby is redrawn on every poll, so a half-done "remove this player?"
// has to live outside the redrawn buttons.
let armedKick = { id: null, until: 0 };
let rulesShownFor = null; // игра, для которой правила «Онлайн» уже показывали

// Лобби перерисовывается на каждом опросе, а страница вокруг него пересобирается
// целиком. Чтобы QR и аватарки не моргали (картинки грузились бы заново),
// держим собранное лобби и его картинки между опросами.
let cache = { code: null, sig: null, root: null, qr: null, qrUrl: null, avatars: new Map() };



export function renderLobbyView(wrap, state, token, code, opts) {
  const { roomPath, gameTitle, showSteps, startGame, notes } = opts;
  const stepsTotal = opts.stepsTotal || 3;
  const shareUrl = `${window.location.origin}${roomPath}`;
  const qrUrl = `https://api.qrserver.com/v1/create-qr-code/?size=300x300&margin=0&data=${encodeURIComponent(shareUrl)}`;
  const isDisplay = state.me.isDisplay;
  const isHost = state.me.isHost;
  const players = state.players.filter((p) => !p.isDisplay);
  const needed = state.minPlayers;
  // QR, код и «Поделиться» видит только ведущий (и общий экран ТВ): звать людей в игру — его дело.
  const canInvite = isHost || isDisplay;
  const isOpen = state.room.visibility === "open";
  const isFriendsOnly = state.room.visibility === "friends";

  // Тот, кто зашёл в открытую игру впервые, один раз видит правила.
  if (isOpen && !isHost && !isDisplay && !onlineRulesAccepted() && rulesShownFor !== code) {
    rulesShownFor = code;
    ensureOnlineRules();
  }

  const sig = lobbySignature(state, code, opts);
  if (cache.code !== code) cache = { code, sig: null, root: null, qr: null, qrUrl: null, avatars: new Map() };
  wrap.innerHTML = "";
  if (cache.root && cache.sig === sig) {
    // ничего не изменилось: возвращаем тот же самый DOM, картинки не перезагружаются
    wrap.appendChild(cache.root);
    return;
  }
  const root = document.createElement("div");
  root.className = "wz wz-inline";
  root.innerHTML = `
    ${showSteps && isHost && !isDisplay ? stepsBarHtml(stepsTotal, stepsTotal) : ""}
    <div class="wz-nav wz-nav-static">
      <b class="wz-title">${isDisplay ? "Присоединяйтесь" : isHost ? "Зовите друзей" : "Игра"}</b>
      ${isDisplay ? "" : `<span class="on-pill" data-access="${isOpen ? "open" : isFriendsOnly ? "friends" : "code"}">${isOpen ? "🌍 открытая для всех" : isFriendsOnly ? "👥 открытая для друзей" : "🔒 закрытая игра"}</span>`}
      ${showSteps && isHost && !isDisplay ? `<span class="wz-count">шаг ${stepsTotal} из ${stepsTotal}</span>` : ""}
    </div>
    ${canInvite ? `<div class="wz-invite">
      <img class="wz-qr" src="${qrUrl}" alt="QR-код для входа в игру" />
      <div class="wz-code-label">Код игры</div>
      <div class="wz-code">${escapeHtml(code)}</div>
      ${isDisplay ? `<p class="wz-note">Отсканируйте QR или откройте ${escapeHtml(shareUrl)}</p>` : ""}
    </div>` : ""}
  `;
  // тот же QR-код не запрашиваем заново
  const qrImg = root.querySelector(".wz-qr");
  if (qrImg) {
    if (cache.qr && cache.qrUrl === qrUrl) qrImg.replaceWith(cache.qr);
    else { cache.qr = qrImg; cache.qrUrl = qrUrl; }
  }
  wrap.appendChild(root);

  if (!isDisplay) {
    // Every game with this lobby is played on each person's own phone.
    if (isHost) {
      const hint = document.createElement("div");
      hint.className = "lobby-own-phone";
      hint.innerHTML = `<span class="lobby-own-phone-ic" aria-hidden="true">📱</span><div><b>У каждого должен быть свой телефон</b>Пусть заходят по коду или ссылке со своих</div>`;
      root.appendChild(hint);
    }
    if (isOpen && isHost) {
      const note = document.createElement("p");
      note.className = "wz-note";
      note.textContent = "Игра видна всем во вкладке «Онлайн», пока вы в лобби. Если вы выйдете, она закроется для всех.";
      root.appendChild(note);
    }
    if (opts.gameType && hasRules(opts.gameType)) {
      const rulesBtn = document.createElement("button");
      rulesBtn.type = "button";
      rulesBtn.className = "lobby-rules-btn";
      rulesBtn.textContent = "📖 Как играть";
      rulesBtn.addEventListener("click", () => openRulesSheet(opts.gameType));
      root.appendChild(rulesBtn);
    }
    // Ссылка для ТВ-экрана (только у ведущего, только когда сидим рядом): на ТВ видно, как заходят игроки.
    if (isHost && opts.tvPath) {
      const tvBtn = document.createElement("button");
      tvBtn.type = "button";
      tvBtn.className = "lobby-rules-btn lobby-tv-btn";
      tvBtn.textContent = "📺 Ссылка для ТВ-экрана";
      tvBtn.addEventListener("click", async () => {
        const url = `${window.location.origin}${opts.tvPath}`;
        try {
          await navigator.clipboard.writeText(url);
          tvBtn.textContent = "✓ Ссылка скопирована";
        } catch (e) {
          window.prompt("Скопируйте ссылку для ТВ", url);
        }
        setTimeout(() => { tvBtn.textContent = "📺 Ссылка для ТВ-экрана"; }, 1800);
      });
      root.appendChild(tvBtn);
    }
    const text = `Играем в «${gameTitle}», код игры ${code}.`;
    if (isHost) root.appendChild(createShareBlock({ url: shareUrl, text }));
    // Друзей в сети можно позвать только в игры на своих телефонах и только вошедшему в аккаунт.
    const meInList = state.players.find((x) => x.id === state.me.id);
    if (isHost && meInList && meInList.hasAccount && state.room.deviceMode !== "local" && !state.room.together) {
      const callBtn = document.createElement("button");
      callBtn.type = "button";
      callBtn.className = "fr-call";
      callBtn.textContent = "👥 Позвать друзей в сети";
      callBtn.addEventListener("click", () => openInviteSheet({ code, token, gameTitle }));
      root.appendChild(callBtn);
      watchInviteDeclines({ code, token, anchor: callBtn });
    }
  }

  // who is here, and how many more are needed
  const progress = document.createElement("div");
  progress.className = "wz-progress";
  // Шкала идёт до предела игры (выбранного ведущим), белая отметка стоит на минимуме для старта.
  const maxP = state.room.maxPlayers || 0;
  const enough = players.length >= needed;
  const scale = Math.max(maxP, needed, players.length);
  const pct = Math.min(100, Math.round((players.length / scale) * 100));
  const minPct = Math.round((needed / scale) * 100);
  const of = maxP ? ` из ${maxP}` : "";
  progress.className = "wz-progress" + (enough ? " ready" : "");
  const lack = needed - players.length;
  const free = maxP ? Math.max(0, maxP - players.length) : 0;
  progress.innerHTML = `
    <b class="wz-progress-title">Игроков: ${players.length}${of}${enough ? " · можно начинать ✓" : ""}</b>
    <div class="wz-bar-wrap"><div class="wz-bar"><i style="width:${pct}%"></i></div>${maxP ? `<span class="wz-bar-min" style="left:${minPct}%"></span>` : ""}</div>
    <small>${
      enough
        ? free
          ? `Можно ждать ещё: свободно мест ${free}`
          : "Мест больше нет"
        : `Нужно ещё ${lack}, чтобы начать (старт от ${needed})`
    }</small>
  `;
  root.appendChild(progress);

  // Пока игра не началась, свои имя и фото можно поменять (только в этой игре)
  if (!isDisplay && token && state.room.status === "lobby") {
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "lobby-rules-btn lobby-edit-me";
    editBtn.textContent = "✏️ Поменять имя и фото";
    editBtn.addEventListener("click", () => openProfileSheet(state, code, token));
    root.appendChild(editBtn);
  }

  const seats = document.createElement("div");
  seats.className = "wz-seats";
  const newAvatars = new Map();
  players.forEach((p) => {
    const seat = document.createElement("div");
    seat.className = "wz-seat" + (p.online ? "" : " offline");
    const isMe = p.id === state.me.id;
    const tag = isMe ? (p.isHost ? "вы · хост" : "вы") : p.isHost ? "хост" : "";
    // в открытой игре видно, друг ли это и сколько он уже сыграл (новичков видно сразу)
    const subParts = [];
    if (p.relation === "friend") subParts.push("друг");
    if (isOpen && typeof p.games === "number") subParts.push(p.games ? `игр: ${p.games}` : "новичок");
    const sub = subParts.join(" · ");
    seat.innerHTML = `
      <span class="wz-seat-avatar">${avatarWithBadge(p)}</span>
      <span class="wz-seat-who"><span class="wz-seat-name">${escapeHtml(p.name)}</span>${
        p.online ? (sub ? `<small class="wz-seat-sub">${escapeHtml(sub)}</small>` : "") : '<small class="wz-seat-offline">не в сети</small>'
      }</span>
      <span class="players-dot ${p.online ? "on" : ""}" title="${p.online ? "в сети" : "не в сети"}"></span>
      ${tag ? `<span class="wz-seat-tag${isMe ? " me" : ""}">${tag}</span>` : ""}
    `;
    // аватарку, которая не менялась, берём прежнюю (фото не моргают)
    const avKey = [p.id, p.avatarType, p.avatarValue, p.relation].join("|");
    const avHost = seat.querySelector(".wz-seat-avatar");
    const oldAv = cache.avatars.get(avKey);
    if (oldAv) avHost.replaceChildren(...oldAv.childNodes);
    newAvatars.set(avKey, avHost);
    // тап по игроку с аккаунтом или другу открывает карточку («＋ В друзья»)
    if (p.relation && p.relation !== "me") {
      seat.classList.add("fr-tappable");
      seat.addEventListener("click", (e) => {
        if (e.target.closest(".wz-seat-kick")) return;
        openPlayerCard(p, friendCtx(state, code, token));
      });
    }
    // the host can remove anyone who is not coming (two taps, so it isn't an accident)
    if (isHost && !isDisplay && !p.isHost && !isMe) {
      const kickBtn = document.createElement("button");
      kickBtn.type = "button";
      kickBtn.className = "wz-seat-kick";
      const armed = armedKick.id === p.id && Date.now() < armedKick.until;
      kickBtn.textContent = armed ? "Точно?" : "Убрать";
      kickBtn.classList.toggle("armed", armed);
      kickBtn.addEventListener("click", async () => {
        if (!(armedKick.id === p.id && Date.now() < armedKick.until)) {
          armedKick = { id: p.id, until: Date.now() + 6000 };
          kickBtn.textContent = "Точно?";
          kickBtn.classList.add("armed");
          return;
        }
        kickBtn.disabled = true;
        armedKick = { id: null, until: 0 };
        try {
          await api.kickPlayer(code, token, p.id);
          seat.remove();
        } catch (e) {
          alert(e.message);
          kickBtn.disabled = false;
        }
      });
      seat.appendChild(kickBtn);
    }
    seats.appendChild(seat);
  });
  // Пустые места до минимума нарисованы пунктиром; дальше одна строка «ещё до N».
  const toMin = Math.max(0, needed - players.length);
  for (let k = 0; k < Math.max(1, Math.min(toMin, 3)); k++) {
    const empty = document.createElement("div");
    empty.className = "wz-seat empty";
    empty.innerHTML = `<span class="wz-seat-avatar">＋</span><span class="wz-seat-name">ждём игрока…</span>`;
    seats.appendChild(empty);
  }
  root.appendChild(seats);
  cache.avatars = newAvatars;

  if (!isDisplay) {
    const testLinks = renderTestLinks(roomPath);
    if (testLinks) root.appendChild(testLinks);
    (notes || []).forEach((text) => {
      const note = document.createElement("p");
      note.className = "wz-note";
      note.textContent = text;
      root.appendChild(note);
    });
    if (isHost) {
      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "wz-cta";
      startBtn.textContent = state.canStart ? "Начать игру" : "Ждём игроков";
      startBtn.disabled = !state.canStart;
      startBtn.addEventListener("click", async () => {
        startBtn.disabled = true;
        try {
          await startGame();
        } catch (e) {
          alert(e.message);
          startBtn.disabled = false;
        }
      });
      root.appendChild(startBtn);
    } else {
      const waitMsg = document.createElement("p");
      waitMsg.className = "wz-note";
      waitMsg.textContent = "Ждём, пока хост начнёт игру…";
      root.appendChild(waitMsg);
    }
  }
  cache.root = root;
  cache.sig = sig;
}

// Шторка «Имя и фото»: меняется только игрок в этой игре, аккаунт не трогаем.
function openProfileSheet(state, code, token) {
  const me = state.players.find((p) => p.id === state.me.id);
  if (!me) return;
  const taken = state.players
    .filter((p) => !p.isDisplay && p.id !== me.id && p.avatarType === "emoji")
    .map((p) => String(p.avatarValue).split("|")[0]);
  openBottomSheet({
    title: "Имя и фото",
    build: (content, close) => {
      const nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.className = "text-input";
      nameInput.maxLength = 20;
      nameInput.value = me.name;
      nameInput.placeholder = "Ваше имя";
      const picker = createAvatarPicker(me, taken);
      const err = document.createElement("p");
      err.className = "wz-note";
      err.hidden = true;
      const save = document.createElement("button");
      save.type = "button";
      save.className = "wz-cta";
      save.textContent = "Сохранить";
      save.addEventListener("click", async () => {
        if (picker.isUploading()) return;
        save.disabled = true;
        err.hidden = true;
        try {
          await api.changeProfile(code, token, { name: nameInput.value.trim(), ...picker.getValue() });
          close();
        } catch (e) {
          err.textContent = e.message;
          err.hidden = false;
          save.disabled = false;
        }
      });
      content.append(nameInput, picker.element, err, save);
    },
  });
}
