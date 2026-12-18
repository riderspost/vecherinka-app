import { navigate } from "../../router.js";
import { authApi, coinsApi } from "../../api.js";
import { mountGameTab } from "../../activeGame.js";
import { mountInviteBanner } from "../../inviteBanner.js";
import { createAvatarElement } from "../../avatarPicker.js";
import { openAccountSheet } from "../../accountSheet.js";
import { mountFriendsWatch } from "../../friendsWatch.js";
import { syncPush } from "../../pushClient.js";

const TABS = [
  { id: "games", path: "/", icon: "🎮", label: "Игры" },
  { id: "online", path: "/online", icon: "🌐", label: "Онлайн" },
  { id: "friends", path: "/friends", icon: "👥", label: "Друзья" },
  { id: "settings", path: "/settings", icon: "⚙️", label: "Настройки" },
];

function link(path, className, child) {
  const a = document.createElement("a");
  a.href = path;
  a.className = className;
  if (typeof child === "string") a.textContent = child;
  else if (child) a.appendChild(child);
  a.addEventListener("click", (e) => {
    // let ctrl/cmd-click open a new tab as usual
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate(path);
  });
  return a;
}

export function coinWord(n) {
  const last = n % 10;
  const tens = n % 100;
  if (tens >= 11 && tens <= 14) return "монет";
  if (last === 1) return "монета";
  if (last >= 2 && last <= 4) return "монеты";
  return "монет";
}

function accountButton(session, getBalance) {
  // Аватар и имя в шапке: плашка нажимается и открывает шторку «Аккаунт».
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "hub-chip hub-chip-btn";
  btn.setAttribute("aria-label", `Аккаунт: ${session.name || "профиль"}`);
  const av = document.createElement("span");
  av.className = "hub-chip-avatar";
  av.appendChild(createAvatarElement({ avatarType: session.avatarType, avatarValue: session.avatarValue, name: session.name }));
  const name = document.createElement("span");
  name.className = "hub-chip-name";
  name.textContent = session.name || "Профиль";
  btn.appendChild(av);
  btn.appendChild(name);
  btn.addEventListener("click", () => openAccountSheet(session, getBalance()));
  return btn;
}

// The frame shared by the three home tabs: logo and account chip on top,
// the tab's content in the middle, the tab bar at the bottom.
// В середине нижнего меню появляется круглая кнопка активной игры (если игрок сейчас в игре).
// Returns { body, sessionPromise }.
export function mountHubShell(container, activeTab) {
  container.innerHTML = "";
  const sessionPromise = authApi.session().catch(() => ({ authenticated: false }));

  let balanceNow = null;
  let friendsBadge = null;
  const root = document.createElement("div");
  root.className = "hub";

  const top = document.createElement("header");
  top.className = "hub-top";
  top.appendChild(link("/", "hub-logo", "PLYNGER"));
  const actions = document.createElement("div");
  actions.className = "hub-top-actions";
  const coinsSlot = document.createElement("div");
  actions.appendChild(coinsSlot);
  const accountSlot = document.createElement("div");
  actions.appendChild(accountSlot);
  top.appendChild(actions);

  const scroll = document.createElement("div");
  scroll.className = "hub-scroll";
  const body = document.createElement("main");
  body.className = "hub-body";
  const bannerSlot = document.createElement("div");
  bannerSlot.className = "fr-banner-slot";
  scroll.appendChild(bannerSlot);
  scroll.appendChild(body);

  const nav = document.createElement("nav");
  nav.className = "hub-tabs";
  nav.setAttribute("aria-label", "Разделы");
  TABS.forEach((tab) => {
    const a = link(tab.path, "hub-tab");
    // «Идеи» и «Приватность» живут внутри «Настроек»: подсвечиваем их вкладку
    const current = activeTab === "ideas" || activeTab === "privacy" ? "settings" : activeTab;
    if (tab.id === current) a.setAttribute("aria-current", "page");
    const icon = document.createElement("span");
    icon.className = "hub-tab-icon";
    icon.textContent = tab.icon;
    const label = document.createElement("span");
    label.textContent = tab.label;
    a.appendChild(icon);
    a.appendChild(label);
    if (tab.id === "friends") {
      friendsBadge = document.createElement("span");
      friendsBadge.className = "hub-badge";
      friendsBadge.hidden = true;
      friendsBadge.setAttribute("aria-label", "Новые запросы в друзья");
      a.appendChild(friendsBadge);
    }
    nav.appendChild(a);
  });

  root.appendChild(top);
  root.appendChild(scroll);
  root.appendChild(nav);
  container.appendChild(root);
  mountGameTab(nav);

  sessionPromise.then((session) => {
    mountInviteBanner(root, nav, session);
    if (session.authenticated && !session.profileComplete) {
      navigate("/profile/edit");
      return;
    }
    accountSlot.innerHTML = "";
    if (session.authenticated) {
      accountSlot.appendChild(accountButton(session, () => balanceNow));
      showCoins(session);
      // запросы в друзья: цифра на вкладке и (на «Играх») плашка
      mountFriendsWatch({ root, badge: friendsBadge, bannerSlot: activeTab === "games" ? bannerSlot : null });
      syncPush();
    } else {
      accountSlot.appendChild(link("/account", "hub-login", "Войти"));
    }
  });

  // Монеты в шапке; если с прошлого раза одобрили идеи, один раз показываем плашку «+N монет».
  function showCoins() {
    coinsApi
      .balance()
      .then((res) => {
        const chip = link("/coins", "hub-coins");
        chip.setAttribute("aria-label", "Мои монеты");
        chip.innerHTML = `<span aria-hidden="true">🪙</span><b></b>`;
        balanceNow = res.balance;
        chip.querySelector("b").textContent = String(res.balance);
        coinsSlot.innerHTML = "";
        coinsSlot.appendChild(chip);
        if (res.unseenCoins > 0) {
          const toast = document.createElement("div");
          toast.className = "coin-toast";
          toast.setAttribute("role", "status");
          toast.textContent = `🪙 +${res.unseenCoins} ${coinWord(res.unseenCoins)} за одобренные идеи`;
          root.appendChild(toast);
          setTimeout(() => toast.remove(), 6000);
          coinsApi.markSeen().catch(() => {});
        }
      })
      .catch(() => {});
  }

  const shell = {
    body,
    sessionPromise,
  };
  return shell;
}

export function goTo(path) {
  navigate(path);
}
