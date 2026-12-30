// ТВ-экран «Реверса»: кто говорит, кто повторяет, варианты ответов, очки.
// Фразу экран получает только после раскрытия ответа, как и все, кроме говорящего.
import { reverseApi } from "../../api.js";
import { mountTvScreen } from "../../tvKit.js";
import { renderLobbyView } from "../../lobby.js";
import { avatarHtml } from "../../avatarPicker.js";
import { avatarWithBadge } from "../../friendBadges.js";
import { escapeHtml } from "../../utils.js";

const MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

function el(tag, cls, html) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (html !== undefined) n.innerHTML = html;
  return n;
}

function nameOf(state, id) {
  const p = state.players.find((x) => x.id === id);
  return p ? p.name : "?";
}

function leaderboard(state) {
  const everyone = state.players.concat(state.leftPlayers || []).filter((p) => !p.isDisplay);
  const sorted = everyone.slice().sort((a, b) => b.totalScore - a.totalScore);
  const list = el("div", "score-list");
  let rank = 0;
  let prev = null;
  sorted.forEach((p, i) => {
    if (prev === null || p.totalScore !== prev) {
      rank = i + 1;
      prev = p.totalScore;
    }
    const medal = p.totalScore > 0 ? MEDALS[rank] : null;
    list.appendChild(
      el(
        "div",
        "score-row" + (medal ? ` score-row-top rank-${rank}` : ""),
        `<span class="rank">${medal || rank}</span>${avatarWithBadge(p)}<span class="sc-name">${escapeHtml(
          p.name
        )}${p.left ? " (вышел)" : ""}</span><span class="score-points">${p.totalScore}</span>`
      )
    );
  });
  return list;
}

function roundTag(rv) {
  return el("div", "pl-round", `<div class="pl-round-row"><b>Раунд ${rv.roundNumber}${rv.totalRounds ? ` из ${rv.totalRounds}` : ""}</b></div>`);
}

function options(rv, withAnswer, state) {
  const list = el("div", "guess-options");
  rv.options.forEach((text, index) => {
    const isCorrect = withAnswer && index === rv.correctIndex;
    const picked = withAnswer ? rv.answers.filter((a) => a.optionIndex === index) : [];
    const row = el("div", "guess-result" + (isCorrect ? " correct" : "") + (picked.length && !isCorrect ? " wrong" : ""));
    row.appendChild(el("div", "guess-result-text", `${isCorrect ? "✅ " : ""}${escapeHtml(text)}`));
    if (picked.length) {
      const chips = el("div", "guess-result-chips");
      picked.forEach((a) => {
        const pl = state.players.find((x) => x.id === a.playerId);
        if (pl) chips.appendChild(el("span", "mini-chip", `${avatarHtml(pl)}<span>${escapeHtml(pl.name)}</span>`));
      });
      row.appendChild(chips);
    }
    list.appendChild(row);
  });
  return list;
}

function render(wrap, state) {
  wrap.classList.add("tv-reverse");
  if (state.room.status === "lobby") {
    renderLobbyView(wrap, state, null, state.room.code, {
      roomPath: `/reverse/r/${state.room.code}`,
      gameTitle: "Реверс",
      showSteps: false,
    });
    return;
  }
  if (state.room.status === "finished") {
    wrap.appendChild(el("h1", "logo", "🏆 Игра окончена!"));
    wrap.appendChild(leaderboard(state));
    return;
  }
  const rv = state.reverse;
  if (!rv) return;
  const own = rv.mode === "own";
  const speaker = nameOf(state, rv.speakerId);
  const imitator = nameOf(state, rv.imitatorId);
  wrap.appendChild(roundTag(rv));

  switch (rv.phase) {
    case "recording_original":
      wrap.appendChild(el("h2", "hat-h3", `🎙 ${escapeHtml(speaker)} записывает фразу`));
      wrap.appendChild(el("p", "wz-note", own ? "Фразу придумывает и говорит сам." : "Говорит фразу в микрофон."));
      break;
    case "recording_imitation":
      wrap.appendChild(el("h2", "hat-h3", `🎧 ${escapeHtml(imitator)} повторяет услышанное`));
      wrap.appendChild(el("p", "wz-note", "Запись звучит задом наперёд: нужно повторить на слух."));
      break;
    case "recording_guess":
      wrap.appendChild(el("h2", "hat-h3", `🤔 ${escapeHtml(imitator)} угадывает фразу`));
      break;
    case "voting":
      wrap.appendChild(
        el("h2", "hat-h3", rv.gaveUp ? `${escapeHtml(imitator)} не смог(ла) угадать. Загадка была нормальной?` : `Засчитать ответ ${escapeHtml(imitator)}?`)
      );
      wrap.appendChild(el("p", "wz-note", `Проголосовали: <b>${rv.votedCount}</b> из ${rv.voterCount}`));
      break;
    case "guessing":
      wrap.appendChild(el("h2", "hat-h3", "Что за фраза? Отвечайте на телефонах"));
      wrap.appendChild(options(rv, false, state));
      wrap.appendChild(el("p", "wz-note", `Ответили: <b>${rv.answeredCount}</b> из ${rv.guesserCount}`));
      break;
    case "reveal":
      if (own) {
        const title = rv.gaveUp
          ? `🤷 ${escapeHtml(imitator)} не угадал(а)`
          : rv.accepted
          ? `✅ ${escapeHtml(imitator)} угадал(а)`
          : `❌ ${escapeHtml(imitator)} не угадал(а)`;
        wrap.appendChild(el("h2", "hat-h3", title));
        wrap.appendChild(el("p", "wz-note", `За: ${rv.yesCount} · против: ${rv.noCount}`));
      } else {
        wrap.appendChild(el("h2", "hat-h3", "Ответ"));
        if (rv.phrase) wrap.appendChild(el("p", "prompt-text", escapeHtml(rv.phrase)));
        wrap.appendChild(options(rv, true, state));
      }
      wrap.appendChild(el("h3", "hat-h3", "Очки"));
      wrap.appendChild(leaderboard(state));
      break;
    default:
      wrap.appendChild(leaderboard(state));
  }
}

export function mountReverseTv(container, code) {
  mountTvScreen(container, code, { fetchState: (c, t) => reverseApi.getState(c, t), render });
}
