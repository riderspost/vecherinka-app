// Когда началось выступление, по часам этого телефона.
// Разница часов телефона и сервера считается один раз для каждого ответа
// сервера (serverNow) и запоминается. Иначе при перерисовке экрана старым
// состоянием (например, когда запись закончилась и сохраняется) разница
// «растёт» вместе со временем, старт сдвигается вперёд и таймер идёт заново.
let cachedServerNow = null;
let cachedSkew = 0;

export function clockAdjustedStartedAt(fanty, now = Date.now()) {
  const startedAt = new Date(fanty.performanceStartedAt).getTime();
  if (!fanty.serverNow) return startedAt;
  if (cachedServerNow !== fanty.serverNow) {
    cachedServerNow = fanty.serverNow;
    cachedSkew = new Date(fanty.serverNow).getTime() - now;
  }
  return startedAt - cachedSkew;
}

export function resetClockCache() {
  cachedServerNow = null;
  cachedSkew = 0;
}
