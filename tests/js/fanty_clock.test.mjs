import test from "node:test";
import assert from "node:assert/strict";
import { clockAdjustedStartedAt, resetClockCache } from "../../src/fantyClock.js";

// Состояние пришло в момент T0 (по часам телефона), потом экран перерисовали
// этим же старым состоянием через 20 секунд: начало выступления не должно уехать.
test("a redraw with the same old state does not shift the start (timer must not restart)", () => {
  resetClockCache();
  const T0 = 1_000_000_000_000;
  const fanty = {
    performanceStartedAt: new Date(T0 - 30_000).toISOString(),
    serverNow: new Date(T0).toISOString(),
    timerSeconds: 30,
  };
  const first = clockAdjustedStartedAt(fanty, T0);
  const later = clockAdjustedStartedAt(fanty, T0 + 20_000);
  assert.equal(later, first);
  // таймер на 30 с, прошло 30+20 с: осталось меньше нуля, «Стоп», а не новый отсчёт
  assert.ok(first + 30_000 - (T0 + 20_000) < 0);
});

test("a fresh server answer recalculates the clock difference", () => {
  resetClockCache();
  const T0 = 1_000_000_000_000;
  const mk = (now) => ({
    performanceStartedAt: new Date(T0).toISOString(),
    serverNow: new Date(now).toISOString(),
  });
  // часы телефона отстают на 5 с
  assert.equal(clockAdjustedStartedAt(mk(T0 + 10_000), T0 + 5_000), T0 - 5_000);
  assert.equal(clockAdjustedStartedAt(mk(T0 + 12_000), T0 + 7_000), T0 - 5_000);
});

test("no serverNow: plain start time", () => {
  resetClockCache();
  const T0 = 1_000_000_000_000;
  assert.equal(clockAdjustedStartedAt({ performanceStartedAt: new Date(T0).toISOString() }, T0 + 99), T0);
});
