// Значки «друг / аккаунт / гость» в лобби, ходе игры и итогах, карточка игрока и «＋ В друзья».
// Что значит золото, видит только сам игрок: для остальных это просто аватар.
//   друг   — золотая обводка и звезда
//   аккаунт — голубая галочка (такого можно добавить в друзья)
//   гость  — серый, без значка
// Сервер кладёт каждому игроку relation: me | friend | account | guest (+ requested для account).

import { api, friendsGameApi, onlineApi } from "./api.js";
import { avatarHtml } from "./avatarPicker.js";
import { openBottomSheet } from "./swipeSheet.js";
import { escapeHtml } from "./utils.js";

// Старые списки (итоги «Панчера», вышедшие игроки) приходят без relation: берём его из общего списка игроков.
export function withRelations(state, list) {
  const known = new Map((state.players || []).map((p) => [p.id, p]));
  return (list || []).map((p) => {
    const k = known.get(p.id);
    return k && k.relation && !p.relation ? { ...p, relation: k.relation, requested: k.requested } : p;
  });
}

// Единый значок: avatarWithBadge. Обёртка .pb-av ничего не обрезает, размер задаёт контекст (см. styles.css).
const STAR_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.6l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.4l-5.9 3.3 1.3-6.6L2.5 9.5l6.6-.8z"/></svg>';
const CHECK_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';

export function avatarWithBadge(p) {
  const rel = p.relation;
  if (rel === "friend") return `<span class="pb-av pb-friend">${avatarHtml(p)}<i class="pb-mark pb-star" title="друг">${STAR_SVG}</i></span>`;
  if (rel === "account") return `<span class="pb-av">${avatarHtml(p)}<i class="pb-mark pb-check" title="есть аккаунт">${CHECK_SVG}</i></span>`;
  if (rel === "guest") return `<span class="pb-av pb-guest">${avatarHtml(p)}</span>`;
  return avatarHtml(p);
}

function stateWord(p) {
  if (p.relation === "friend") return "друг";
  if (p.relation === "account") return p.requested ? "запрос отправлен" : "";
  return "";
}

// Кнопка или подпись в итогах: «＋ В друзья» → «запрос отправлен» → «друг»; гость — «гость».
export function friendActionEl(p, ctx) {
  const box = document.createElement("span");
  box.className = "fr-action";
  const paint = () => {
    box.innerHTML = "";
    if (p.blocked) {
      box.innerHTML = `<small class="fr-tag">заблокирован</small>`;
    } else if (p.relation === "friend") {
      box.innerHTML = `<small class="fr-tag fr-tag-friend">друг</small>`;
    } else if (p.relation === "guest") {
      box.innerHTML = `<small class="fr-tag">гость</small>`;
    } else if (p.relation === "account" && p.requested) {
      box.innerHTML = `<small class="fr-tag">запрос отправлен</small>`;
    } else if (p.relation === "account" && ctx.canAdd) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "fr-add";
      b.textContent = "＋ В друзья";
      b.addEventListener("click", async (e) => {
        e.stopPropagation();
        b.disabled = true;
        try {
          const res = await friendsGameApi.befriend(ctx.code, ctx.token, p.id);
          p.relation = res.status === "friend" ? "friend" : "account";
          p.requested = res.status !== "friend";
          paint();
        } catch (err) {
          alert(err.message);
          b.disabled = false;
        }
      });
      box.appendChild(b);
    }
  };
  paint();
  return box;
}

// Строка таблицы очков: тап открывает карточку; в итогах рядом с очками ещё и кнопка «＋ В друзья».
export function decorateScoreRow(row, p, ctx, { inline = false } = {}) {
  if (!p.relation || p.relation === "me") return;
  row.classList.add("fr-tappable");
  row.addEventListener("click", (e) => {
    if (e.target.closest(".fr-add")) return;
    openPlayerCard(p, ctx);
  });
  if (inline) {
    const pts = row.querySelector(".score-points, .hat-board-points");
    row.insertBefore(friendActionEl(p, ctx), pts || null);
  }
}

const REPORT_REASONS = [
  { value: "abuse", label: "Оскорбления или грубость" },
  { value: "content", label: "Неприемлемые фразы или картинки" },
  { value: "spam", label: "Спам или мешает играть" },
  { value: "other", label: "Другое" },
];

function sheetText(content, text) {
  const p = document.createElement("p");
  p.className = "gm-sheet-text";
  p.textContent = text;
  content.appendChild(p);
  return p;
}

function sheetButton(label, className, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = `gm-btn ${className}`.trim();
  b.textContent = label;
  b.addEventListener("click", onClick);
  return b;
}

// Блок: тихий, человек о нём не узнаёт. Возвращает true, если заблокировали.
async function blockPlayer(p, ctx) {
  try {
    await onlineApi.blockPlayer(ctx.code, ctx.token, p.id);
    return true;
  } catch (e) {
    alert(e.message);
    return false;
  }
}

// Жалоба: короткая причина и комментарий по желанию; после отправки предлагаем заблокировать.
function openReportSheet(p, ctx) {
  openBottomSheet({
    title: `Жалоба на ${p.name}`,
    build: (content, close) => {
      let reason = null;
      const list = document.createElement("div");
      list.className = "on-reasons";
      const send = sheetButton("Отправить жалобу", "primary", async () => {
        send.disabled = true;
        try {
          await onlineApi.reportPlayer(ctx.code, ctx.token, p.id, reason, comment.value.trim());
          content.innerHTML = "";
          sheetText(content, "Спасибо, жалоба отправлена. Мы проверим игру и примем меры.");
          if (p.relation === "friend" || p.relation === "account") {
            sheetText(content, `Хотите не встречаться с ${p.name}?`);
            content.appendChild(
              sheetButton(`🚫 Заблокировать ${p.name}`, "danger", async () => {
                if (await blockPlayer(p, ctx)) {
                  p.blocked = true;
                  close();
                }
              })
            );
          }
          content.appendChild(sheetButton("Не сейчас", "link", close));
        } catch (e) {
          alert(e.message);
          send.disabled = false;
        }
      });
      send.disabled = true;
      REPORT_REASONS.forEach((r) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "on-reason";
        b.textContent = r.label;
        b.addEventListener("click", () => {
          reason = r.value;
          list.querySelectorAll(".on-reason").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
          send.disabled = false;
        });
        list.appendChild(b);
      });
      content.appendChild(list);
      const comment = document.createElement("textarea");
      comment.className = "text-input on-comment";
      comment.placeholder = "Комментарий, по желанию";
      comment.maxLength = 300;
      content.appendChild(comment);
      content.appendChild(send);
      sheetText(content, `${p.name} о жалобе не узнает.`);
    },
  });
}

// Карточка игрока: тап по аватару в лобби, в игре и в итогах.
// Друг/не друг, «＋ В друзья», пожаловаться, заблокировать, а ведущему в лобби ещё «Убрать из игры».
export function openPlayerCard(p, ctx) {
  if (!p || p.relation === "me" || !p.relation) return;
  openBottomSheet({
    title: p.name,
    build: (content, close) => {
      const head = document.createElement("div");
      head.className = "fr-card";
      const line =
        p.relation === "friend"
          ? p.blocked ? "Друг · заблокирован" : "Друг · есть аккаунт"
          : p.relation === "account"
          ? p.blocked ? "Заблокирован" : "Не в друзьях · есть аккаунт"
          : "гость";
      const games = typeof p.games === "number" ? ` · игр: ${p.games}` : "";
      head.innerHTML = `<div class="fr-card-av">${avatarWithBadge(p)}</div><b>${escapeHtml(p.name)}</b><small>${line}${games}</small>`;
      content.appendChild(head);
      if (p.relation === "account" && !ctx.canAdd) {
        sheetText(content, "Чтобы добавлять в друзья, войдите в свой аккаунт.");
      }
      const act = friendActionEl(p, ctx);
      act.classList.add("fr-action-wide");
      content.appendChild(act);

      const actions = document.createElement("div");
      actions.className = "on-actions";
      // гость без аккаунта: жаловаться и блокировать нельзя, остаётся только подпись «гость»
      const isGuest = p.relation === "guest";
      if (!isGuest) {
        actions.appendChild(
          sheetButton("⚑ Пожаловаться", "", () => {
            close();
            openReportSheet(p, ctx);
          })
        );
      }
      if (p.blocked && ctx.canAdd) {
        const unblock = sheetButton("Разблокировать", "", async () => {
          unblock.disabled = true;
          try {
            await onlineApi.unblockPlayer(ctx.code, ctx.token, p.id);
            p.blocked = false;
            close();
          } catch (e) {
            alert(e.message);
            unblock.disabled = false;
          }
        });
        actions.appendChild(unblock);
      } else if ((p.relation === "friend" || p.relation === "account") && ctx.canAdd) {
        const block = sheetButton("🚫 Заблокировать", "danger", async () => {
          block.disabled = true;
          if (await blockPlayer(p, ctx)) {
            p.blocked = true;
            content.innerHTML = "";
            sheetText(content, `${p.name} заблокирован(а). Вы не встретитесь в открытых играх и не будете звать друг друга, а человек об этом не узнает. Друзьями вы остаётесь. Разблокировать можно в Настройках → Приватность или во вкладке «Друзья».`);
            content.appendChild(sheetButton("Понятно", "primary", close));
          } else block.disabled = false;
        });
        actions.appendChild(block);
      }
      if (ctx.canKick) {
        const kick = sheetButton("Убрать из игры (ведущий)", "danger", async () => {
          kick.disabled = true;
          try {
            await api.kickPlayer(ctx.code, ctx.token, p.id);
            close();
          } catch (e) {
            alert(e.message);
            kick.disabled = false;
          }
        });
        actions.appendChild(kick);
      }
      content.appendChild(actions);
      content.appendChild(sheetButton("Закрыть", "link", close));
    },
  });
}

// Контекст для кнопок: код и токен игры, и можно ли вообще добавлять (только вошедшему в аккаунт).
export function friendCtx(state, code, token) {
  const me = (state.players || []).find((x) => x.id === (state.me && state.me.id));
  return {
    code,
    token,
    canAdd: !!(me && me.hasAccount),
    // «Убрать из игры» в шторке только ведущему и только пока игра в лобби
    canKick: !!(state.me && state.me.isHost && state.room && state.room.status === "lobby"),
  };
}

// Короткий тост (та же плашка .gm-toast, что у «вышел из игры»).
export function showInviteToast(text) {
  const t = document.createElement("div");
  t.className = "gm-toast show";
  t.setAttribute("role", "status");
  t.textContent = text;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 4500);
}

// Хост в лобби: узнаёт, что друг отказался от приглашения. Пуша нет, только тост (и метка в шторке).
const declineSeen = new Map(); // код игры -> уже показанные отказы
export function watchInviteDeclines({ code, token, anchor }) {
  const prev = declineSeen.get(code);
  if (prev && prev.timer) return;
  // лобби перерисовалось: продолжаем с тем же списком показанных отказов, чтобы не повторять тосты
  const rec = { ids: prev ? prev.ids : null, timer: null };
  declineSeen.set(code, rec);
  const tick = async () => {
    if (!anchor.isConnected) {
      clearInterval(rec.timer);
      rec.timer = null;
      return;
    }
    if (document.hidden) return;
    try {
      const { declines } = await friendsGameApi.declines(code, token);
      if (rec.ids === null) {
        rec.ids = new Set(declines.map((d) => d.id)); // первый опрос: старые отказы без тоста
        return;
      }
      declines.filter((d) => !rec.ids.has(d.id)).forEach((d) => {
        rec.ids.add(d.id);
        showInviteToast(`${d.name} отказался от приглашения`);
      });
    } catch (e) {
      // сеть моргнула или игра уже началась: ничего не делаем
    }
  };
  tick();
  rec.timer = setInterval(tick, 10000);
}

// Шторка «Позвать друзей в сети» в лобби удалённой игры.
export function openInviteSheet({ code, token, gameTitle }) {
  openBottomSheet({
    title: `Позвать в «${gameTitle}»`,
    build: async (content, close) => {
      content.innerHTML = `<p class="gm-sheet-text">Загружаем друзей…</p>`;
      let friends;
      try {
        friends = (await friendsGameApi.invitable(code, token)).friends;
      } catch (e) {
        content.innerHTML = "";
        const p = document.createElement("p");
        p.className = "gm-sheet-text";
        p.textContent = e.message;
        content.appendChild(p);
        return;
      }
      content.innerHTML = "";
      if (!friends.length) {
        const p = document.createElement("p");
        p.className = "gm-sheet-text";
        p.textContent = "Пока некого звать: друзья появятся после первого принятого запроса. Позвать можно по ссылке или в мессенджере.";
        content.appendChild(p);
        return;
      }
      const chosen = new Set();
      const list = document.createElement("div");
      list.className = "fr-invite-list";
      const send = document.createElement("button");
      send.type = "button";
      send.className = "gm-btn primary";
      const refresh = () => {
        send.textContent = chosen.size ? `Позвать (${chosen.size})` : "Позвать";
        send.disabled = !chosen.size;
      };
      friends.forEach((f) => {
        const row = document.createElement("label");
        row.className = "fr-invite-row" + (f.online ? "" : " off");
        const st = f.inviteState || (f.invited ? "pending" : "none");
        const locked = f.canInvite === false;
        if (st === "declined") row.classList.add("declined");
        const status =
          st === "declined" ? "отказал(а) приглашению"
          : st === "pending" ? "приглашён(а), ждём"
          : st === "noanswer" ? (locked ? "не ответил(а), звали дважды" : "не ответил(а)")
          : f.online ? "в сети" : "не в сети";
        const tag =
          st === "declined" ? `<span class="fr-invite-tag no">отказ</span>`
          : st === "pending" ? `<span class="fr-invite-tag">ждём</span>`
          : st === "noanswer" && locked ? `<span class="fr-invite-tag">нет ответа</span>`
          : "";
        row.innerHTML = `<span class="pb-av pb-friend">${avatarHtml(f)}<i class="pb-mark pb-star">${STAR_SVG}</i></span>
          <span class="fr-invite-who"><b>${escapeHtml(f.name)}</b><small>${status}</small></span>${tag}`;
        if (locked) {
          // звать нельзя: замок вместо галочки (отказ, ждём ответа или уже звали дважды)
          row.classList.add("off");
          const lock = document.createElement("span");
          lock.className = "fr-invite-lock";
          lock.textContent = st === "declined" ? "🔒" : "";
          row.appendChild(lock);
          list.appendChild(row);
          return;
        }
        const box = document.createElement("input");
        box.type = "checkbox";
        box.disabled = !f.online;
        box.addEventListener("change", () => {
          if (box.checked) chosen.add(f.userId);
          else chosen.delete(f.userId);
          refresh();
        });
        row.appendChild(box);
        list.appendChild(row);
      });
      content.appendChild(list);
      const hint = document.createElement("p");
      hint.className = "gm-sheet-text";
      hint.textContent = "Звать можно только тех, кто сейчас в сети. Остальных можно позвать ссылкой.";
      content.appendChild(hint);
      send.addEventListener("click", async () => {
        send.disabled = true;
        try {
          await friendsGameApi.invite(code, token, [...chosen]);
          close();
        } catch (e) {
          alert(e.message);
          refresh();
        }
      });
      refresh();
      content.appendChild(send);
    },
  });
}
