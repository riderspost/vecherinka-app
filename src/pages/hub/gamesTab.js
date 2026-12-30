import { navigate } from "../../router.js";
import { GAMES } from "../../games.js";
import { modeLabel, modeIconHtml } from "./devices.js";
import { renderInstallBanner } from "./install.js";
import { escapeHtml } from "../../utils.js";
import { joinByCodeForm } from "./joinForm.js";

function heading(text, description) {
  const wrap = document.createElement("div");
  wrap.className = "hub-title";
  const h = document.createElement("h2");
  h.className = "hub-h";
  h.textContent = text;
  wrap.appendChild(h);
  if (description) {
    const p = document.createElement("p");
    p.className = "hub-desc";
    p.textContent = description;
    wrap.appendChild(p);
  }
  return wrap;
}

export function renderGamesTab(shell) {
  const { body } = shell;

  renderInstallBanner(body);

  body.appendChild(joinByCodeForm());

  const section = document.createElement("div");
  section.className = "hub-section";
  section.appendChild(
    heading("Игры", "Выберите игру для компании. Значок на карточке: играют вместе или удалённо.")
  );

  // Filter by where the game is played. A game with both modes shows up under both.
  const FILTERS = [
    { id: "all", label: "Все игры" },
    { id: "inperson", label: "Вместе", icon: modeIconHtml("inperson") },
    { id: "remote", label: "Удалённо", icon: modeIconHtml("remote") },
  ];
  let activeFilter = "all";
  const filterRow = document.createElement("div");
  filterRow.className = "hub-filters";
  filterRow.setAttribute("role", "group");
  filterRow.setAttribute("aria-label", "Где играть");
  const list = document.createElement("div");
  list.className = "hub-games";

  function drawGames() {
    list.innerHTML = "";
    GAMES.filter((g) => activeFilter === "all" || g.modes.includes(activeFilter)).forEach((game) => {
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = `hub-tile t${((game.tone - 1) % 4) + 1}`;
      tile.innerHTML = `
        <span class="hub-tile-art" aria-hidden="true">${game.emoji}</span>
        <span class="hub-tile-title">${escapeHtml(game.title)}</span>
        <span class="hub-tile-desc">${escapeHtml(game.desc)}</span>
        <span class="hub-tile-meta">${game.max ? `${game.min}–${game.max}` : `от ${game.min}`} игроков</span>
        <span class="hub-ribbon">${game.modes.map((m) => `<span class="hub-ribbon-mode">${modeIconHtml(m)}${escapeHtml(modeLabel(m))}</span>`).join('<span class="hub-ribbon-sep">|</span>')}</span>
      `;
      tile.addEventListener("click", () => navigate(game.path));
      list.appendChild(tile);
    });
  }

  FILTERS.forEach((f) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "hub-filter";
    btn.setAttribute("aria-pressed", String(f.id === activeFilter));
    const count = f.id === "all" ? GAMES.length : GAMES.filter((g) => g.modes.includes(f.id)).length;
    btn.innerHTML = `${f.icon || ""}${escapeHtml(f.label)} <span class="hub-filter-cnt">${count}</span>`;
    btn.addEventListener("click", () => {
      activeFilter = f.id;
      filterRow.querySelectorAll(".hub-filter").forEach((el, i) => el.setAttribute("aria-pressed", String(FILTERS[i].id === activeFilter)));
      drawGames();
    });
    filterRow.appendChild(btn);
  });
  section.appendChild(filterRow);
  drawGames();
  section.appendChild(list);
  body.appendChild(section);
}
