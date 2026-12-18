import { navigate } from "./router.js";
import { openBottomSheet } from "./swipeSheet.js";
import { forgetAccountLinkedSessions } from "./storage.js";
import { createAvatarElement } from "./avatarPicker.js";
import { authApi } from "./api.js";
import { forgetPush } from "./pushClient.js";

function row(icon, text, onClick, className = "") {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `hub-row ${className}`.trim();
  btn.innerHTML = `<span class="hub-row-icon" aria-hidden="true">${icon}</span><span></span><span class="hub-row-arrow" aria-hidden="true">›</span>`;
  btn.children[1].textContent = text;
  btn.addEventListener("click", onClick);
  return btn;
}

// Шторка «Аккаунт» по тапу на аватар в шапке: имя, аватар, монеты, выход.
// Монеты здесь не показываем: они в шапке и ведут на экран монет.
export function openAccountSheet(session) {
  openBottomSheet({
    title: "Аккаунт",
    build: (content, close) => {
      content.classList.add("account-sheet");

      const head = document.createElement("div");
      head.className = "hub-profile-head";
      const av = document.createElement("span");
      av.className = "hub-profile-avatar";
      av.appendChild(createAvatarElement({ avatarType: session.avatarType, avatarValue: session.avatarValue, name: session.name }));
      const name = document.createElement("b");
      name.textContent = session.name || "Без имени";
      const mail = document.createElement("small");
      mail.textContent = session.email || "";
      head.appendChild(av);
      head.appendChild(name);
      head.appendChild(mail);
      content.appendChild(head);

      const go = (path) => () => {
        close();
        navigate(path);
      };
      const list = document.createElement("div");
      list.className = "hub-list";
      list.appendChild(row("🖼️", "Имя и аватар", go("/profile/edit")));
      const logout = row("🚪", "Выйти из аккаунта", async () => {
        logout.disabled = true;
        try {
          await forgetAccountLinkedSessions();
          await forgetPush();
          await authApi.logout();
          close();
          navigate("/");
        } catch (e) {
          logout.disabled = false;
        }
      }, "danger");
      logout.querySelector(".hub-row-arrow").textContent = "";
      list.appendChild(logout);
      content.appendChild(list);
    },
  });
}
