import assert from "node:assert/strict";
import test from "node:test";
import {
  buildCohorts,
  advancedMetric,
  rankMetric,
} from "../dashboard/frontend/src/services/scouting.js";
import { profilesOfLevel } from "../dashboard/frontend/src/services/player-cohort.js";

const stat = (sum) => ({ sum, count: 5, minutes: 450 });
const player = (id, sum) => ({
  id,
  role: { group: "D" },
  minutes: 450,
  matches: 5,
  stats: { goals: stat(sum) },
  ratios: {},
});

test("large distributions keep exact numeric order without a JS comparison per pair", () => {
  const players = Array.from({ length: 1024 }, (_, i) =>
    player(i, ((i * 43) % 97) / 7),
  );
  for (const p of players) {
    if (p.id % 3) p.stats.xg = stat((p.id * 17) % 19);
  }
  const expected = {};
  for (const key of ["goals", "xg"]) {
    expected[key] = players
      .filter((p) => p.stats[key])
      .map((p) => (90 * p.stats[key].sum) / 450)
      .sort((a, b) => a - b);
  }

  const sort = Array.prototype.sort;
  let comparisons = 0,
    cohorts;
  Array.prototype.sort = function (compare) {
    return sort.call(
      this,
      compare &&
        ((a, b) => {
          comparisons++;
          return compare(a, b);
        }),
    );
  };
  try {
    cohorts = buildCohorts(players);
  } finally {
    Array.prototype.sort = sort;
  }
  assert.deepEqual(cohorts.groups.get("D").distributions, expected);
  assert.equal(comparisons, 0);
});

test("stable signed zeros, eligibility and role membership survive large cohorts", () => {
  const sums = [0, -0, -5, 0, 5, -0];
  const players = Array.from({ length: 720 }, (_, i) =>
    player(i, sums[i % sums.length]),
  );
  const cohorts = buildCohorts([
    ...players,
    { ...player(720, 20), role: { group: "G" } },
    { ...player(721, 25), minutes: 449 },
    { ...player(722, 30), matches: 6 },
    { ...player(723, 35), minutes: 451 },
    player(724, Infinity),
    { ...player(725, 40), stats: {} },
  ]);
  const defenders = cohorts.groups.get("D");
  assert.deepEqual(
    defenders.distributions.goals,
    players.map((p) => p.stats.goals.sum / 5).sort((a, b) => a - b),
  );
  assert.equal(defenders.profiles.length, players.length + 4);
  assert.deepEqual(cohorts.groups.get("G").distributions.goals, [4]);
  const rank = rankMetric(players[0], "goals", cohorts);
  assert.equal(rank.peers, players.length);
  assert.equal(rank.median, 0);
  assert.equal(rank.percentile, 50);
});

test("axis ranks count strict wins in each direction and preserve ties", () => {
  const players = Array.from({ length: 256 }, (_, i) => ({
    ...player(i, i % 9),
    stats: { goals: stat(i % 9), fouls: stat(i % 9) },
  }));
  const cohorts = buildCohorts(players);
  for (const n of [-1, 0, 0.5, 1, 4, 8, 10]) {
    const target = { ...player(500, n), stats: { goals: stat(n), fouls: stat(n) } };
    for (const key of ["goals", "fouls"]) {
      const expected = players.filter((p) => key === "goals"
        ? p.stats[key].sum > n : p.stats[key].sum < n).length + 1;
      assert.equal(advancedMetric(target, key, cohorts).rank, expected);
    }
  }
});

test("an already filtered group keeps its identity until a club actually drops out", () => {
  const subject = player("target", 2);
  const local = { ...player("local", 4), teamIds: ["away", "here"] };
  const away = { ...player("away", 6), teamIds: ["away"] };
  const peers = { ids: new Set(["here"]) };
  const selected = Object.freeze([subject, local]);
  const all = Object.freeze([...selected, away]);
  assert.equal(profilesOfLevel(all, null, subject.id), all);
  assert.deepEqual(profilesOfLevel(all, peers, subject.id), selected);
  assert.deepEqual(profilesOfLevel(all, peers, away.id), [local, away]);
  assert.equal(profilesOfLevel(selected, peers, subject.id), selected);
});
