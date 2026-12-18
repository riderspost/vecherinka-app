import { api } from "./api.js";
import { isTestTab, sessionStore, testDeviceId } from "./devTools.js";

const PREFIX = "vecherinka:";

// Одна активная игра на игрока: какая из сохранённых на телефоне игр сейчас «его».
// Хранится рядом с токенами, на устройстве. Запись: { code, finishedAt?, viewed? }.
const ACTIVE_KEY = PREFIX + "active";

export function getActive() {
  try {
    return JSON.parse(sessionStore().getItem(ACTIVE_KEY)) || null;
  } catch (e) {
    return null;
  }
}

export function setActive(code, extra) {
  const upper = code.toUpperCase();
  const cur = getActive();
  const base = cur && cur.code === upper ? cur : { code: upper };
  sessionStore().setItem(ACTIVE_KEY, JSON.stringify({ ...base, ...(extra || {}) }));
}

export function clearActive() {
  sessionStore().removeItem(ACTIVE_KEY);
}

export function saveSession(code, session) {
  sessionStore().setItem(PREFIX + code.toUpperCase(), JSON.stringify(session));
  // вошли в игру или создали её: теперь она активная
  setActive(code, { finishedAt: null, viewed: false });
}

export function loadSession(code) {
  const raw = sessionStore().getItem(PREFIX + code.toUpperCase());
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (e) {
    return null;
  }
}

export function clearSession(code) {
  sessionStore().removeItem(PREFIX + code.toUpperCase());
  const cur = getActive();
  if (cur && cur.code === code.toUpperCase()) clearActive();
}

const DEVICE_ID_KEY = "vecherinka-device-id";

// A single identifier for this browser, independent of any one room —
// generated once and kept forever. The sentence game sends it along with
// create/join so the server can refuse a second join from a device that's
// already got a player in that room (its "у меня есть код" flow has no
// login to key uniqueness off otherwise). Same trust model as the room
// session tokens above: good enough to stop someone from casually joining
// twice from one browser, not a defense against someone deliberately
// clearing storage or switching browsers.
export function getDeviceId() {
  // a test tab pretends to be another device, so the server lets it in too
  if (isTestTab()) return testDeviceId();
  let id = localStorage.getItem(DEVICE_ID_KEY);
  if (!id) {
    id = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
    localStorage.setItem(DEVICE_ID_KEY, id);
  }
  return id;
}

// Visiting the home screen while logged in (saveSession on a normal
// create/join, or clicking a "вернуться" card for an account room, which
// fetches a token via /resume and caches it the same way) leaves that
// room's token sitting in localStorage same as any guest session would.
// Call this BEFORE logging out — while /api/my-rooms can still answer for
// this account — to scrub exactly those entries, so they don't resurface
// as "guest" sessions for whoever uses this browser next. Sessions that
// were never linked to this account are left alone.
export async function forgetAccountLinkedSessions() {
  try {
    const rooms = await api.myRooms();
    rooms.forEach((r) => clearSession(r.code));
  } catch (e) {
    // Worst case a stale entry lingers until it 404s on its own (the home
    // screen already drops those) or the next logout retries this.
  }
}
