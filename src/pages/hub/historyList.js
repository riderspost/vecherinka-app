import { historyApi } from "../../api.js";
import { GAMES } from "../../games.js";
import { avatarHtml } from "../../avatarPicker.js";
import { escapeHtml } from "../../utils.js";

// Список «История игр» (вкладка «Друзья»): мои завершённые игры по 20 штук,
// «Показать ещё» подгружает следующие. Монтируется одной строкой:
//   renderHistoryList(containerElement)

const END_TEXT = {
  host: "Ведущий завершил игру",
  min_players: "Игроков стало слишком мало",
};

// "2026-12-18 21:40:00" (UTC из SQLite) -> "18 декабря, 21:40"
function whenLabel(value) {
  if (!value) return "";
  const d = new Date(String(value).replace(" ", "T") + "Z");
  if (Number.isNaN(d.getTime())) return "";
  const day = d.toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
  const time = d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  return `${day}, ${time}`;
}

function plural(n, one, few, many) {
  const last = n % 10;
  const tens = n % 100;
  if (tens >= 11 && tens <= 14) return many;
  if (last === 1) return one;
  if (last >= 2 && last <= 4) return few;
  return many;
}

function resultLine(g) {
  const me = g.me;
  if (me.place === 1) return "🏆 Вы победили";
  if (me.place) return `${me.place}-е место`;
  return "";
}

function cardHtml(g) {
  const game = GAMES.find((x) => x.id === g.gameType) || { emoji: "🎲", title: "Игра" };
  const rounds = g.roundsPlayed
    ? `${g.roundsPlayed} ${plural(g.roundsPlayed, "раунд", "раунда", "раундов")} · `
    : "";
  const note = g.endReason && END_TEXT[g.endReason] ? ` · ${END_TEXT[g.endReason]}` : "";
  const players = g.players
    .map((p) => {
      const score = p.score === null || p.score === undefined ? "" : `<span class="hist-score">${p.score}</span>`;
      const place = p.place ? `<span class="hist-place">${p.place}</span>` : "";
      const left = p.left ? ` <span class="hist-left">вышел</span>` : "";
      return `<li class="hist-player${p.isMe ? " me" : ""}">${place}<span class="hist-av">${avatarHtml(p)}</span>
        <span class="hist-name">${escapeHtml(p.isMe ? "Вы" : p.name)}${left}</span>${score}</li>`;
    })
    .join("");
  return `
    <summary class="hist-head">
      <span class="hist-emoji" aria-hidden="true">${game.emoji}</span>
      <span class="hist-title"><b>${escapeHtml(game.title)}</b>
        <small>${escapeHtml(whenLabel(g.finishedAt))}</small></span>
      <span class="hist-result">${escapeHtml(resultLine(g))}</span>
    </summary>
    <div class="hist-body">
      <p class="hist-meta">${rounds}${g.playersCount} ${plural(g.playersCount, "игрок", "игрока", "игроков")}${escapeHtml(note)}</p>
      <ul class="hist-players">${players}</ul>
    </div>`;
}

export function renderHistoryList(container) {
  container.innerHTML = "";
  const list = document.createElement("div");
  list.className = "hist-list";
  const more = document.createElement("button");
  more.type = "button";
  more.className = "hist-more";
  more.textContent = "Показать ещё";
  more.hidden = true;
  const empty = document.createElement("div");
  empty.className = "hist-empty";
  empty.hidden = true;
  empty.innerHTML = `<span aria-hidden="true">🕹️</span><b>Пока нет сыгранных игр</b>
    <p>Когда доиграете игру, её итоги появятся здесь.</p>`;
  container.append(list, more, empty);

  let cursor = null;
  let loading = false;

  async function load() {
    if (loading) return;
    loading = true;
    more.disabled = true;
    try {
      const data = await historyApi.list(cursor);
      for (const g of data.items) {
        const card = document.createElement("details");
        card.className = "hist-card";
        card.innerHTML = cardHtml(g);
        list.appendChild(card);
      }
      cursor = data.nextCursor;
      more.hidden = !cursor;
      empty.hidden = list.children.length > 0;
    } catch (e) {
      more.hidden = false;
      more.textContent = "Не получилось загрузить. Ещё раз";
    } finally {
      loading = false;
      more.disabled = false;
    }
  }
  more.addEventListener("click", () => {
    more.textContent = "Показать ещё";
    load();
  });
  load();
}
