// Раздел «Жалобы»: список, карточка с блоком «Что было в игре», действия модератора.
const GAME_LABEL = { sentence: "Панчер", reverse: "Реверс", mirage: "Миражи", fanty: "Слабо?!", hat: "Шляпа" };
const STATUS_LABEL = { open: "новая", dismissed: "отклонена", warned: "предупреждён", banned: "забанен" };

export function setupReports({ api, escapeHtml }) {
  const host = document.getElementById("reports-body");
  const e = escapeHtml;
  let filter = "open";

  const fileUrl = (name) => `/admin/api/reports/file/${encodeURIComponent(name)}`;
  const avatar = (t, v) => (t === "emoji" && v ? e(v) : "👤");

  function banText(b) {
    if (!b) return "";
    return b.permanent ? "забанен навсегда" : `бан до ${e((b.until || "").slice(0, 16))} UTC`;
  }

  function audio(name, label) {
    return name ? `<div class="hint">${e(label)}</div><audio controls preload="none" src="${fileUrl(name)}"></audio>` : "";
  }

  function image(ref) {
    if (!ref) return `<span class="hint">картинка недоступна</span>`;
    const src = ref.reportFile ? fileUrl(ref.reportFile) : ref.url;
    return `<img src="${e(src)}" style="width:110px;border-radius:8px;border:1px solid #444" />`;
  }

  function snapshotHtml(s, game) {
    if (!s || s.snapshotError) return `<p class="hint">Снимок игры не сохранился.</p>`;
    let body = "";
    if (game === "sentence") {
      body = (s.rounds || []).map((r) => `
        <div style="margin:8px 0"><b>Раунд ${r.round}:</b> ${e(r.phrase)}
          <ul style="margin:4px 0">${r.answers.map((a) => `<li><b>${e(a.player)}</b>: ${e(a.text)}
            <span class="hint">· ${a.points} очк.${a.votes.length ? ", голоса: " + e(a.votes.join(", ")) : ""}</span></li>`).join("")}</ul>
        </div>`).join("") || `<p class="hint">Ответов ещё не было.</p>`;
    } else if (game === "mirage") {
      body = `<p><b>Раунд ${s.round ?? "?"}</b>, рассказчик: ${e(s.storyteller || "?")}</p>
        ${s.clueText ? `<p>Подсказка: «${e(s.clueText)}»</p>` : ""}${audio(s.clueAudio, "Подсказка голосом")}
        ${s.target ? `<div class="hint">Загаданная картинка</div>${image(s.target)}` : ""}
        <div class="hint" style="margin-top:8px">Картинки на столе</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">${(s.table || []).map((t) => `<div>${image(t.image)}<div class="hint">${e(t.owner)}</div></div>`).join("") || "—"}</div>`;
    } else if (game === "reverse") {
      body = (s.rounds || []).map((r) => `
        <div style="margin:8px 0;padding:8px;border:1px solid #444;border-radius:8px">
          <b>Раунд ${r.round}</b> · говорил: ${e(r.speaker)}, повторял: ${e(r.imitator)}
          <div>Фраза: «${e(r.phrase || "—")}»</div>
          <div class="hint">Варианты: ${(r.options || []).map((o, i) => (i === r.correctIndex ? `<b>${e(o)}</b>` : e(o))).join(" · ")}</div>
          ${r.answers.length ? `<div class="hint">Ответы: ${r.answers.map((a) => `${e(a.player)} → ${a.option + 1}`).join(", ")}</div>` : ""}
          ${audio(r.audio.original, "Запись говорящего")}${audio(r.audio.imitation, "Повтор")}${audio(r.audio.guess, "Ответ голосом")}
        </div>`).join("") || `<p class="hint">Раундов ещё не было.</p>`;
    } else {
      body = `<p class="hint">Для этой игры снимок хранит только состав игроков.</p>`;
    }
    const players = (s.players || []).map((p) => `${avatar(p.avatarType, p.avatarValue)} ${e(p.name)}${p.left ? " (вышел)" : ""}${p.registered ? "" : " (гость)"}`).join(" · ");
    return `<div class="hint">Игроки: ${players}</div>${body}`;
  }

  async function openReport(id) {
    const d = await api(`/reports/${id}`);
    const r = d.report;
    const u = d.reported;
    const isOpen = r.status === "open";
    const card = document.getElementById("report-detail");
    card.style.display = "";
    card.innerHTML = `
      <h2 style="margin-top:0">Жалоба #${r.id} · ${e(STATUS_LABEL[r.status] || r.status)}</h2>
      <p><b>${avatar(r.reportedAvatarType, r.reportedAvatarValue)} ${e(r.reportedName || "?")}</b>
        ${u ? `(${e(u.email)}) ${u.ban ? `<span class="tag-pill tag-pending">${banText(u.ban)}</span>` : ""}` : `<span class="hint">гость без аккаунта</span>`}</p>
      <p>Причина: <b>${e(r.reasonText)}</b>${r.comment ? `<br>Комментарий: «${e(r.comment)}»` : ""}</p>
      <p class="hint">${e(GAME_LABEL[r.gameType] || r.gameType || "")} · игра ${e(r.roomCode || "")} · ${e(r.createdAt)}
        · пожаловался: ${d.reporter ? e(d.reporter.email) : "—"}</p>
      <div class="row-actions" style="margin:10px 0">
        ${isOpen ? `<button class="btn secondary" data-act="dismiss">Отклонить</button>
        <button class="btn secondary" data-act="warn">Предупредить</button>` : ""}
        ${u && !(u.ban) ? `<button class="btn danger" data-act="ban">Забанить навсегда</button>` : ""}
        ${u && u.ban ? `<button class="btn" data-act="unban">Снять бан</button>` : ""}
      </div>
      <h3>Что было в игре</h3>
      ${snapshotHtml(d.snapshot, r.gameType)}
      <h3>История жалоб на игрока</h3>
      ${d.history.length ? `<ul>${d.history.map((h) => `<li>${e(h.createdAt)} · ${e(h.reasonText)} · ${e(STATUS_LABEL[h.status] || h.status)} <a href="#" data-open="${h.id}">открыть</a></li>`).join("")}</ul>` : `<p class="hint">Других жалоб нет.</p>`}
      ${d.bans.length ? `<h3>Баны</h3><ul>${d.bans.map((b) => `<li>${e(b.createdAt)} · ${b.kind === "auto" ? "авто" : "админ"} · ${b.permanent ? "навсегда" : "до " + e((b.until || "").slice(0, 16))}${b.liftedAt ? " · снят " + e(b.liftedAt) : ""}</li>`).join("")}</ul>` : ""}
    `;
    card.querySelectorAll("[data-open]").forEach((a) => a.addEventListener("click", (ev) => { ev.preventDefault(); openReport(a.dataset.open); }));
    card.querySelectorAll("[data-act]").forEach((btn) => btn.addEventListener("click", async () => {
      const act = btn.dataset.act;
      try {
        if (act === "dismiss") await api(`/reports/${id}/dismiss`, { method: "POST", body: JSON.stringify({}) });
        if (act === "warn") {
          const text = prompt("Текст предупреждения (игрок увидит его при следующем входе):", "Нам пришла жалоба на ваше поведение в игре. Играйте уважительно.");
          if (text === null) return;
          await api(`/reports/${id}/warn`, { method: "POST", body: JSON.stringify({ text }) });
        }
        if (act === "ban") {
          if (!confirm("Забанить навсегда? Доступ к онлайн-играм закроется, снять бан сможете только вы.")) return;
          await api(`/reports/${id}/ban`, { method: "POST", body: JSON.stringify({}) });
        }
        if (act === "unban") await api(`/users/${u.id}/unban`, { method: "POST", body: JSON.stringify({}) });
        await refresh();
        await openReport(id);
      } catch (err) {
        alert(err.message);
      }
    }));
    card.scrollIntoView({ behavior: "smooth" });
  }

  async function refresh() {
    const [list, settings] = await Promise.all([api(`/reports?status=${filter}`), api("/moderation-settings")]);
    const tab = document.getElementById("reports-tab-btn");
    if (tab) tab.textContent = list.openCount ? `Жалобы (${list.openCount})` : "Жалобы";
    const rows = list.reports.map((r) => `
      <tr>
        <td>${e(r.createdAt)}</td>
        <td>${avatar(r.reportedAvatarType, r.reportedAvatarValue)} ${e(r.reportedName || "?")}${r.reportedTotal ? ` <span class="hint">(жалоб за 30 дн.: ${r.reportedTotal})</span>` : ""}</td>
        <td>${e(r.reasonText)}</td><td>${e(GAME_LABEL[r.gameType] || "")}</td>
        <td>${e(STATUS_LABEL[r.status] || r.status)}</td>
        <td><button class="btn secondary" data-open="${r.id}">Открыть</button></td>
      </tr>`).join("");
    host.innerHTML = `
      <div class="row-actions" style="margin-bottom:8px">
        <button class="btn ${filter === "open" ? "" : "secondary"}" data-filter="open">Новые</button>
        <button class="btn ${filter === "closed" ? "" : "secondary"}" data-filter="closed">Закрытые</button>
        <button class="btn secondary" id="reports-refresh">Обновить</button>
        <label style="margin-left:auto">Автобан на <input type="number" min="1" max="365" id="autoban-days" value="${settings.autobanDays}" style="width:60px" /> дн.
          <button class="btn secondary" id="autoban-save">Сохранить</button></label>
      </div>
      ${list.reports.length ? `<div class="table-scroll"><table><thead><tr><th>Когда</th><th>На кого</th><th>Причина</th><th>Игра</th><th>Статус</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>` : `<p class="hint">Жалоб нет.</p>`}
      <p class="hint">Автобан: жалобы от ${settings.reporters} разных игроков за ${settings.windowDays} дней закрывают доступ к онлайн-играм (по коду и с друзьями играть можно). Бан от админа — навсегда. Закрытые жалобы удаляются через 30 дней.</p>`;
    host.querySelectorAll("[data-filter]").forEach((b) => b.addEventListener("click", () => { filter = b.dataset.filter; refresh(); }));
    host.querySelectorAll("button[data-open]").forEach((b) => b.addEventListener("click", () => openReport(b.dataset.open)));
    document.getElementById("reports-refresh").addEventListener("click", refresh);
    document.getElementById("autoban-save").addEventListener("click", async () => {
      try {
        await api("/moderation-settings", { method: "PUT", body: JSON.stringify({ autobanDays: Number(document.getElementById("autoban-days").value) }) });
        alert("Сохранено");
      } catch (err) { alert(err.message); }
    });
  }

  return refresh;
}
