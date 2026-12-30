// Плашка «Анатолий зовёт в Панчер» на главном экране: видна, пока приложение открыто
// (если закрыто, приходит пуш). Вход идёт по обычному правилу «одна активная игра».

import { friendsGameApi } from "./api.js";
import { gameById, playersWord } from "./games.js";
import { navigate } from "./router.js";
import { createAvatarElement } from "./avatarPicker.js";
import { showInviteToast } from "./friendBadges.js";
import { sameSig, forgetSig } from "./renderGuard.js";

const POLL_MS = 10000;


let timer = null;

export function mountInviteBanner(parent, beforeEl, session) {
  clearInterval(timer);
  if (!session || !session.authenticated) return null;
  const box = document.createElement("div");
  box.className = "invite-banner";
  box.hidden = true;
  parent.insertBefore(box, beforeEl || null);
  let hiddenIds = new Set();

  function draw(invites) {
    const inv = invites.find((i) => !hiddenIds.has(i.id));
    if (!inv) {
      forgetSig(box);
      box.hidden = true;
      return;
    }
    const game = gameById(inv.gameType);
    // та же плашка, что и в прошлый раз: не пересобираем (аватарка не мигает)
    if (sameSig(box, [inv.id, inv.gameType, inv.code, inv.fromName, inv.fromAvatarType, inv.fromAvatarValue, inv.playerCount, "v2"]) && box.firstChild) {
      box.hidden = false;
      return;
    }
    box.innerHTML = "";
    const av = document.createElement("span");
    av.className = "ib-av";
    av.appendChild(
      createAvatarElement({ avatarType: inv.fromAvatarType || "emoji", avatarValue: inv.fromAvatarValue || "🙂", name: inv.fromName })
    );
    const text = document.createElement("span");
    text.className = "ib-text";
    const b = document.createElement("b");
    b.textContent = `${inv.fromName} зовёт в ${game.title}`;
    const small = document.createElement("small");
    small.textContent = `Уже ${playersWord(inv.playerCount)}`;
    text.appendChild(b);
    text.appendChild(small);
    const go = document.createElement("button");
    go.type = "button";
    go.className = "ib-go";
    go.textContent = "Войти";
    go.addEventListener("click", () => navigate(game.roomPath(inv.code)));
    // «Отказаться»: хост увидит отказ и больше не сможет позвать в эту игру
    const no = document.createElement("button");
    no.type = "button";
    no.className = "ib-no";
    no.textContent = "Отказаться";
    no.addEventListener("click", () => {
      hiddenIds.add(inv.id);
      friendsGameApi.decline(inv.id).catch(() => {});
      showInviteToast(`Вы отказались от приглашения: ${inv.fromName}`);
      draw(invites);
    });
    const btns = document.createElement("div");
    btns.className = "ib-btns";
    btns.append(no, go);
    box.append(av, text, btns);
    box.hidden = false;
  }

  async function refresh() {
    if (!box.isConnected) {
      clearInterval(timer);
      return;
    }
    if (document.hidden) return; // вкладка не на виду: не нагружаем сервер
    try {
      draw((await friendsGameApi.invites()).invites);
    } catch (e) {
      // сеть моргнула: оставляем как было
    }
  }
  refresh();
  timer = setInterval(refresh, POLL_MS);
  return box;
}
