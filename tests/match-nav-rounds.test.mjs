// The round picker's 34 rounds (FAILURE_MODES § 73): the provider names the round of played matches only, so the
// season's matches to come had no round and the picker showed 11 rounds of 34. A league's rounds to come are read from
// the dates: an unfinished round takes the next match of the two clubs it lacks, then the matches left, by kick-off,
// make rounds of half the clubs, each club once. Whatever does not fit stays out, as before: never a match in a wrong
// round, never a match lost from the rounds shown.
import test from "node:test";
import assert from "node:assert/strict";
import { navMatch, navRounds, navWindow } from "../dashboard/frontend/src/services/match-nav.js";

const TEAMS = Array.from({ length: 18 }, (_, i) => ({ id: `t_${String(i + 1).padStart(6, "0")}`, name: `Club ${i + 1}` }));
const DAY = 86400000;
const START = Date.parse("2026-08-14T19:00:00Z");

/** A round robin (circle method), one round per week. */
function season(clubs = 18, legs = 2) {
  const ids = TEAMS.slice(0, clubs).map((_, i) => i), rounds = [];
  let ring = ids.slice(1);
  for (let r = 0; r < clubs - 1; r++) {
    const order = [0, ...ring], pairs = [];
    for (let i = 0; i < clubs / 2; i++) pairs.push(r % 2 ? [order[clubs - 1 - i], order[i]] : [order[i], order[clubs - 1 - i]]);
    rounds.push(pairs);
    ring = [ring.at(-1), ...ring.slice(0, -1)];
  }
  const all = Array.from({ length: legs }, (_, leg) =>
    leg % 2 ? rounds.map((pairs) => pairs.map(([h, a]) => [a, h])) : rounds,
  ).flat();
  return all.flatMap((pairs, r) => pairs.map(([h, a], i) => ({ round: r + 1, h, a, t: START + r * 7 * DAY + Math.floor(i / 3) * DAY + (i % 3) * 7200000 })));
}

/** Only matches in the first eleven rounds have been played and named. */
function rows({ edit = (x) => x } = {}) {
  return edit(season()).map((m, i) => {
    const done = m.round <= 11;
    return {
      id: `m_${String(i).padStart(6, "0")}`, time_utc: new Date(m.t).toISOString(), status: done ? "finished" : "not_started",
      round_name: done ? String(m.round) : null, has_playoff: false, home_team: TEAMS[m.h], away_team: TEAMS[m.a],
      score_home: done ? 1 : null, score_away: done ? 0 : null, _round: m.round,
    };
  });
}
const nav = (list) => ({ matches: list.map(navMatch), rounds: Object.fromEntries(list.filter((r) => r.round_name).map((r) => [r.id, { name: r.round_name, playoff: false }])) });
const truth = (list) => Object.fromEntries(list.map((r) => [r.id, String(r._round)]));

test("the strip crosses round boundaries but the live list includes the whole season", () => {
  const all = rows().slice(0, 18).map(navMatch);
  const groups = [{ matches: all.slice(0, 9) }, { matches: all.slice(9) }];
  const { current, tiles, position, allMatches } = navWindow(groups, all[9].id);
  assert.equal(current, all[9]);
  assert.deepEqual(allMatches, all);
  assert.equal(position.group, groups[1]);
  assert.equal(position.previous, all[8]);
  assert.equal(position.next, all[10]);
  assert.deepEqual(tiles.map(item => item.match), all.slice(3, 16));
  assert.equal(tiles[0].group, groups[0]);
  assert.equal(tiles.at(-1).group, groups[1]);
  const one = navWindow([{ matches: [all[0]] }], all[0].id);
  assert.equal(one.current, all[0]);
  assert.equal(one.position, null);
  assert.equal(one.tiles.length, 1);
  assert.deepEqual(navWindow(groups, "absent").tiles, []);
});
const placed = (groups) => Object.fromEntries(groups.flatMap((g) => g.matches.map((m) => [m.id, g.name])));
const clubs = (g) => new Set(g.matches.flatMap((m) => [m.home.id, m.away.id]));

test("R46 matches that do not make a round stay out: no round is made up, none of the named rounds loses a match", () => {
  // Round 20's first match moved into the middle of round 19: from there on the dates no longer give rounds of each club once.
  const list = rows({ edit: (all) => { all.find((m) => m.round === 20).t = START + 18 * 7 * DAY + DAY + 3600000; return all; } });
  const groups = navRounds(nav(list));
  const where = placed(groups), real = truth(list);
  for (const [id, name] of Object.entries(where)) assert.equal(name, real[id], `${id} placed in round ${name}`);
  for (const g of groups) assert.equal(clubs(g).size, 18, g.label);
  assert.ok(groups.length >= 18 && groups.length < 34, `${groups.length} rounds`);
  for (let r = 1; r <= 11; r++) assert.equal(groups[r - 1].matches.length, 9);
});

test("R46 a cup's rounds are left as they are", () => {
  const cup = [
    { id: "c1", time_utc: "2026-02-01T20:00:00Z", status: "finished", round_name: "1/8", home_team: TEAMS[0], away_team: TEAMS[1], score_home: 1, score_away: 0 },
    { id: "c2", time_utc: "2026-02-02T20:00:00Z", status: "finished", round_name: "1/8", home_team: TEAMS[2], away_team: TEAMS[3], score_home: 1, score_away: 0 },
    { id: "c3", time_utc: "2026-03-01T20:00:00Z", status: "not_started", round_name: null, home_team: TEAMS[0], away_team: TEAMS[2] },
  ];
  const groups = navRounds(nav(cup));
  assert.deepEqual(groups.map((g) => [g.name, g.matches.map((m) => m.id)]), [["1/8", ["c1", "c2"]]]);
});

test("R46 R48 a postponed fixture, one midnight kick-off and an untimed round all keep their places", () => {
  const base = rows();
  // One of round 5's fixtures is postponed until the Tuesday after round 12.
  const late = base.find((r) => r._round === 5);
  Object.assign(late, {
    time_utc: new Date(START + (11 * 7 + 4) * DAY).toISOString(),
    status: "not_started", round_name: null, score_home: null, score_away: null,
  });
  const day30 = base.find((r) => r._round === 30).time_utc.slice(0, 10);
  const list = base.map((r) => (r._round === 30 ? { ...r, time_utc: `${day30}T00:00:00Z`, date: day30 } : r));
  const real = list.find((r) => r._round === 29);
  real.time_utc = `${real.time_utc.slice(0, 10)}T00:00:00Z`;
  const groups = navRounds(nav(list));
  assert.deepEqual(groups.map((g) => g.name), Array.from({ length: 34 }, (_, i) => String(i + 1)));
  assert.deepEqual(placed(groups), truth(list), "every match in its own round, including the postponed one");
  assert.equal(groups[11].label, "12ᵉ journée");
  assert.ok(groups.slice(11).every((g) => g.inferred));
  const r30 = groups[29], r29 = groups[28];
  assert.equal(r30.matches.length, 9);
  assert.ok(r30.matches.every((m) => m.timeUtc === null && m.date === day30));
  assert.ok(r29.matches.some((m) => m.timeUtc === real.time_utc));
});

function thirdLeg(missing, advance = false) {
  const list = rows({ edit: () => season(12, 3) }).filter(({ _round }) => _round <= 25 && _round !== missing);
  const last = list.filter(m => m._round === 25);
  for (const m of list) {
    if (m._round < 25 || last.indexOf(m) < 4) m.round_name = String(m._round);
    if (advance && m._round === 25) m.time_utc = new Date(START + (22 * 7 + 1) * DAY).toISOString();
  }
  return list;
}

for (const missing of [23, 24]) {
  test("a missing third-leg round " + missing + " must not block completing a later named matchday", () => {
    const list = thirdLeg(missing);
    assert.deepEqual(placed(navRounds(nav(list))), truth(list));
  });
}

test("the unnamed halves of two weekly third-leg rounds do not form a missing round together", () => {
  const list = rows({ edit: () => season(12, 3) }).filter(({ _round }) => _round <= 26 && _round !== 24);
  for (const [i, m] of list.entries()) {
    if (m._round < 25 || i % 6 < 3) m.round_name = String(m._round);
  }
  assert.deepEqual(placed(navRounds(nav(list))), truth(list));
});

test("a third leg does not invent a missing whole round or complete an implausibly early one", () => {
  const list = thirdLeg(24, true);
  const known = list.filter(m => m.round_name);
  assert.deepEqual(placed(navRounds(nav(list))), truth(known));
  const unnamed = thirdLeg(24);
  for (const m of unnamed) if (m._round === 25) m.round_name = null;
  assert.deepEqual(placed(navRounds(nav(unnamed))), truth(unnamed.filter(m => m.round_name)));
});
