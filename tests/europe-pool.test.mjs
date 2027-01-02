// The European pool of the club and player profiles: summed up by the API
// (/api/clubs/europe/summary), level = power-ranking Elo.
import test from "node:test";
import assert from "node:assert/strict";
import { buildEuropePoolFromSummary, summarizeEuropeMatches } from "../dashboard/shared/europe-pool.js";
import { clubScout, playedMatches } from "./support/club-scout.mjs";

/** The pool as the club page reads it: the API's summary, then the site's cohorts. */
const poolOf = (head, matches) => buildEuropePoolFromSummary(summarizeEuropeMatches({ ...head, matches }));

/** club-scout.js with its real helpers; React, the football context and the fetch helpers stubbed. */
function loadClubScout() {
  return clubScout({
    "./public-api-fetch.js": { publicApiFetch: async (url) => assert.fail(`no read expected: ${url}`) },
  });
}

const LIGUE_1 = { id: "l_3FJFUl", name: "Ligue 1", country: "FRA" };
const club = (id, level, coefficient = null) => ({
  id, name: id, imageUrl: null, country: "FRA", leagueId: LIGUE_1.id, uefaCoefficient: coefficient, level, levelRank: null,
});
const POOL = {
  season: "2025/2026",
  generation: "7",
  builtAt: "2026-05-20T03:00:00.000Z",
  level: { kind: "elo", label: "Elo du classement de puissance", scope: "clubs" },
  leagues: [LIGUE_1],
  uefa: [{ id: "l_0bfbkO", name: "Champions League", country: "UEFA" }],
  clubs: [club("t_aaaaa1", 1640, 60), club("t_aaaaa2", 1500), club("t_aaaaa3", 1380)],
  // Every club ranked in the season: the pool's and a club outside it.
  levels: { t_aaaaa1: 1640, t_aaaaa2: 1500, t_aaaaa3: 1380, t_outsid: 1520 },
};
const MATCHES = playedMatches(LIGUE_1.id, "l_0bfbkO", Array(4).fill([1.4, 0.8]));

test("a club's level is its Elo, for pool clubs and the others", () => {
  const scout = loadClubScout();
  const pool = poolOf(POOL, MATCHES);
  assert.deepEqual(
    ["t_aaaaa1", "t_aaaaa2", "t_aaaaa3"].map((id) => pool.strength.get(id).score),
    [1640, 1500, 1380],
  );
  assert.deepEqual(pool.clubs.map((c) => [c.id, c.strength]).sort(), [["t_aaaaa1", 1640], ["t_aaaaa2", 1500], ["t_aaaaa3", 1380]]);
  assert.equal(pool.strength.get("t_aaaaa1").coefficient, 60);
  // A club outside the pool has comparable-level peers through its own Elo.
  const peers = scout.levelPeerClubs(pool, "t_outsid");
  assert.deepEqual([...peers.ids].sort(), ["t_aaaaa1", "t_aaaaa2", "t_aaaaa3", "t_outsid"]);
  assert.equal(peers.clubs[0].id, "t_aaaaa2"); // 1500 is the closest to 1520
  // No hand-set calibration with an Elo pool: a club without Elo has no level.
  assert.equal(scout.clubStrength({ id: "t_unknwn", league: LIGUE_1, self: { values: { xg: 2, xga: 0 } } }, pool), null);
  assert.equal(scout.levelPeerClubs(pool, "t_unknwn"), null);
});

test("a women's club is compared among the women's clubs, never with the pool's", () => {
  const scout = loadClubScout();
  const women = ["t_women1", "t_women2", "t_women3"];
  const head = { ...POOL, women, levels: { ...POOL.levels, t_women1: 1790, t_women2: 1510, t_women3: 1700 } };
  for (const pool of [
    scout.buildEuropeLevels(head),
    poolOf(head, MATCHES),
  ]) {
    assert.deepEqual(women.map((id) => scout.isWomensClub(pool, id)), [true, true, true]);
    const peers = scout.levelPeerClubs(pool, "t_women1");
    assert.deepEqual([[...peers.ids], peers.clubs.map((c) => c.strength)], [["t_women1", "t_women3", "t_women2"], [1700, 1510]]);
    // The men's clubs, in the pool or not, never meet them either.
    assert.equal(scout.isWomensClub(pool, "t_aaaaa1"), false);
    assert.ok(![...scout.levelPeerClubs(pool, "t_outsid").ids].some((id) => women.includes(id)));
    // An opponent's level is still read, for a player's matches against her opponents.
    assert.equal(scout.clubStrength({ id: "t_women2" }, pool), 1510);
  }
  // An API that does not say it yet: as before.
  assert.equal(scout.isWomensClub(scout.buildEuropeLevels(POOL), "t_women1"), false);
  assert.equal(scout.isWomensClub(undefined, "t_women1"), false);
});

test("a player's comparable-level clubs come from the pool's clubs and levels, without a match", () => {
  const scout = loadClubScout();
  const full = poolOf(POOL, MATCHES);
  const light = scout.buildEuropeLevels(POOL);
  for (const id of ["t_aaaaa1", "t_aaaaa2", "t_aaaaa3", "t_outsid"]) {
    const a = scout.levelPeerClubs(full, id),
      b = scout.levelPeerClubs(light, id);
    assert.deepEqual([...b.ids], [...a.ids], id);
    assert.deepEqual(b.clubs.map((c) => [c.id, c.strength, c.league.id]), a.clubs.map((c) => [c.id, c.strength, c.league.id]), id);
    assert.equal(b.leagues, a.leagues);
  }
  assert.equal(scout.levelPeerClubs(light, "t_unknwn"), null);
  // A club without a level is nobody's peer, as in the full pool.
  const unranked = scout.buildEuropeLevels({ ...POOL, clubs: [...POOL.clubs, { ...POOL.clubs[0], id: "t_nolevl", level: null }] });
  assert.ok(!scout.levelPeerClubs(unranked, "t_aaaaa1").ids.has("t_nolevl"));
});

test("team physical metrics compute per-match km/m averages in both club-scout and europe-pool with scarce guard", () => {
  const scout = loadClubScout();
  const physMatch = {
    ...MATCHES[0],
    stats: [
      ...MATCHES[0].stats,
      { key: "physical_metrics_distance_covered", home: 116276, away: 108097 },
      { key: "physical_metrics_running", home: 24904, away: 22307 },
      { key: "physical_metrics_sprinting", home: 1731, away: 1702 },
      { key: "physical_metrics_walking", home: 41200, away: 39800 },
      { key: "physical_metrics_number_of_sprints", home: 96, away: 97 },
    ],
  };
  const trackedMatches = [physMatch, ...MATCHES.slice(1)];
  // The club's own page (club-scout.js), its league match alone, and the European pool (europe-pool.js).
  const clubFull = scout.buildDossier({
    id: "t_aaaaa1", season: POOL.season, league: LIGUE_1, competitions: [LIGUE_1], cohort: null,
    data: { matches: trackedMatches, fixtures: [], appearances: [], teams: [], competitions: [LIGUE_1] },
  }).self;
  const clubSummary = poolOf(POOL, trackedMatches).clubs.find((c) => c.id === "t_aaaaa1");
  for (const [key, expected] of [
    ["distance", 116.276],
    ["running", 24.904],
    ["sprinting", 1731],
    ["walking", 41.2],
    ["sprints", 96],
  ]) {
    assert.equal(clubFull.values[key], expected, `club-scout ${key}`);
    assert.equal(clubSummary.values[key], expected, `europe-pool ${key}`);
    // Only 2 tracked clubs (< MIN_MEASURED = 5): scarce guard prevents fake ranks.
    assert.equal(clubFull.ranks[key], null, `club-scout scarce rank ${key}`);
    assert.equal(clubSummary.ranks[key], null, `europe-pool scarce rank ${key}`);
  }
});

test("a match's statistics are read once for its two clubs, an unreliable match's not at all", () => {
  const read = {};
  const counted = (m, coverage = m.coverage) => ({
    ...m, coverage,
    stats: m.stats.map((stat) => ({ get key() { read[m.id] = (read[m.id] ?? 0) + 1; return stat.key; }, home: stat.home, away: stat.away })),
  });
  const matches = [counted(MATCHES[0]), counted(MATCHES[1]), counted(MATCHES[2], { teamStatsReliable: false })];
  const once = summarizeEuropeMatches({ ...POOL, women: [], matches });
  assert.deepEqual(read, { m_aaaaa1: 2, m_aaaaa2: 2 }, "two statistics, one reading each");
  const plain = [MATCHES[0], MATCHES[1], { ...MATCHES[2], coverage: { teamStatsReliable: false } }];
  assert.deepEqual(once, summarizeEuropeMatches({ ...POOL, women: [], matches: plain }));
});
