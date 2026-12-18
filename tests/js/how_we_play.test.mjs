import test from "node:test";
import assert from "node:assert/strict";
import { ACCESS, defaultChoice, resolveVisibility, isLocked } from "../../src/howWeLogic.js";

test("card order: invitation, friends, everyone", () => {
  assert.deepEqual(ACCESS.map((o) => o.value), ["code", "friends", "open"]);
  assert.equal(ACCESS[0].icon, "🎟");
  assert.equal(ACCESS[0].needsAccount, false);
});

test("from Games: sit together by default", () => {
  assert.deepEqual(defaultChoice({ fromOnline: false, authenticated: true }), { together: true, access: "code" });
});

test("from Online: apart and open; guest gets invitation only", () => {
  assert.deepEqual(defaultChoice({ fromOnline: true, authenticated: true }), { together: false, access: "open" });
  assert.deepEqual(defaultChoice({ fromOnline: true, authenticated: false }), { together: false, access: "code" });
});

test("sitting together is always by code", () => {
  assert.equal(resolveVisibility({ together: true, access: "open", authenticated: true }), "code");
});

test("apart: chosen access goes to the server for a logged-in player", () => {
  for (const a of ["code", "friends", "open"]) {
    assert.equal(resolveVisibility({ together: false, access: a, authenticated: true }), a);
  }
  assert.equal(resolveVisibility({ together: false, access: "bogus", authenticated: true }), "code");
});

test("a guest can never get friends/open", () => {
  assert.equal(resolveVisibility({ together: false, access: "open", authenticated: false }), "code");
  assert.equal(isLocked(ACCESS[1], false), true);
  assert.equal(isLocked(ACCESS[2], false), true);
  assert.equal(isLocked(ACCESS[0], false), false);
  assert.equal(isLocked(ACCESS[2], true), false);
});
