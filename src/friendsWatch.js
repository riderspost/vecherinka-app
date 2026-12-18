// Пока открыт главный экран: раз в ~45 секунд спрашиваем у сервера, есть ли запросы в друзья.
// От ответа зависят красная цифра на вкладке «Друзья» и плашка «Олег хочет добавить вас в друзья».
// Один лёгкий запрос по индексу; сам запрос ещё и отмечает человека «в сети».

import { friendsApi } from "./api.js";
import { navigate } from "./router.js";
import { createAvatarElement } from "./avatarPicker.js";
import { sameSig } from "./renderGuard.js";

const POLL_MS = 45000;
export const FRIENDS_CHANGED = "plynger:friends-changed";

export function announceFriendsChanged() {
  window.dispatchEvent(new Event(FRIENDS_CHANGED));
}

// root — корень экрана (когда его убирают со страницы, опрос сам останавливается),
// badge — кружок на вкладке, bannerSlot — место для плашки (null: плашку не показываем).
export function mountFriendsWatch({ root, badge, bannerSlot }) {
  let timer = null;
  let stopped = false;

  function drawBadge(count) {
    if (!badge) return;
    badge.textContent = count > 9 ? "9+" : String(count);
    badge.hidden = count === 0;
  }

  function drawBanner(summary) {
    if (!bannerSlot) return;
    // та же плашка: не пересобираем, аватарка не мигает
    const f0 = summary.first || {};
    const sig = [summary.incoming, f0.requestId, f0.name, f0.avatarType, f0.avatarValue];
    if (sameSig(bannerSlot, sig) && (bannerSlot.firstChild || !summary.incoming)) return;
    bannerSlot.innerHTML = "";
    if (!summary.incoming || !summary.first) return;
    const first = summary.first;
    const more = summary.incoming - 1;
    const banner = document.createElement("div");
    banner.className = "fr-banner";
    const av = document.createElement("span");
    av.className = "fr-banner-av";
    av.appendChild(createAvatarElement({ avatarType: first.avatarType, avatarValue: first.avatarValue, name: first.name }));
    const text = document.createElement("button");
    text.type = "button";
    text.className = "fr-banner-text";
    const title = document.createElement("b");
    title.textContent = `${first.name} хочет добавить вас в друзья`;
    text.appendChild(title);
    if (more > 0) {
      const small = document.createElement("small");
      small.textContent = `и ещё ${more}`;
      text.appendChild(small);
    }
    text.addEventListener("click", () => navigate("/friends?tab=requests"));
    const accept = document.createElement("button");
    accept.type = "button";
    accept.className = "fr-banner-go";
    accept.textContent = "Принять";
    accept.addEventListener("click", async () => {
      accept.disabled = true;
      try {
        await friendsApi.accept(first.requestId);
      } catch (e) {
        // запрос уже отозвали: просто обновим плашку
      }
      announceFriendsChanged();
    });
    banner.append(av, text, accept);
    bannerSlot.appendChild(banner);
  }

  async function poll() {
    if (stopped) return;
    if (!root.isConnected) {
      stop();
      return;
    }
    if (document.hidden) return;
    try {
      const summary = await friendsApi.summary();
      if (stopped) return;
      if (!summary.authenticated) {
        drawBadge(0);
        drawBanner({ incoming: 0 });
        return;
      }
      drawBadge(summary.incoming);
      drawBanner(summary);
    } catch (e) {
      // сети нет: попробуем в следующий раз
    }
  }

  function stop() {
    stopped = true;
    clearInterval(timer);
    window.removeEventListener(FRIENDS_CHANGED, poll);
    document.removeEventListener("visibilitychange", poll);
  }

  window.addEventListener(FRIENDS_CHANGED, poll);
  document.addEventListener("visibilitychange", poll);
  timer = setInterval(poll, POLL_MS);
  poll();
  return stop;
}
