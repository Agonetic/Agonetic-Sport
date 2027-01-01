import test from "node:test";
import assert from "node:assert/strict";
import { FANTASY_PROVIDERS } from "../dashboard/frontend/src/services/fantasy-leagues.js";
import { buildGameweekPlanner, findTransferUpgrades } from "../dashboard/frontend/src/services/fantasy-analytics.js";
import {
  FANTASY_RULESETS,
  evaluateFantasyClub,
  rulesetForProvider,
  scoreFantasyPlayer,
} from "../dashboard/frontend/src/services/fantasy-scoring.js";

const sampleRow = (overrides = {}) => ({
  playerId: "p_test01",
  name: "Test Player",
  team: "Test FC",
  matches: 10,
  minutes: 85,
  grade: 74, // ~7.4 / 10
  score: 78,
  profile: {
    matches: 10,
    minutes: 850,
    grade: 74,
    role: { group: "O" },
    stats: {
      goals: { sum: 6 },
      assists: { sum: 4 },
      xg: { sum: 8.0 },
      xa: { sum: 4.5 },
      shotsOnTarget: { sum: 18 },
      chancesCreated: { sum: 22 },
      bigChancesCreated: { sum: 5 },
      passesAccurate: { sum: 340 },
      dribbles: { sum: 16 },
      duelsWon: { sum: 48 },
      tackles: { sum: 12 },
      interceptions: { sum: 6 },
      recoveries: { sum: 32 },
      clearances: { sum: 8 },
      defensiveActions: { sum: 26 },
      saves: { sum: 0 },
      fouls: { sum: 9 },
      wasFouled: { sum: 20 },
    },
  },
  ...overrides,
});

test("every worldwide fantasy provider maps to a valid scoring ruleset", () => {
  for (const p of FANTASY_PROVIDERS) {
    const r = rulesetForProvider(p.id);
    assert.ok(FANTASY_RULESETS[r.id], `missing ruleset for ${p.id}`);
    assert.ok(r.criteriaKeys.length >= 4);
    assert.ok(r.extraMetrics.length === 4);
  }
  assert.equal(rulesetForProvider("fpl").id, "fpl_standard");
  assert.equal(rulesetForProvider("mpg").id, "mpg_notes");
  assert.equal(rulesetForProvider("laliga_fantasy").id, "laliga_stats");
  assert.equal(rulesetForProvider("kickbase").id, "kickbase_actions");
  assert.equal(rulesetForProvider("mls_fantasy").id, "mls_bonus");
  assert.equal(rulesetForProvider("fantacalcio").id, "fantavoto");
  assert.equal(rulesetForProvider("cartola").id, "cartola_scouts");
});

test("league scoring models reflect distinct authentic criteria across countries", () => {
  const sp = { vegaPlayerId: "p_test01", name: "Test Player", position: "M", isCaptain: false, isBench: false };
  const row = sampleRow();

  const fpl = scoreFantasyPlayer("fpl", sp, row);
  assert.equal(fpl.officialPoints, null);
  assert.equal(fpl.officialForm, null);
  assert.equal(fpl.price, null);
  const fplWithNulls = scoreFantasyPlayer(
    "fpl",
    { ...sp, officialPoints: null, officialForm: "", price: null },
    row,
  );
  assert.equal(fplWithNulls.officialPoints, null);
  assert.equal(fplWithNulls.officialForm, null);
  assert.equal(fplWithNulls.price, null);
  const fplCap = scoreFantasyPlayer("fpl", { ...sp, isCaptain: true }, row);
  assert.ok(fpl.perMatch > 5 && fpl.perMatch < 15);
  assert.equal(Number(fplCap.effectivePerMatch.toFixed(4)), Number((fpl.perMatch * 2).toFixed(4)));
  // Player has 6G vs 8 xG -> negative delta (due a haul!)
  assert.ok(fpl.expectedPerMatch > fpl.perMatch);
  assert.ok(fpl.expectedDelta < 0);

  const mpg = scoreFantasyPlayer("mpg", sp, row);
  assert.ok(mpg.perMatch >= 6 && mpg.perMatch <= 9);

  const kb = scoreFantasyPlayer("kickbase", sp, row);
  assert.ok(kb.perMatch > 100, `Kickbase action score should be on 100+ scale, got ${kb.perMatch}`);

  const fv = scoreFantasyPlayer("fantacalcio", sp, row);
  assert.ok(fv.perMatch > fv.grade10, "Fantavoto includes +3 goal and +1 assist bonuses above base vote");

  const cartola = scoreFantasyPlayer("cartola", sp, row);
  assert.ok(cartola.perMatch > 7, "Cartola scouts should reward G(+8), A(+5), FD(+1.2), DS(+1.2)");

  const mls = scoreFantasyPlayer("mls_fantasy", sp, row);
  assert.ok(mls.perMatch > 7.5, "MLS Fantasy awards attacking + defensive bonus points");
});

test("a goal and a good grade add what the criteria of the game say, in the eight languages", async () => {
  const perMatch = (provider, position, stats, grade) =>
    scoreFantasyPlayer(provider, { vegaPlayerId: "p_test01", position }, { matches: 1, minutes: 90, grade, totals: stats }).perMatch;
  const goal = (provider, position) => perMatch(provider, position, { goals: 1 }, 50) - perMatch(provider, position, {}, 50);
  const bonus = (provider, grade) => Number((perMatch(provider, "F", {}, grade) - perMatch(provider, "F", {}, 50)).toFixed(2));
  // LaLiga Fantasy's rulebook: goalkeeper or defender 6, midfielder 5, forward 4. Premier League: 10, 6, 5, 4.
  assert.deepEqual(["G", "D", "M", "F"].map((pos) => goal("laliga_fantasy", pos)), [6, 6, 5, 4]);
  assert.deepEqual(["G", "D", "M", "F"].map((pos) => goal("fpl", pos)), [10, 6, 5, 4]);
  assert.equal(goal("biwenger", "G"), 6);

  for (const lang of ["fr", "en", "es", "pt", "de", "nl", "it", "ru"]) {
    const { default: texts } = await import(`../dashboard/frontend/src/i18n/messages-extra/${lang}.js`);
    for (const provider of ["fpl", "laliga_fantasy", "biwenger", "mls_fantasy"]) {
      const said = rulesetForProvider(provider).criteriaKeys.map((key) => texts[`fantasyClub.criteria.${key}`]);
      const goals = said[1].match(/\+\d+/g).map(Number);
      assert.equal(goals[0], goal(provider, "G"), `${lang} ${provider}: ${said[1]}`);
      assert.equal(goals.at(-1), goal(provider, "F"), `${lang} ${provider}: ${said[1]}`);
    }
    for (const provider of ["fpl", "laliga_fantasy"]) {
      const said = rulesetForProvider(provider).criteriaKeys.includes("gradeBonus") && texts["fantasyClub.criteria.gradeBonus"];
      const [from, least, most] = (said || "").match(/\d+[.,]\d+/g)?.map((n) => Number(n.replace(",", "."))) || [];
      assert.deepEqual([bonus(provider, from * 10 - 1), bonus(provider, from * 10), bonus(provider, 90)], [0, least, most], `${lang} ${provider}: ${said}`);
    }
  }
});

test("evaluateFantasyClub aggregates XI performance, line breakdown, MVP, upside, and rotation risks", () => {
  const squad = {
    providerId: "fpl",
    teamId: "21918",
    teamName: "North London XI",
    players: [
      { vegaPlayerId: "p_fwd1", name: "Star Forward", position: "F", isCaptain: true, isBench: false },
      { vegaPlayerId: "p_mid1", name: "Sub Midfielder", position: "M", isCaptain: false, isBench: false },
      { vegaPlayerId: "p_bench1", name: "Bench GK", position: "G", isCaptain: false, isBench: true },
    ],
  };
  const rowsById = new Map([
    ["p_fwd1", sampleRow({ playerId: "p_fwd1", name: "Star Forward" })],
    [
      "p_mid1",
      sampleRow({
        playerId: "p_mid1",
        name: "Sub Midfielder",
        matches: 10,
        minutes: 38,
        profile: { ...sampleRow().profile, minutes: 380, stats: { ...sampleRow().profile.stats, goals: { sum: 1 }, assists: { sum: 0 }, xg: { sum: 1.0 }, xa: { sum: 0.5 } } },
      }),
    ],
    [
      "p_bench1",
      sampleRow({
        playerId: "p_bench1",
        name: "Bench GK",
        profile: { ...sampleRow().profile, role: { group: "G" }, stats: { ...sampleRow().profile.stats, goals: { sum: 0 }, assists: { sum: 0 }, xg: { sum: 0 }, xa: { sum: 0 }, saves: { sum: 28 } } },
      }),
    ],
  ]);

  const report = evaluateFantasyClub("fpl", squad, rowsById);
  assert.equal(report.startersCount, 2);
  assert.equal(report.mvp.playerId, "p_fwd1");
  assert.equal(report.duePlayer.playerId, "p_fwd1");
  assert.equal(report.rotationRisks.length, 1);
  assert.equal(report.rotationRisks[0].playerId, "p_mid1");
  assert.equal(report.lines.length, 4);
  assert.ok(report.summary.teamPerf > 0);
});

// ── What is expected of a player whose matches do not all have an xG ─────────
//
// Failure modes (written before the code), on the API's rows of 30 December 2026:
//  FE-1 the xG and xA of 14 matches divided by the 21 he played (cups without either) → the seven others count as those
//       14, in the seven ways of counting: 3.5 points expected of Dembélé, not 2.7, and « due », not « running hot ».
//  FE-2 a championship without an xG (Allsvenskan), or without an xA (Colombia, Canada): every goal, every assist read as
//       luck → what he did stands for what was expected, and nothing is said of his luck.
//  FE-3 the sums on show changed by it, or « 0.00 » where nobody measured → the season's own sums, and no figure.
//  FE-4 a player whose every match has both → not a digit changes, and an xG of 0 stays 0.
//  FE-5 nobody left to suggest in a championship without an xG, or a scorer behind one who never scores → by their points.
//  FE-6 one match with an xG out of thirty taken for his level → it weighs little beside what he did in thirty.
//  FE-7 an xG set beside goals nobody counted: « due a haul » for no reason → both over the matches whose goals are
//       known. An xG where they are not is a 0 nobody measured (European qualifiers) → it takes nothing off the sum.

/** A row of the API's list: each measure with its sum and the number of matches that have it. */
const listed = (id, matches, stats, more = {}) => ({
  playerId: id,
  name: id,
  team: "Club",
  matches,
  minutes: 52,
  profile: {
    matches,
    minutes: 52 * matches,
    role: { group: "O" },
    stats: Object.fromEntries(Object.entries(stats).map(([key, [sum, count = matches]]) => [key, { sum, count, minutes: 52 * count }])),
  },
  ...more,
});
const [forward, near] = [{ position: "F" }, (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} is not ${b}`)];
const GAMES = ["ucl_fantasy", "mpg", "laliga_fantasy", "kickbase", "mls_fantasy", "fantacalcio", "cartola"];
const DEMBELE = { goals: [6], assists: [7], xg: [6.71, 14], xa: [3.25, 14], shotsOnTarget: [22], chancesCreated: [50], duelsWon: [34] };

test("FE-1 the matches without an xG count as those that have one, in the seven ways of counting", () => {
  assert.equal(new Set(GAMES.map((game) => rulesetForProvider(game).id)).size, Object.keys(FANTASY_RULESETS).length);
  // Seven matches at the mean of the 14 measured and of ten at his own pace: 6 goals and 7 assists in 21.
  const whole = { ...DEMBELE, xg: [6.71 + (7 * (6.71 + (10 * 6) / 21)) / 24], xa: [3.25 + (7 * (3.25 + (10 * 7) / 21)) / 24] };
  for (const game of GAMES) {
    const [some, all] = [DEMBELE, whole].map((stats) => scoreFantasyPlayer(game, forward, listed("p", 21, stats)));
    near(some.perMatch, all.perMatch);
    near(some.expectedPerMatch, all.expectedPerMatch);
    near(some.expectedDelta, all.expectedDelta);
  }
  const { perMatch, expectedPerMatch, expectedDelta } = scoreFantasyPlayer("ucl_fantasy", forward, listed("p", 21, DEMBELE));
  assert.deepEqual([perMatch, expectedPerMatch, expectedDelta].map((v) => v.toFixed(2)), ["3.14", "3.55", "-0.41"]);
  // The xG and the xA each have their own matches.
  const { expectedPerMatch: apart } = scoreFantasyPlayer("fpl", forward, listed("p", 20, { goals: [10], assists: [8], xg: [5, 10], xa: [2, 5] }));
  near(apart, 1 + 0.5 * 4 + 0.4 * 3);
  const squad = { players: [{ vegaPlayerId: "p", ...forward }] };
  assert.equal(evaluateFantasyClub("ucl_fantasy", squad, new Map([["p", listed("p", 21, DEMBELE)]])).duePlayer?.playerId, "p");
});

test("FE-2 where a championship has no xG or no xA, what he did is what was expected", () => {
  for (const game of GAMES) {
    const none = scoreFantasyPlayer(game, forward, listed("p", 30, { goals: [11], assists: [13] }));
    near(none.expectedPerMatch, none.perMatch);
    assert.equal(none.expectedDelta, null, game);
    assert.equal(none.xgi, null, game);
  }
  // An xG alone: his luck is that of his goals.
  const { expectedPerMatch, expectedDelta, xgi } = scoreFantasyPlayer("colombia_fantasy", forward, listed("p", 20, { goals: [8], assists: [4], xg: [5] }));
  near(expectedPerMatch, 1 + 0.25 * 4 + 0.2 * 3);
  near(expectedDelta, 0.15 * 4);
  assert.equal(xgi, 5);

  const scorer = listed("p", 30, { goals: [11], assists: [13] }), squad = { players: [{ vegaPlayerId: "p", ...forward }] };
  const { summary, duePlayer } = evaluateFantasyClub("allsvenskan_fantasy", squad, new Map([["p", scorer]]));
  near(summary.teamExpected, summary.teamPerf);
  assert.deepEqual([summary.teamDelta, summary.totalXgi, duePlayer], [null, null, null]);
});

test("FE-3 the sums of the season stay as they are", () => {
  const { xg, xa, xgi, goals, assists } = scoreFantasyPlayer("ucl_fantasy", forward, listed("p", 21, DEMBELE));
  assert.deepEqual([xg, xa, goals, assists], [6.71, 3.25, 6, 7]);
  near(xgi, 9.96);
  // A forward without a chance in the matches that were measured has an xG: 0.
  const idle = scoreFantasyPlayer("fpl", forward, listed("p", 10, { goals: [0], assists: [0], xg: [0, 6], xa: [0, 6] }));
  assert.deepEqual([idle.xgi, idle.expectedDelta], [0, 0]);
});

test("FE-4 a player whose every match has both keeps his figures", () => {
  const whole = { goals: [6], assists: [4], xg: [8.13], xa: [4.57], shotsOnTarget: [18], chancesCreated: [22] };
  for (const game of GAMES) {
    const now = scoreFantasyPlayer(game, forward, listed("p", 13, whole)), row = listed("p", 13, whole);
    for (const stat of Object.values(row.profile.stats)) delete stat.count;
    assert.deepEqual(now, scoreFantasyPlayer(game, forward, row), game);
  }
  // 1 point for the time played, 4 a goal, 3 an assist.
  near(scoreFantasyPlayer("fpl", forward, listed("p", 13, whole)).expectedPerMatch, 1 + (8.13 * 4 + 4.57 * 3) / 13);
  const lucky = scoreFantasyPlayer("fpl", forward, listed("p", 4, { goals: [1], assists: [1], xg: [0], xa: [0] }));
  assert.deepEqual([lucky.expectedPerMatch, lucky.expectedDelta], [1, 1.75]);
});

test("FE-5 in a championship without an xG, the players to take are those who bring the most", () => {
  const rows = [listed("idle", 30, { goals: [0], assists: [0] }), listed("scorer", 30, { goals: [21], assists: [6] }), listed("other", 30, { goals: [4], assists: [2] })];
  const outgoingPlayer = scoreFantasyPlayer("allsvenskan_fantasy", { ...forward, vegaPlayerId: "out" }, listed("out", 30, { goals: [9], assists: [0] }));
  const upgrades = findTransferUpgrades({ outgoingPlayer, cohortRows: rows, providerId: "allsvenskan_fantasy" });
  assert.deepEqual(upgrades.map((p) => p.playerId), ["scorer", "other", "idle"]);
  near(upgrades[0].xPtsDelta, (12 * 4 + 6 * 3) / 30);
  const { differentials } = buildGameweekPlanner({ squad: { players: [] }, providerId: "allsvenskan_fantasy", cohortRows: rows });
  assert.deepEqual(differentials.map((p) => p.playerId), ["scorer", "other", "idle"]);
});

test("FE-6 a single match with an xG says little of a season", () => {
  const points = (stats) => scoreFantasyPlayer("fpl", forward, listed("p", 30, stats));
  // A great chance in the one match measured, and not a goal in thirty: 0.12 goals a match are expected of him, not 0.9.
  near(points({ goals: [0], assists: [0], xg: [0.9, 1], xa: [0, 1] }).expectedPerMatch, 1 + ((0.9 + (29 * 0.9) / 11) * 4) / 30);
  // No chance in it, and ten goals in thirty: 0.16 points a match above, too little to say that he runs hot.
  near(points({ goals: [10], assists: [0], xg: [0, 1], xa: [0, 1] }).expectedDelta, ((10 - (29 * 10 * 10) / 30 / 11) * 4) / 30);
});

test("FE-7 the xG is set beside the goals over the matches whose goals are known", () => {
  // As many goals as expected in the 20 matches that have them. A 21st has an xG, of 0, and four have nothing.
  const some = scoreFantasyPlayer("spfl_fantasy", forward, listed("p", 24, { goals: [6, 20], assists: [2, 20], xg: [6, 21], xa: [2, 21] }));
  near(some.expectedDelta, 0);
  // Five matches of which nothing is known: his points count nothing there, neither does what was expected of him.
  const { perMatch, expectedPerMatch } = scoreFantasyPlayer("fpl", forward, listed("p", 20, { goals: [5, 15], assists: [3, 15], xg: [6, 15], xa: [3, 15] }));
  near(perMatch, 1 + (5 * 4 + 3 * 3) / 20);
  near(expectedPerMatch, 1 + (6 * 4 + 3 * 3) / 20);
  // His xG in half of the 20 matches that have his goals, at the same pace: his pace is over those 20, not over 30.
  near(scoreFantasyPlayer("fpl", forward, listed("p", 30, { goals: [10, 20], assists: [4, 20], xg: [5, 10], xa: [2, 10] })).expectedDelta, 0);
  // Goals never known: nothing to set an xG beside.
  near(scoreFantasyPlayer("fpl", forward, listed("p", 4, { xg: [0.6, 3], xa: [0.3, 3] })).expectedDelta, 0);
});
