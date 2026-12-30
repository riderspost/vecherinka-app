import test from "node:test";
import assert from "node:assert/strict";
import { interludeKind } from "../../src/pages/reverse/interludes.js";

const at = (round, phase, status = "playing") => ({ status, round, phase });

test("игра началась из лобби: отбивка перед записью исходника", () => {
  assert.equal(interludeKind(at(0, null, "lobby"), at(1, "recording_original")), "start");
});

test("новый раунд после раскрытия: отбивка перед записью", () => {
  assert.equal(interludeKind(at(1, "reveal"), at(2, "recording_original")), "start");
});

test("исходник записан: волна переворачивается", () => {
  assert.equal(interludeKind(at(1, "recording_original"), at(1, "recording_imitation")), "flip");
});

test("ответ записан: склейка плёнки (оба режима)", () => {
  assert.equal(interludeKind(at(1, "recording_imitation"), at(1, "guessing")), "glue");
  assert.equal(interludeKind(at(1, "recording_imitation"), at(1, "recording_guess")), "glue");
});

test("после голосования и после отгадывания: итог", () => {
  assert.equal(interludeKind(at(1, "voting"), at(1, "reveal")), "result");
  assert.equal(interludeKind(at(1, "guessing"), at(1, "reveal")), "result");
});

test("без предыдущего состояния и без смены этапа отбивок нет", () => {
  assert.equal(interludeKind(null, at(1, "reveal")), null);
  assert.equal(interludeKind(at(1, "voting"), at(1, "voting")), null);
  assert.equal(interludeKind(at(1, "recording_guess"), at(1, "voting")), "vote");
});
