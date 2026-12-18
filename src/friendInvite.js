// Код приглашения из ссылки /i/<код>: помним его, пока человек регистрируется,
// и после входа один раз отдаём серверу. Сервер сам решает, подходит ли аккаунт
// (только свежий и ещё ничьё приглашение не использовавший).

import { friendsApi } from "./api.js";

const KEY = "plynger-invite";

export function rememberInvite(code) {
  try {
    localStorage.setItem(KEY, code);
  } catch (e) {
    // хранилище закрыто: запрос в друзья придётся добавить вручную
  }
}

export async function claimPendingInvite() {
  let code = null;
  try {
    code = localStorage.getItem(KEY);
  } catch (e) {
    return;
  }
  if (!code) return;
  try {
    await friendsApi.claimInvite(code);
    localStorage.removeItem(KEY);
  } catch (e) {
    // сети нет или не вошли: попробуем при следующем входе
  }
}
