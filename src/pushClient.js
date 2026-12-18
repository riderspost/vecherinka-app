// Пуш-уведомления (Web Push): работают в установленном приложении и только если человек разрешил.
// На iPhone пуши доступны только после «Добавить на экран Домой», в обычной вкладке Safari их нет.

import { pushApi } from "./api.js";

export function pushSupported() {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

// 'unsupported' | 'denied' | 'default' (ещё не спрашивали) | 'granted'
export function pushPermission() {
  if (!pushSupported()) return "unsupported";
  return Notification.permission;
}

function keyToBytes(base64url) {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function subscribeAndSend() {
  const info = await pushApi.key();
  if (!info.enabled) return false;
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyToBytes(info.key) });
  }
  await pushApi.subscribe(sub.toJSON());
  return true;
}

// Вызывать по нажатию кнопки: спрашивает разрешение и подписывает это устройство.
export async function enablePush() {
  if (!pushSupported()) return "unsupported";
  const result = await Notification.requestPermission();
  if (result !== "granted") return result;
  try {
    await subscribeAndSend();
  } catch (e) {
    return "error";
  }
  return "granted";
}

// Разрешение уже есть: тихо привязываем устройство к тому, кто вошёл сейчас
// (после смены аккаунта на этом телефоне пуши должны идти новому).
export function syncPush() {
  if (pushPermission() !== "granted") return;
  subscribeAndSend().catch(() => {});
}

// При выходе из аккаунта устройство больше не должно получать его пуши.
export async function forgetPush() {
  if (!pushSupported()) return;
  try {
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (!sub) return;
    await pushApi.unsubscribe(sub.endpoint).catch(() => {});
    await sub.unsubscribe();
  } catch (e) {
    // не вышло: подписка отвалится сама, когда сервис пуша её отзовёт
  }
}
