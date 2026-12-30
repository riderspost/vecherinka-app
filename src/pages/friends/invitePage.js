import { navigate } from "../../router.js";
import { friendsApi, authApi } from "../../api.js";
import { createAvatarElement } from "../../avatarPicker.js";
import { rememberInvite } from "../../friendInvite.js";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Страница по личной ссылке /i/<код>: кто зовёт и что можно сделать.
// Не вошедшему предлагаем зарегистрироваться (код запоминается, запрос в друзья создастся после регистрации),
// вошедшему — добавить человека в друзья.
export async function renderInvitePage(container, code) {
  container.innerHTML = "";
  const root = el("div", "fr-invite-page");
  const card = el("div", "fr-invite-card");
  root.appendChild(card);
  container.appendChild(root);
  card.appendChild(el("div", "fr-logo", "PLYNGER"));

  let info;
  try {
    info = await friendsApi.inviteInfo(code);
  } catch (e) {
    card.appendChild(el("b", "", "Ссылка не работает"));
    card.appendChild(el("p", "", "Возможно, она устарела или человек удалил аккаунт."));
    const home = el("button", "fr-btn fr-btn-big", "К играм");
    home.type = "button";
    home.addEventListener("click", () => navigate("/"));
    card.appendChild(home);
    return;
  }

  const av = el("span", "fr-av fr-av-big");
  av.appendChild(createAvatarElement({ avatarType: info.inviter.avatarType, avatarValue: info.inviter.avatarValue, name: info.inviter.name }));
  card.appendChild(av);
  card.appendChild(el("b", "fr-invite-name", `${info.inviter.name} зовёт вас играть`));
  card.appendChild(el("p", "", "Игры для компании: вечеринки и корпоративы"));

  const status = el("p", "fr-invite-status");
  const button = (label, onClick, ghost) => {
    const b = el("button", ghost ? "fr-btn fr-btn-ghost fr-btn-big" : "fr-btn fr-btn-big", label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  };

  if (!info.authenticated) {
    card.appendChild(
      button("Зарегистрироваться", () => {
        rememberInvite(code);
        navigate("/account");
      })
    );
    card.appendChild(
      button(
        "Уже есть аккаунт? Войти",
        () => {
          navigate("/account");
        },
        true
      )
    );
    card.appendChild(el("small", "fr-invite-note", `После регистрации вы получите запрос в друзья от ${info.inviter.name}.`));
    rememberInvite(code);
  } else if (info.relation === "self") {
    card.appendChild(el("p", "fr-invite-status", "Это ваша ссылка. Отправьте её тем, кого хотите позвать."));
  } else if (info.relation === "friend") {
    card.appendChild(el("p", "fr-invite-status", "Вы уже друзья ✓"));
  } else if (info.relation === "outgoing") {
    card.appendChild(el("p", "fr-invite-status", "Запрос отправлен, ждём ответа."));
  } else if (info.relation === "incoming") {
    card.appendChild(button("Открыть запросы", () => navigate("/friends?tab=requests")));
  } else {
    const add = button("＋ Добавить в друзья", async () => {
      add.disabled = true;
      try {
        const res = await friendsApi.request({ inviteCode: code });
        add.remove();
        status.textContent = res.status === "accepted" ? "Теперь вы друзья ✓" : "Запрос отправлен ✓";
      } catch (e) {
        add.disabled = false;
        status.textContent = e.message;
      }
    });
    card.appendChild(add);
  }
  card.appendChild(status);

  const home = button("К играм", () => navigate("/"), true);
  card.appendChild(home);
  // чтобы вошедший видел свои данные в шапке, если откроет приложение
  authApi.session().catch(() => {});
}
