// ТВ-экран «Миражей»: рассказчик, ассоциация, карты на столе, итоги раунда.
// Руку игроков и то, кто за какую карту голосует, до раскрытия не показываем.
import { mirageApi } from "../../api.js";
import { mountTvScreen } from "../../tvKit.js";
import { renderLobbyView } from "../../lobby.js";
import { avatarHtml } from "../../avatarPicker.js";
import { escapeHtml } from "../../utils.js";

// Highest score first; equal scores keep a stable order (by name).
const byScoreDesc = (a, b) => b.totalScore - a.totalScore || String(a.name || "").localeCompare(String(b.name || ""), "ru");

const MEDALS = { 1: "🥇", 2: "🥈", 3: "🥉" };

function el(tag, cls, html) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (html !== undefined) n.innerHTML = html;
  return n;
}
function signed(n) {
  return n > 0 ? `+${n}` : String(n);
}

function clueBox(m, teller) {
  const body = m.clue && m.clue.text ? `<b>«${escapeHtml(m.clue.text)}»</b>` : `<b>🗣 Ассоциация звучит вслух</b>`;
  return el("div", "mr-clue", `<small>${escapeHtml(teller ? teller.name : "Ведущий")} загадал(а):</small>${body}`);
}

function cardsRow(cards, { target = null, owners = null, voters = null } = {}) {
  const row = el("div", "tv-cards");
  cards.forEach((c) => {
    const owner = owners && owners[c.ownerId];
    const vs = voters ? voters(c) : "";
    const box = el(
      "div",
      "tv-card" + (target !== null && c.cardId === target ? " target" : ""),
      `<img src="${c.url}" alt=""><span class="mr-num">${c.pos}</span>${
        owner ? `<small>${escapeHtml(owner.name)}</small>` : ""
      }${vs}`
    );
    row.appendChild(box);
  });
  return row;
}

function scoreBoard(players, winScore) {
  const sorted = players.slice().sort(byScoreDesc);
  const board = el("div", "hat-board");
  let rank = 0;
  let prev = null;
  sorted.forEach((pl, i) => {
    if (prev === null || pl.totalScore !== prev) {
      rank = i + 1;
      prev = pl.totalScore;
    }
    board.appendChild(
      el(
        "div",
        "hat-board-row",
        `<span class="hat-rank">${MEDALS[rank] && pl.totalScore > 0 ? MEDALS[rank] : rank}</span>
         <span class="hat-team-avatars"><span>${avatarHtml(pl)}</span></span>
         <span class="hat-board-who"><b>${escapeHtml(pl.name)}${pl.left ? " (вышел)" : ""}</b>${
           winScore ? `<small>из ${winScore}</small>` : ""
         }</span>
         <span class="hat-board-points">${pl.totalScore}</span>`
      )
    );
  });
  return board;
}

function render(wrap, state) {
  wrap.classList.add("tv-mirage");
  if (state.room.status === "lobby") {
    renderLobbyView(wrap, state, null, state.room.code, {
      roomPath: `/mirage/r/${state.room.code}`,
      gameTitle: "Миражи",
      showSteps: false,
    });
    return;
  }
  const m = state.mirage;
  if (!m) return;
  const players = state.players.filter((p) => !p.isDisplay);
  const byId = Object.fromEntries(state.players.map((p) => [p.id, p]));
  const teller = byId[m.storytellerId];

  if (state.room.status === "finished" || m.phase === "finished") {
    const all = players.concat(state.leftPlayers || []);
    const contenders = all.filter((p) => !p.left).sort(byScoreDesc);
    const top = contenders.length ? contenders[0].totalScore : 0;
    const winners = contenders.filter((p) => p.totalScore === top && top > 0);
    wrap.appendChild(el("h2", "hat-h3", "Игра окончена"));
    wrap.appendChild(el("div", "mr-trophy", "🏆"));
    wrap.appendChild(
      el(
        "p",
        "tagline",
        winners.length > 1
          ? `Ничья на первом месте: ${winners.map((w) => escapeHtml(w.name)).join(" и ")}`
          : winners.length
          ? `Победил(а) ${escapeHtml(winners[0].name)}!`
          : "Никто не набрал очков."
      )
    );
    wrap.appendChild(scoreBoard(all, null));
    return;
  }

  wrap.appendChild(el("div", "hat-roundtag", `Раунд ${m.roundNumber} · до ${m.winScore} очков`));

  switch (m.phase) {
    case "clue":
      wrap.appendChild(el("h2", "hat-h3", `${escapeHtml(teller ? teller.name : "Рассказчик")} придумывает ассоциацию`));
      wrap.appendChild(el("p", "wz-note", "Выбрал карту и загадывает её другим."));
      wrap.appendChild(scoreBoard(players, m.winScore));
      break;
    case "pick": {
      wrap.appendChild(clueBox(m, teller));
      const slots = m.slots || [];
      const done = slots.filter((s) => s.done).length;
      wrap.appendChild(el("h2", "hat-h3", "Выбирайте подходящую карту"));
      wrap.appendChild(el("p", "wz-note", `Положили карты: <b>${done}</b> из ${slots.length}`));
      const chips = el("div", "tv-chips");
      slots.forEach((s) => {
        const p = byId[s.playerId];
        if (p) chips.appendChild(el("span", "tv-chip" + (s.done ? " done" : ""), `${avatarHtml(p)} ${escapeHtml(p.name)} ${s.done ? "✓" : "…"}`));
      });
      wrap.appendChild(chips);
      break;
    }
    case "vote": {
      wrap.appendChild(clueBox(m, teller));
      wrap.appendChild(el("h2", "hat-h3", "Какая карта у рассказчика?"));
      wrap.appendChild(cardsRow((m.table || []).map((c) => ({ ...c, ownerId: null })).sort((a, b) => a.pos - b.pos)));
      const vs = m.voters || [];
      wrap.appendChild(el("p", "wz-note", `Проголосовали: <b>${vs.filter((v) => v.done).length}</b> из ${vs.length}`));
      const vchips = el("div", "tv-chips tv-votechips");
      vs.forEach((v) => {
        const p = byId[v.playerId];
        if (p) vchips.appendChild(el("span", "tv-chip tv-votechip" + (v.done ? " done" : " wait"), `${avatarHtml(p)} <span class="tv-vname">${escapeHtml(p.name)}</span> <b>${v.done ? "✓ проголосовал" : "…"}</b>`));
      });
      wrap.appendChild(vchips);
      break;
    }
    case "result": {
      const r = m.result;
      if (!r) break;
      wrap.appendChild(clueBox(m, teller));
      if (r.step === 2) {
        wrap.appendChild(el("h2", "hat-h3", "Очки за раунд"));
        const list = el("div", "mr-points");
        players
          .slice()
          .sort(byScoreDesc)
          .forEach((pl) => {
            const g = r.gains[pl.id] || { points: 0, reasons: [] };
            list.appendChild(
              el(
                "div",
                "mr-prow",
                `<div class="mr-prow-top"><span class="mr-av">${avatarHtml(pl)}</span>
                   <span class="mr-prow-who"><b>${escapeHtml(pl.name)}</b><small>${
                     g.reasons.length ? escapeHtml(g.reasons.join(", ")) : "в этом раунде без очков"
                   }</small></span>
                   <span class="mr-gain">${g.points ? signed(g.points) : "0"}</span></div>
                 <small class="mr-total">${pl.totalScore} из ${m.winScore}</small>`
              )
            );
          });
        wrap.appendChild(list);
      } else {
        const cards = r.cards.slice().sort((a, b) => a.pos - b.pos);
        const target = cards.find((c) => c.cardId === r.targetCardId) || cards[0];
        const owner = byId[target.ownerId] || teller;
        wrap.appendChild(el("h2", "hat-h3", `⭐ Это была карта ${escapeHtml(owner ? owner.name : "рассказчика")}`));
        wrap.appendChild(
          el(
            "p",
            "wz-note",
            r.kind === "none" ? "Никто не угадал" : r.kind === "all" ? "Угадали все" : `Угадали ${target.voterIds.length}`
          )
        );
        const names = (ids) => ids.map((id) => byId[id]).filter(Boolean);
        wrap.appendChild(
          cardsRow(cards, {
            target: target.cardId,
            owners: byId,
            voters: (c) =>
              c.voterIds.length
                ? `<span class="tv-voters">${names(c.voterIds).map((p) => avatarHtml(p)).join("")}</span>`
                : "",
          })
        );
      }
      break;
    }
    default:
      wrap.appendChild(scoreBoard(players, m.winScore));
  }
}

export function mountMirageTv(container, code) {
  mountTvScreen(container, code, { fetchState: (c, t) => mirageApi.getState(c, t), render });
}
