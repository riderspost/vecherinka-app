import test from "node:test";
import assert from "node:assert/strict";
import { sameSig, forgetSig } from "../../src/renderGuard.js";

test("первый вызов рисует, такой же повторный пропускает", () => {
  const host = {};
  assert.equal(sameSig(host, [1, "а"]), false);
  assert.equal(sameSig(host, [1, "а"]), true);
});

test("изменение данных снова даёт перерисовку", () => {
  const host = {};
  sameSig(host, { n: 1 });
  assert.equal(sameSig(host, { n: 2 }), false);
  assert.equal(sameSig(host, { n: 2 }), true);
});

test("контейнеры независимы, forgetSig сбрасывает", () => {
  const a = {}, b = {};
  sameSig(a, "x");
  assert.equal(sameSig(b, "x"), false);
  forgetSig(a);
  assert.equal(sameSig(a, "x"), false);
});
