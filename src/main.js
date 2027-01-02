import { parseRoute } from "./router.js";
import { renderHub } from "./pages/hub/index.js";
import { renderHome } from "./pages/home.js";
import { mountRoomPage } from "./pages/room.js";
import { renderFantyHome } from "./pages/fanty/home.js";
import { mountFantyRoomPage } from "./pages/fanty/room.js";
import { renderAccountPage } from "./pages/account.js";
import { renderContactPage } from "./pages/contact.js";
import { renderProfilePage } from "./pages/profile.js";
import { renderReverseHome } from "./pages/reverse/home.js";
import { mountReverseRoomPage } from "./pages/reverse/room.js";
import { renderCoinsPage } from "./pages/coins.js";
import { renderTermsPage } from "./pages/terms.js";
import { renderHatHome } from "./pages/hat/home.js";
import { mountHatRoomPage } from "./pages/hat/room.js";
import { mountHatTv } from "./pages/hat/tv.js";
import { mountReverseTv } from "./pages/reverse/tv.js";
import { mountMirageTv } from "./pages/mirage/tv.js";
import { renderMirageHome } from "./pages/mirage/home.js";
import { mountMirageRoomPage } from "./pages/mirage/room.js";
import { renderInvitePage } from "./pages/friends/invitePage.js";
import "./pwaInstall.js";
import { authApi } from "./api.js";
import { loadSession } from "./storage.js";
import { confirmJoinOther, noteEnteredRoom, noteLeftRoom } from "./activeGame.js";

if ("serviceWorker" in navigator) {
  // Открытая вкладка держит старый JS в памяти, пока её не перезагрузят: после деплоя игрок
  // видел старые экраны. Новая версия сервис-воркера → один раз перезагружаем страницу
  // (не трогаем, если человек сейчас печатает). Состояние игры хранится на сервере.
  const hadController = !!navigator.serviceWorker.controller;
  let reloading = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (!hadController || reloading) return;
    const tag = document.activeElement && document.activeElement.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA") {
      document.addEventListener("focusout", () => location.reload(), { once: true });
    } else {
      reloading = true;
      location.reload();
    }
  });
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").then((reg) => {
      // вернулись в приложение — сразу ищем свежую версию, не ждём браузер
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible") reg.update().catch(() => {});
      });
    }).catch(() => {});
  });
}

// Тап по пушу в уже открытом приложении: сервис-воркер просит открыть нужный экран.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data && event.data.type === "plynger:navigate" && typeof event.data.url === "string" && event.data.url.startsWith("/")) {
      window.history.pushState({}, "", event.data.url);
      window.dispatchEvent(new Event("vecherinka:navigate"));
    }
  });
}

const app = document.getElementById("app");

// Экраны игроков одной игры (не экраны-табло): по ним понимаем, в какой игре человек сейчас.
const PLAYER_ROOM_ROUTES = ["room", "fantyRoom", "reverseRoom", "mirageRoom", "hatRoom"];

let enteredRoom = null; // код игры, на экране которой человек был последним
let renderSeq = 0;

// Пока человек в одной игре, вход в другую (по коду или по ссылке) идёт через шторку «Войти в другую игру?».
async function mayShow(route) {
  if (!PLAYER_ROOM_ROUTES.includes(route.name)) return true;
  if (loadSession(route.code)) return true; // это его игра
  return confirmJoinOther(route.code);
}

async function renderCurrentRoute() {
  const seq = ++renderSeq;
  const route = parseRoute(window.location.pathname);
  if (enteredRoom && !(PLAYER_ROOM_ROUTES.includes(route.name) && route.code === enteredRoom)) {
    noteLeftRoom(enteredRoom);
    enteredRoom = null;
  }
  const ok = await mayShow(route);
  if (seq !== renderSeq) return; // человек уже ушёл дальше
  if (!ok) return; // остался в текущей игре: шторка сама вернула его туда
  if (PLAYER_ROOM_ROUTES.includes(route.name)) {
    enteredRoom = route.code;
    noteEnteredRoom(route.code);
  }
  drawRoute(route);
}

function drawRoute(route) {
  if (route.name === "gamePicker") {
    renderHub(app, "games");
  } else if (route.name === "rooms") {
    // вкладки «Комнаты» больше нет: старую ссылку ведём на главную
    window.history.replaceState({}, "", "/");
    renderHub(app, "games");
  } else if (route.name === "online") {
    renderHub(app, "online");
  } else if (route.name === "privacy") {
    renderHub(app, "privacy");
  } else if (route.name === "friends") {
    renderHub(app, "friends");
  } else if (route.name === "invite") {
    renderInvitePage(app, route.code);
  } else if (route.name === "ideas") {
    renderHub(app, "ideas");
  } else if (route.name === "settings") {
    renderHub(app, "settings");
  } else if (route.name === "sentenceHome") {
    renderHome(app);
  } else if (route.name === "room") {
    mountRoomPage(app, route.code, { asDisplay: false });
  } else if (route.name === "display") {
    mountRoomPage(app, route.code, { asDisplay: true });
  } else if (route.name === "fantyHome") {
    renderFantyHome(app);
  } else if (route.name === "fantyRoom") {
    mountFantyRoomPage(app, route.code, { asDisplay: false });
  } else if (route.name === "fantyDisplay") {
    mountFantyRoomPage(app, route.code, { asDisplay: true });
  } else if (route.name === "fantySubmit") {
    renderHub(app, "ideas");
  } else if (route.name === "reverseHome") {
    renderReverseHome(app);
  } else if (route.name === "mirageHome") {
    renderMirageHome(app);
  } else if (route.name === "mirageRoom") {
    mountMirageRoomPage(app, route.code);
  } else if (route.name === "hatDisplay") {
    mountHatTv(app, route.code);
  } else if (route.name === "reverseDisplay") {
    mountReverseTv(app, route.code);
  } else if (route.name === "mirageDisplay") {
    mountMirageTv(app, route.code);
  } else if (route.name === "hatHome") {
    renderHatHome(app);
  } else if (route.name === "hatRoom") {
    mountHatRoomPage(app, route.code);
  } else if (route.name === "reverseRoom") {
    mountReverseRoomPage(app, route.code);
  } else if (route.name === "account") {
    renderAccountPage(app);
  } else if (route.name === "profileEdit") {
    renderProfilePage(app);
  } else if (route.name === "coins") {
    renderCoinsPage(app);
  } else if (route.name === "terms") {
    renderTermsPage(app);
  } else if (route.name === "contact") {
    renderContactPage(app);
  }
}

window.addEventListener("popstate", renderCurrentRoute);
window.addEventListener("vecherinka:navigate", renderCurrentRoute);

// The first screen waits a moment for the session, so that the testing aids
// are known to be on or off right from the start.
authApi
  .session()
  .catch(() => {})
  .then(renderCurrentRoute);
