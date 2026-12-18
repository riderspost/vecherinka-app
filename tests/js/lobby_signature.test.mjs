import test from "node:test";
import assert from "node:assert/strict";
import { lobbySignature } from "../../src/lobbySignature.js";

const mk = () => ({
  me: { id: 1, isHost: true, isDisplay: false },
  minPlayers: 4,
  canStart: false,
  room: { visibility: "code", deviceMode: "own" },
  players: [{ id: 1, name: "А", avatarType: "emoji", avatarValue: "🐱", online: true, isHost: true }],
});
const opts = { roomPath: "/r/ABCDE", gameTitle: "Панчер", showSteps: false };

test("same state gives same signature (lobby is not redrawn)", () => {
  assert.equal(lobbySignature(mk(), "ABCDE", opts), lobbySignature(mk(), "ABCDE", opts));
});

test("a new player, going offline or a new avatar change the signature", () => {
  const base = lobbySignature(mk(), "ABCDE", opts);
  const joined = mk();
  joined.players.push({ id: 2, name: "Б", online: true });
  assert.notEqual(lobbySignature(joined, "ABCDE", opts), base);
  const off = mk();
  off.players[0].online = false;
  assert.notEqual(lobbySignature(off, "ABCDE", opts), base);
  const av = mk();
  av.players[0].avatarValue = "🐶";
  assert.notEqual(lobbySignature(av, "ABCDE", opts), base);
});

test("start button state and notes change the signature", () => {
  const base = lobbySignature(mk(), "ABCDE", opts);
  const can = mk();
  can.canStart = true;
  assert.notEqual(lobbySignature(can, "ABCDE", opts), base);
  assert.notEqual(lobbySignature(mk(), "ABCDE", { ...opts, notes: ["x"] }), base);
});
