import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";
import { shotsOf } from "../dashboard/frontend/src/services/match-shots.js";
import { shootersOf } from "../dashboard/frontend/src/services/match-tabs.js";

const { shotProfile } = tree({ "hooks/FootballContext.jsx": {} })("services/club-scout.js");
const home = { id: "home" }, away = { id: "away" };
const attempt = (period, teamId = home.id) => ({
  period, teamId, playerName: teamId, xg: 0.78, isGoal: true, situation: "penalty",
});
const played = [attempt("second_half"), attempt("ExtraTime", away.id)];
const shots = [...played, attempt("penalty_shootout"), attempt("penalty_shootout", away.id), attempt("Penalties"), attempt("penalties")];

test("the shot map and its shooters keep in-match penalties and omit every shoot-out spelling", () => {
  assert.deepEqual(shotsOf(shots, "all"), played);
  for (const team of [home, away]) {
    const [player] = shootersOf(shots, team.id);
    assert.deepEqual([player.shots, player.goals, player.xg], [1, 1, 0.78]);
  }
});

test("shoot-outs change neither side of the club shot profile", () => {
  const profile = (shots) => shotProfile([{ side: "home", opponent: away, match: { home, away, shots } }], home.id);
  assert.equal(profile(played).matches, 1);
  assert.deepEqual(profile(shots), profile(played));
  assert.equal(profile(shots.slice(2)).matches, 0);
});
