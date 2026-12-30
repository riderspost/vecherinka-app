// ТВ-экран «Шляпы»: что видят все. Слово объясняющего сервер экрану не отдаёт.
import { hatApi } from "../../api.js";
import { mountTvScreen } from "../../tvKit.js";
import { renderLobbyView } from "../../lobby.js";
import { avatarHtml } from "../../avatarPicker.js";
import { escapeHtml } from "../../utils.js";
import { hatArt } from "./hatArt.js";

const MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

function el(tag, cls, html) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (html !== undefined) n.innerHTML = html;
  return n;
}
function teamNames(t) {
  if (t.name) return t.name;
  const names = t.players.map((p) => p.name);
  return names.length <= 2 ? names.join(" и ") : `${names.slice(0, -1).join(", ")} и ${names[names.length - 1]}`;
}
function teamAvatars(t) {
  return `<span class="hat-team-avatars">${t.players.map((p) => `<span>${avatarHtml(p)}</span>`).join("")}</span>`;
}
function signed(n) {
  return n > 0 ? `+${n}` : String(n);
}

function board(hat, mode) {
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
    const row = el("div", "hat-board-row" + (t.frozen ? " hat-frozen" : ""));
    row.innerHTML = `
      <span class="hat-rank">${MEDALS[rank] && value(t) > 0 ? MEDALS[rank] : rank}</span>
      ${teamAvatars(t)}
      <span class="hat-board-who"><b>${escapeHtml(teamNames(t))}</b></span>
      <span class="hat-board-points">${value(t)}</span>`;
    list.appendChild(row);
  });
  return list;
}

function roundTag(hat) {
  return el("div", "hat-roundtag", `Раунд ${hat.roundNumber}: ${escapeHtml(hat.round.title)}`);
}

function pairOf(hat) {
  const team = hat.teams.find((t) => t.idx === hat.currentTeam);
  const explainer = team && team.players.find((p) => p.id === hat.explainerId);
  const guesser = team && team.players.find((p) => p.id === hat.guesserId);
  return { team, explainer, guesser };
}

function render(wrap, state, ctx) {
  if (state.room.status === "lobby") {
    renderLobbyView(wrap, state, null, state.room.code, {
      roomPath: `/hat/r/${state.room.code}`,
      gameTitle: "Шляпа",
      showSteps: false,
    });
    return;
  }
  const hat = state.hat;
  if (!hat) return;
  wrap.classList.add("tv-hat");

  if (state.room.status === "finished") {
    wrap.appendChild(el("h1", "logo", "🏆 Игра окончена!"));
    const best = Math.max(...hat.teams.map((t) => t.score));
    const winners = hat.teams.filter((t) => t.score === best);
    wrap.appendChild(
      el(
        "div",
        "winner-banner hat-winners",
        `${winners.map(teamAvatars).join("")}<div>Победители: <b>${escapeHtml(
          winners.map(teamNames).join(" и ")
        )}</b><small>${best} очк.</small></div>`
      )
    );
    wrap.appendChild(board(hat, "total"));
    return;
  }

  switch (hat.phase) {
    case "writing": {
      wrap.appendChild(el("h2", "hat-h3", "✍️ Все пишут слова в шляпу"));
      wrap.appendChild(hatArt({ small: true }));
      const w = hat.writing;
      wrap.appendChild(el("p", "wz-note", `Готово: <b>${w.doneCount}</b> из ${w.total}`));
      const byId = new Map(state.players.map((p) => [p.id, p]));
      const row = el("div", "tv-chips");
      w.players.forEach((x) => {
        const p = byId.get(x.id);
        if (!p) return;
        row.appendChild(el("span", "tv-chip" + (x.done ? " done" : ""), `${avatarHtml(p)} ${escapeHtml(p.name)} ${x.done ? "✓" : "…"}`));
      });
      wrap.appendChild(row);
      return;
    }
    case "teams": {
      wrap.appendChild(el("h2", "hat-h3", "Команды"));
      hat.teams.forEach((t) => {
        wrap.appendChild(el("div", "hat-board-row", `${teamAvatars(t)}<span class="hat-board-who"><b>${escapeHtml(teamNames(t))}</b></span>`));
      });
      return;
    }
    case "round_intro": {
      wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber} из ${hat.totalRounds}`));
      wrap.appendChild(el("h2", "hat-h3", escapeHtml(hat.round.title)));
      wrap.appendChild(el("p", "wz-note", escapeHtml(hat.round.rule || "")));
      wrap.appendChild(board(hat, "total"));
      return;
    }
    case "turn_ready": {
      const { team, explainer, guesser } = pairOf(hat);
      wrap.appendChild(roundTag(hat));
      wrap.appendChild(
        el(
          "div",
          "hat-turn",
          `<small>Ход команды</small><b>${team ? escapeHtml(teamNames(team)) : ""}</b>
           <p>${explainer ? escapeHtml(explainer.name) : "…"} объясняет, ${guesser ? escapeHtml(guesser.name) : "команда"} отгадывает</p>`
        )
      );
      wrap.appendChild(board(hat, "total"));
      return;
    }
    case "turn_running": {
      const { team, explainer, guesser } = pairOf(hat);
      wrap.appendChild(roundTag(hat));
      const timer = el("div", "hat-timer tv-timer");
      wrap.appendChild(timer);
      wrap.appendChild(
        el(
          "div",
          "hat-tag-line",
          `${team ? escapeHtml(teamNames(team)) : ""}: ${explainer ? escapeHtml(explainer.name) : "…"} → ${guesser ? escapeHtml(guesser.name) : "команда"}`
        )
      );
      const t = hat.turn || { guessed: [], skipped: 0, violations: 0, points: 0 };
      wrap.appendChild(el("div", "tv-points", `${signed(t.points)}`));
      wrap.appendChild(el("p", "wz-note", `Угадано: <b>${t.guessed.length}</b> · пропусков: ${t.skipped} · нарушений: ${t.violations} · в шляпе: ${hat.wordsInHat}`));
      const skew = hat.serverNow - Date.now() / 1000;
      const endsAt = hat.turnStartedAt + hat.turnSeconds - skew;
      const paint = () => {
        const left = Math.max(0, Math.ceil(endsAt - Date.now() / 1000));
        timer.textContent = `0:${String(left).padStart(2, "0")}`;
      };
      paint();
      ctx.every(250, paint);
      return;
    }
    case "turn_result": {
      const lt = hat.lastTurn;
      const team = lt && hat.teams.find((t) => t.idx === lt.teamIdx);
      wrap.appendChild(roundTag(hat));
      if (lt) {
        wrap.appendChild(
          el(
            "div",
            "hat-turn-result",
            `<div class="kicker">Ход завершён</div>
             <div class="delta ${lt.points > 0 ? "pos" : lt.points < 0 ? "neg" : "zero"}">${signed(lt.points)}</div>
             <div class="team">${team ? teamAvatars(team) + `<b>${escapeHtml(teamNames(team))}</b>` : ""}</div>
             <div class="stats"><b>${lt.guessed.length}</b> угадано · <b>${lt.skipped}</b> пропуск · <b>${lt.violations}</b> нарушений</div>`
          )
        );
      }
      wrap.appendChild(board(hat, "total"));
      return;
    }
    case "round_result": {
      wrap.appendChild(el("div", "hat-roundtag", `Раунд ${hat.roundNumber} из ${hat.totalRounds}`));
      wrap.appendChild(el("h2", "hat-h3", "Раунд сыгран"));
      wrap.appendChild(el("h3", "hat-h3", "За этот раунд"));
      wrap.appendChild(board(hat, "round"));
      wrap.appendChild(el("h3", "hat-h3", "Всего"));
      wrap.appendChild(board(hat, "total"));
      return;
    }
    default:
      wrap.appendChild(board(hat, "total"));
  }
}

export function mountHatTv(container, code) {
  mountTvScreen(container, code, { fetchState: (c, t) => hatApi.getState(c, t), render });
}
