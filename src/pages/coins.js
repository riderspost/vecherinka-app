import { navigate } from "../router.js";
import { mountWizardFrame } from "../wizard.js";
import { authApi, coinsApi } from "../api.js";
import { escapeHtml } from "../utils.js";
import { coinWord } from "./hub/shell.js";

const REASONS = {
  dare_approved: "Фант одобрен",
  truth_approved: "Вопрос одобрен",
};

function dateLabel(value) {
  if (!value) return "";
  const d = new Date(String(value).replace(" ", "T") + "Z");
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "long" });
}

// «Мои монеты»: баланс и история начислений. Тратить пока нельзя.
export function renderCoinsPage(container) {
  const body = mountWizardFrame(container, { current: 1, total: 0, title: "Мои монеты", onBack: () => navigate("/") });
  body.classList.add("settings-body");

  authApi
    .session()
    .catch(() => ({ authenticated: false }))
    .then((session) => {
      if (!session.authenticated) {
        const gate = document.createElement("div");
        gate.className = "hub-gate";
        gate.innerHTML = `<span class="hub-gate-emoji" aria-hidden="true">🪙</span><b>Монеты за ваши идеи</b><p>Войдите, чтобы получать монеты за одобренные фанты и вопросы.</p>`;
        const login = document.createElement("button");
        login.type = "button";
        login.className = "hub-login-btn";
        login.textContent = "Войти";
        login.addEventListener("click", () => navigate("/account"));
        gate.appendChild(login);
        body.appendChild(gate);
        return;
      }
      body.innerHTML = `<p class="wz-note wz-note-left">Загружаем…</p>`;
      coinsApi
        .history()
        .then((res) => {
          body.innerHTML = "";
          const card = document.createElement("div");
          card.className = "coins-balance";
          card.innerHTML = `<span aria-hidden="true">🪙</span><b>${res.balance}</b><small>${coinWord(res.balance)}</small>`;
          body.appendChild(card);

          const spend = document.createElement("p");
          spend.className = "hub-desc";
          spend.textContent = "Скоро монеты можно будет тратить.";
          body.appendChild(spend);

          const earn = document.createElement("p");
          earn.className = "hub-desc";
          earn.textContent = "Как получить: предложите фант (+2) или вопрос (+1) во вкладке «Идеи». Монеты придут, когда идею одобрят.";
          body.appendChild(earn);

          const h = document.createElement("h3");
          h.className = "hub-h";
          h.textContent = "История";
          body.appendChild(h);
          if (!res.items.length) {
            const none = document.createElement("p");
            none.className = "wz-note wz-note-left";
            none.textContent = "Пока пусто.";
            body.appendChild(none);
            return;
          }
          const list = document.createElement("div");
          list.className = "coins-list";
          res.items.forEach((i) => {
            const row = document.createElement("div");
            row.className = "coins-row";
            row.innerHTML = `<div><b>${escapeHtml(REASONS[i.reason] || "Начисление")}</b><small>${escapeHtml(i.text || "")}</small><small>${dateLabel(i.createdAt)}</small></div><span class="coins-delta">${i.delta > 0 ? "+" : ""}${i.delta}</span>`;
            list.appendChild(row);
          });
          body.appendChild(list);
        })
        .catch((e) => {
          body.innerHTML = `<p class="error-msg">${escapeHtml(e.message)}</p>`;
        });
    });
}
