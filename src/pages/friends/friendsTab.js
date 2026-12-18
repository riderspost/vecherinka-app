import { navigate } from "../../router.js";
import { sameSig } from "../../renderGuard.js";
import { friendsApi, isSignedIn, onlineApi } from "../../api.js";
import { createAvatarElement } from "../../avatarPicker.js";
import { openBottomSheet } from "../../swipeSheet.js";
import { openInstallSheet } from "../../installSheet.js";
import { detectPlatform, isRunningStandalone } from "../../pwaInstall.js";
import { enablePush, pushPermission, syncPush } from "../../pushClient.js";
import { announceFriendsChanged, FRIENDS_CHANGED } from "../../friendsWatch.js";
import { openInviteSheet } from "./inviteSheet.js";

const REFRESH_MS = 30000;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function avatar(person) {
  const wrap = el("span", "fr-av");
  wrap.appendChild(createAvatarElement({ avatarType: person.avatarType, avatarValue: person.avatarValue, name: person.name }));
  return wrap;
}

function pad(n) {
  return String(n).padStart(2, "0");
}

// «был вчера, 21:40», «был 3 дня назад»
export function lastSeenText(lastSeenAt, nowSec) {
  if (!lastSeenAt) return "давно не заходил(а)";
  const seen = new Date(lastSeenAt * 1000);
  const now = new Date(nowSec * 1000);
  const startOf = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((startOf(now) - startOf(seen)) / 86400000);
  const time = `${pad(seen.getHours())}:${pad(seen.getMinutes())}`;
  if (days <= 0) return `был(а) сегодня, ${time}`;
  if (days === 1) return `был(а) вчера, ${time}`;
  const last = days % 10;
  const word = days % 100 >= 11 && days % 100 <= 14 ? "дней" : last === 1 ? "день" : last >= 2 && last <= 4 ? "дня" : "дней";
  return `был(а) ${days} ${word} назад`;
}

function sourceText(person) {
  return person.source === "invite" ? "пригласил(а) вас по ссылке" : "хочет дружить";
}

function personRow(person, subtitle, extra) {
  const row = el("div", "fr-row");
  row.appendChild(avatar(person));
  const text = el("div", "fr-row-text");
  text.appendChild(el("b", "", person.name));
  text.appendChild(el("small", "", subtitle));
  row.appendChild(text);
  if (extra) row.appendChild(extra);
  return row;
}

function actionButton(label, className, onClick) {
  const btn = el("button", className, label);
  btn.type = "button";
  btn.addEventListener("click", async (e) => {
    e.stopPropagation();
    btn.disabled = true;
    try {
      await onClick();
    } catch (err) {
      btn.disabled = false;
    }
  });
  return btn;
}

function openFriendSheet(friend, onDone) {
  openBottomSheet({
    title: friend.name,
    build: (content, close) => {
      const head = el("div", "hub-profile-head");
      const av = el("span", "hub-profile-avatar");
      av.appendChild(createAvatarElement({ avatarType: friend.avatarType, avatarValue: friend.avatarValue, name: friend.name }));
      head.appendChild(av);
      head.appendChild(el("b", "", friend.name));
      content.appendChild(head);
      const list = el("div", "hub-list");
      if (friend.blocked) {
        content.appendChild(el("p", "gm-sheet-text", "Вы заблокировали этого человека: не видите игры друг друга и не получаете приглашения. Друзьями остаётесь."));
        const unblock = el("button", "hub-row");
        unblock.type = "button";
        unblock.innerHTML = `<span class="hub-row-icon" aria-hidden="true">✅</span><span></span>`;
        unblock.children[1].textContent = "Разблокировать";
        unblock.addEventListener("click", async () => {
          unblock.disabled = true;
          try {
            await onlineApi.unblock(friend.blockId);
            close();
            onDone();
          } catch (e) {
            unblock.disabled = false;
          }
        });
        list.appendChild(unblock);
      }
      const remove = el("button", "hub-row danger");
      remove.type = "button";
      remove.innerHTML = `<span class="hub-row-icon" aria-hidden="true">🗑️</span><span></span>`;
      remove.children[1].textContent = "Удалить из друзей";
      remove.addEventListener("click", async () => {
        remove.disabled = true;
        try {
          await friendsApi.remove(friend.id);
          close();
          onDone();
        } catch (e) {
          remove.disabled = false;
        }
      });
      list.appendChild(remove);
      content.appendChild(list);
    },
  });
}

// Предложение включить уведомления: только там, где они вообще возможны.
function pushPrompt() {
  const state = pushPermission();
  if (state === "granted") {
    syncPush();
    return null;
  }
  if (state === "denied") return null;
  const box = el("div", "fr-push");
  const text = el("div", "fr-push-text");
  text.appendChild(el("b", "", "Включите уведомления"));
  if (state === "unsupported") {
    // iPhone: пуши работают только из установленного приложения
    if (detectPlatform() !== "ios" || isRunningStandalone()) return null;
    text.appendChild(el("small", "", "Чтобы узнавать о запросах в друзья, добавьте PLYNGER на экран «Домой»"));
    box.appendChild(text);
    const how = el("button", "fr-btn", "Как");
    how.type = "button";
    how.addEventListener("click", openInstallSheet);
    box.appendChild(how);
    return box;
  }
  text.appendChild(el("small", "", "Скажем, когда вас добавят в друзья или примут ваш запрос"));
  box.appendChild(text);
  const go = el("button", "fr-btn", "Включить");
  go.type = "button";
  go.addEventListener("click", async () => {
    go.disabled = true;
    const result = await enablePush();
    if (result === "granted") box.remove();
    else {
      go.disabled = false;
      if (result === "denied") box.remove();
      else if (result === "error") text.lastChild.textContent = "Не получилось. Попробуйте ещё раз позже";
    }
  });
  box.appendChild(go);
  return box;
}

// Вкладка «Друзья»: «Друзья / Запросы», кнопка «Позвать в PLYNGER», группы «В сети / Не в сети».
export function renderFriendsTab(shell) {
  const { body } = shell;
  body.appendChild(el("h2", "hub-h", "Друзья"));

  if (!isSignedIn()) {
    shell.sessionPromise.then((session) => {
      if (session.authenticated) return;
      const box = el("div", "fr-empty");
      box.appendChild(el("div", "fr-empty-ic", "👥"));
      box.appendChild(el("b", "", "Друзья живут в аккаунте"));
      box.appendChild(el("p", "", "Войдите или зарегистрируйтесь, чтобы добавлять друзей и звать их в игры."));
      const go = el("button", "fr-btn fr-btn-big", "Войти");
      go.type = "button";
      go.addEventListener("click", () => navigate("/account"));
      box.appendChild(go);
      body.appendChild(box);
    });
    return;
  }

  let tab = new URLSearchParams(window.location.search).get("tab") === "requests" ? "requests" : "friends";
  let data = null;

  const invite = el("button", "fr-invite-btn", "＋ Позвать в PLYNGER");
  invite.type = "button";
  invite.addEventListener("click", openInviteSheet);
  body.appendChild(invite);

  const pushSlot = el("div");
  body.appendChild(pushSlot);

  const seg = el("div", "fr-seg");
  seg.setAttribute("role", "tablist");
  const segFriends = el("button", "fr-seg-btn");
  const segRequests = el("button", "fr-seg-btn");
  [segFriends, segRequests].forEach((b) => {
    b.type = "button";
    b.setAttribute("role", "tab");
  });
  seg.append(segFriends, segRequests);
  body.appendChild(seg);

  const view = el("div", "fr-view");
  body.appendChild(view);

  segFriends.addEventListener("click", () => {
    tab = "friends";
    draw();
  });
  segRequests.addEventListener("click", () => {
    tab = "requests";
    draw();
  });

  function drawFriends() {
    if (!data.friends.length) {
      const box = el("div", "fr-empty");
      box.appendChild(el("div", "fr-empty-ic", "👋"));
      box.appendChild(el("b", "", "Пока никого нет"));
      box.appendChild(el("p", "", "Позовите друзей в PLYNGER, играть вместе веселее."));
      view.appendChild(box);
      return;
    }
    const online = data.friends.filter((f) => f.online);
    const offline = data.friends.filter((f) => !f.online);
    const group = (title, list, isOnline) => {
      if (!list.length) return;
      view.appendChild(el("div", "fr-group", `${title} · ${list.length}`));
      const box = el("div", "hub-list fr-list");
      list.forEach((f) => {
        const row = personRow(f, f.blocked ? "заблокирован" : isOnline ? "в сети" : lastSeenText(f.lastSeenAt, data.now));
        row.classList.toggle("fr-online", isOnline && !f.blocked);
        row.classList.toggle("fr-off", !isOnline || !!f.blocked);
        row.addEventListener("click", () => openFriendSheet(f, load));
        box.appendChild(row);
      });
      view.appendChild(box);
    };
    group("В сети", online, true);
    group("Не в сети", offline, false);
  }

  function drawRequests() {
    if (!data.incoming.length && !data.outgoing.length) {
      const box = el("div", "fr-empty");
      box.appendChild(el("div", "fr-empty-ic", "📭"));
      box.appendChild(el("b", "", "Запросов нет"));
      box.appendChild(el("p", "", "Здесь появятся запросы в друзья: ваши и те, что пришли вам."));
      view.appendChild(box);
      return;
    }
    if (data.incoming.length) {
      view.appendChild(el("div", "fr-group", "Хотят добавить вас"));
      const box = el("div", "hub-list fr-list");
      data.incoming.forEach((p) => {
        const actions = el("div", "fr-actions");
        actions.appendChild(
          actionButton("Принять", "fr-btn", async () => {
            await friendsApi.accept(p.requestId);
            announceFriendsChanged();
          })
        );
        actions.appendChild(
          actionButton("✕", "fr-btn fr-btn-ghost", async () => {
            await friendsApi.dropRequest(p.requestId);
            announceFriendsChanged();
          })
        );
        box.appendChild(personRow(p, sourceText(p), actions));
      });
      view.appendChild(box);
    }
    if (data.outgoing.length) {
      view.appendChild(el("div", "fr-group", "Вы отправили"));
      const box = el("div", "hub-list fr-list");
      data.outgoing.forEach((p) => {
        const actions = el("div", "fr-actions");
        actions.appendChild(
          actionButton("Отозвать", "fr-btn fr-btn-ghost", async () => {
            await friendsApi.dropRequest(p.requestId);
            announceFriendsChanged();
          })
        );
        box.appendChild(personRow(p, "ждёт ответа", actions));
      });
      view.appendChild(box);
    }
  }

  function draw() {
    if (!data) return;
    segFriends.textContent = `Друзья · ${data.friends.length}`;
    segRequests.textContent = `Запросы · ${data.incoming.length + data.outgoing.length}`;
    segFriends.setAttribute("aria-selected", String(tab === "friends"));
    segRequests.setAttribute("aria-selected", String(tab === "requests"));
    segRequests.classList.toggle("has-new", data.incoming.length > 0);
    // опрос принёс то же самое: список не пересобираем, аватарки не мигают
    const sig = [
      tab,
      data.friends.map((f) => ({ ...f, lastSeenAt: f.online ? 0 : lastSeenText(f.lastSeenAt, data.now) })),
      data.incoming,
      data.outgoing,
    ];
    if (sameSig(view, sig) && view.firstChild) return;
    view.innerHTML = "";
    if (tab === "friends") drawFriends();
    else drawRequests();
  }

  async function load() {
    try {
      data = await friendsApi.list();
      draw();
    } catch (e) {
      if (!data) {
        view.innerHTML = "";
        view.appendChild(el("p", "share3-note", "Не получилось загрузить друзей. Потяните вниз, чтобы обновить."));
      }
    }
  }

  // принятие/отказ меняют и список, и значок на вкладке
  window.addEventListener(FRIENDS_CHANGED, load);
  const timer = setInterval(() => {
    if (!body.isConnected) {
      clearInterval(timer);
      window.removeEventListener(FRIENDS_CHANGED, load);
      return;
    }
    if (!document.hidden) load();
  }, REFRESH_MS);

  const prompt = pushPrompt();
  if (prompt) pushSlot.appendChild(prompt);
  load();
}
