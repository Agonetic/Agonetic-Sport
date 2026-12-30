// /api/read/players: which matches make a player's season, and on which matches the
// finishing gap is read (calculation audit of 16 Nov 2026, VI-23 B1 and B2). Written before
// the corrections: docs/calculs/09-audit-2026-11/FAILURE_MODES.md §2–§3.
//
// Rows written after the seed and before the tests (the next test file seeds again):
// - Finisseur Test (p_aaab20) scores 1 goal for 1.0 xG in m1 and 4 goals in m3, where his xG
//   is unknown (no touches: the blank is not restored as a zero);
// - he plays 90 minutes of a canceled match (m_aaac01: 3 goals, 2.0 xG) and is a confirmed
//   starter of a match to come (m_aaac02, statistics not collected yet).
// Expected: his season is m1 and m3 (2 matches, 180 minutes, 5 goals, 1.0 xG, no unknown
// match); his finishing gap is read on m1 alone (0); he is not « Efficace »; the canceled
// match is still read when it is asked by its id.
import { before, after, test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import pg from "pg";
import { resolveDirectoryState } from "../src/routes/players.mjs";
import { get, skip } from "./context.mjs";

const players = "/api/read/players?depth=full&season=2025/2026&leagues=all&minutes=0";
const ID = "p_aaab20";
// (id, key, status, date, statistics coverage)
const EXTRA = [
  [9201, "m_aaac01", "canceled", "2025-09-10", "ok"],
  [9202, "m_aaac02", "not_started", "2025-09-25", "pending"],
];
// (match, minutes, goals, xg, shots)
const STATS = [
  [1, 90, 1, 1.0, 3],
  [3, 90, 4, null, 5],
  [9201, 90, 3, 2.0, 4],
];

// (id, key, name, [match, minutes, statistics, grade's z]). No statistics: the source gave the minutes alone.
const FULL = { touches: 40, accurate_passes: 30, accurate_passes_total: 40, duels_won: 3, duels_lost: 2, goals: 3, assists: 2, xg: 1.2, total_shots: 4 };
const MEASURED = [
  // 181 minutes, one of them measured: 540 touches per 90 minutes, every pass and duel won.
  [124, "p_aaab24", "Une Minute", [
    [1, 90, null], [3, 90, null],
    [5, 1, { touches: 6, accurate_passes: 2, accurate_passes_total: 2, duels_won: 1, duels_lost: 0, goals: 1, assists: 1, xg: 0.5, total_shots: 1 }],
  ]],
  // 89.5 minutes a match, all of them measured: no 90 minutes on average.
  [125, "p_aaab25", "Tout Mesure", [[1, 90, FULL, 1], [3, 89, FULL, 1]]],
  // His passes of one match, without those that arrived: no percentage.
  [126, "p_aaab26", "Jamais Mesure", [[1, 90, { accurate_passes_total: 40 }], [3, 90, null]]],
  // 135 minutes, 45 of them measured: his finishing gap (4 goals for 1.0 xG) and his grade are of that half alone.
  [127, "p_aaab27", "Une Demie", [
    [1, 45, { touches: 30, accurate_passes: 9, accurate_passes_total: 10, duels_won: 2, duels_lost: 0, goals: 4, assists: 0, xg: 1.0, total_shots: 5 }, 3],
    [3, 90, null],
  ]],
  // 135 minutes, every one of them measured: the last 45 without a pass or a duel, the last 10 too short for a grade.
  [128, "p_aaab28", "Suivi Partout", [
    [1, 90, { touches: 30, accurate_passes: 20, accurate_passes_total: 30, duels_won: 2, duels_lost: 2, goals: 1, assists: 0, xg: 0.5, total_shots: 2 }, 0.5],
    [3, 35, { touches: 10, accurate_passes: 0, accurate_passes_total: 0, duels_won: 0, duels_lost: 0, goals: 0, assists: 0, xg: 0, total_shots: 0 }, 0.5],
    [5, 10, { touches: 2, accurate_passes: 0, accurate_passes_total: 0, duels_won: 0, duels_lost: 0, goals: 0, assists: 0, xg: 0, total_shots: 0 }, 0.5],
  ]],
];

let owner;
before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  const x = (sql, values) => owner.query(sql, values);
  for (const [id, key, status, day, coverage] of EXTRA) {
    await x(
      `INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date,kickoff_at)
       VALUES ($1,1,2025,'pitchapi',$2,1,2,$3::date,$3::date + time '19:00')`,
      [id, status, day],
    );
    await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('match','pitchapi',$1,$2)", [key, id]);
    await x("INSERT INTO core.match_coverage(season_id,match_id,player_stats) VALUES (2025,$1,$2)", [id, coverage]);
  }
  await x("INSERT INTO core.players(id,name) VALUES (120,'Finisseur Test')");
  await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','pitchapi',$1,120)", [ID]);
  for (const [match, minutes, goals, xg, shots] of STATS)
    await x(
      `INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals,xg,total_shots)
       VALUES (2025,$1,1,120,$2,$3,$4,$5)`,
      [match, minutes, goals, xg, shots],
    );
  for (const match of [1, 3, 9201, 9202])
    await x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES (2025,$1,1,120,true,91)", [match]);
  // 2026-12-25 K1: six goals and no xG at all, blank or written 0; and six goals for 0.8 xG.
  for (const [id, key, name, xg] of [[121, "p_aaab21", "Sans Mesure", null], [122, "p_aaab22", "Zero Mesure", 0], [123, "p_aaab23", "Efficace Test", 0.4]]) {
    await x("INSERT INTO core.players(id,name) VALUES ($1,$2)", [id, name]);
    await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','pitchapi',$1,$2)", [key, id]);
    for (const match of [1, 3]) {
      await x("INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals,xg,total_shots,touches) VALUES (2025,$1,1,$2,90,3,$3,3,40)", [match, id, xg]);
      await x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES (2025,$1,1,$2,true,91)", [match, id]);
    }
  }
  // 2026-12-30, the measured minutes: the five of them have played 135 minutes or more, four of them on matches the source did not all follow.
  for (const [id, key, name, rows] of MEASURED) {
    await x("INSERT INTO core.players(id,name) VALUES ($1,$2)", [id, name]);
    await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','pitchapi',$1,$2)", [key, id]);
    for (const [match, minutes, stats, z] of rows) {
      const columns = Object.keys(stats || {});
      await x(
        `INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played${columns.map((column) => `,${column}`).join("")})
         VALUES (2025,$1,1,$2,$3${columns.map((_, i) => `,$${i + 4}`).join("")})`,
        [match, id, minutes, ...Object.values(stats || {})],
      );
      await x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES (2025,$1,1,$2,true,91)", [match, id]);
      if (z !== undefined)
        await x(
          `INSERT INTO agg.player_match_grades(season_id,match_id,player_id,award_season,team_id,role,minutes,z,first_z,run_id)
           VALUES (2025,$1,$2,2025,1,'centre_forward',$3,$4,$4,(SELECT max(id) FROM agg.power_runs))`,
          [match, id, minutes, z],
        );
    }
    await x(
      `INSERT INTO agg.player_grade_editions(season_id,competition_season_id,player_id,grade_count,grade_minutes,zm_sum)
       SELECT 2025,1,player_id,count(*),sum(minutes),sum(minutes*z::float8) FROM agg.player_match_grades
       WHERE season_id=2025 AND player_id=$1 AND minutes>=20 GROUP BY player_id`,
      [id],
    );
  }
  // What the calculator does after a collected match of the edition.
  await x("SELECT agg.refresh_player_list(1)");
});
after(() => owner?.end());

const find = async (query, id = ID) => {
  const { response, body } = await get(players + query);
  assert.equal(response.status, 200, query);
  return body.data.players.find((p) => p.id === id) || null;
};
const close = (actual, expected, label) => assert.ok(Math.abs(actual - expected) < 1e-9, `${label}: ${actual} != ${expected}`);

// FM-B1.8, on both reads of a season: the calculator's rows (rollup) and the appearances
// worked out for a filtered request (from=: every match of the season is after it).
for (const [label, query] of [["rollup", "&q=finisseur"], ["appearances", "&q=finisseur&from=2025-08-01"]])
  test(`a season is its finished matches (${label})`, { skip }, async () => {
    const p = await find(query);
    assert.ok(p, "the player is listed");
    assert.deepEqual(
      [p.matches, p.profile.minutes, p.profile.unknownMinutes, p.profile.starts, p.profile.knownStarts],
      [2, 180, 0, 2, 2],
    );
    assert.deepEqual(p.totals, { goals: 5, assists: null, xg: 1 });
    assert.deepEqual(p.profile.stats.goals, { sum: 5, count: 2, minutes: 180 });
    assert.deepEqual(p.profile.stats.xg, { sum: 1, count: 1, minutes: 90 });
  });

// FM-B2.1: the gap is read on the matches where both goals and xG are known (m1: 1 − 1.0).
for (const [label, query] of [["rollup", "&q=finisseur"], ["appearances", "&q=finisseur&from=2025-08-01"]])
  test(`the finishing gap is paired, on every basis (${label})`, { skip }, async () => {
    for (const basis of ["total", "perMatch", "per90"]) {
      const p = await find(`${query}&basis=${basis}`);
      close(p.finishingDelta, 0, `${label} ${basis}`);
    }
    const p = await find(query);
    assert.deepEqual(p.profile.stats.finishing, { sum: 0, count: 1, minutes: 90, goals: 1, xg: 1 });
  });

// docs/audits/2026-12-25/FAILURE_MODES_ENTITY_READS.md, K1-K2: nobody is « Efficace » for goals whose xG was never measured.
for (const [label, query] of [["rollup", ""], ["appearances", "&from=2025-08-01"]])
  test(`the clinical ranking leaves out a total of 0 xG (${label})`, { skip }, async () => {
    for (const basis of ["total", "perMatch", "per90"]) {
      const { body } = await get(`${players}&ranking=clinical&basis=${basis}${query}`), ids = body.data.players.map((p) => p.id);
      assert.deepEqual([ids.includes("p_aaab21"), ids.includes("p_aaab22"), ids.includes("p_aaab23")], [false, false, true], basis);
      assert.equal(ids.includes(ID), false, `${basis}: clinical ranking uses only paired goal and xG support`);
    }
    // Any other list still has him.
    assert.equal((await find(`&q=zero mesure${query}`, "p_aaab22")).goals > 0, true);
  });

// K3: the answers kept under the former rule: the state of the season has not moved, the list has.
test("K3: a list kept before the clinical rule changed is not said unchanged", async () => {
  const state = { season_id: 2025, ids: [1], editions: [[1, 5]], list: [3, 9, 700, 0], grade_runs: [2], level_run: 4 }, now = Date.parse("2025-09-06T12:00:00Z");
  const { version } = await resolveDirectoryState(async () => [state], { season: "2025/2026", leagueIds: null }, now);
  const under = (shape) => createHash("sha256").update(JSON.stringify([`players-dir-${shape}`, ...Object.values(state), Math.floor(now / 86_400_000)])).digest("hex").slice(0, 16);
  assert.ok(Array.from({ length: 50 }, (_, i) => under(i + 4)).includes(version), "a later shape than 3, of the same state");
});

// BC: one match asked by its id is read as it is, whatever its status.
test("a canceled match asked by its id still gives its figures", { skip }, async () => {
  const p = await find("&match=m_aaac01");
  assert.ok(p, "the player of the canceled match is listed");
  assert.deepEqual([p.matches, p.goals, p.xg], [1, 3, 2]);
});

// docs/audits/2026-12-30/FAILURE_MODES_MEASURED_MINUTES.md. On 30 December 2026 the list by touches per 90 minutes, 900
// minutes or more, opened on a player measured for one minute of the 1,470 he had played: 540 touches.
const NAMES = { p_aaab24: "one minute", p_aaab25: "measured", p_aaab26: "never", p_aaab27: "one half", p_aaab28: "everywhere" };
/** The five players in the order a list gives them, and how many players it counts. */
const listed = async (query) => {
  const { response, body } = await get(`/api/read/players?depth=full&season=2025/2026&leagues=all&limit=100${query}`);
  assert.equal(response.status, 200, query);
  return { names: body.data.players.flatMap((p) => NAMES[p.id] || []), total: body.pagination.total };
};
// (what is asked with 130 minutes or more; the five players expected, in order)
const ASKED = [
  // MM1. Per 90 minutes or per match: whoever has less than half of them measured is out, whoever has none stays last.
  ["sort=touches&basis=per90", ["measured", "everywhere", "never"]],
  ["sort=touches&basis=per90&direction=asc", ["everywhere", "measured", "never"]],
  ["sort=touches&basis=perMatch", ["measured", "everywhere", "never"]],
  ["sort=xg&basis=per90", ["measured", "everywhere", "never"]],
  ["sort=finishingDelta&basis=per90", ["measured", "everywhere", "never"]],
  // MM2. A percentage is a rate on every basis, over the minutes of its two numbers: a match without a pass or a duel is one of them.
  ["sort=passAccuracy&basis=total", ["measured", "everywhere", "never"]],
  ["sort=duelRate&basis=per90", ["measured", "everywhere", "never"]],
  // MM3. The filters on a figure, whatever the order: each has its own minutes.
  ["sort=name&direction=asc&stats=touches:30&basis=per90", ["measured"]],
  ["sort=name&direction=asc&stats=shots:1&basis=perMatch", ["measured"]],
  ["sort=name&direction=asc&stats=goals:0,passAccuracy:50&basis=total", ["everywhere", "measured"]],
  // MM4. « Efficaces » reads the gap on the matches that know both goals and xG.
  ["ranking=clinical&basis=per90", ["measured"]],
  ["ranking=clinical&basis=perMatch", ["measured"]],
  // MM5. The season's grade is of the matches graded, 125 minutes of the 135 of one of them.
  ["sort=grade", ["measured", "everywhere", "never", "one minute"]],
  ["sort=name&direction=asc&gmin=10", ["everywhere", "measured"]],
  // MM6. Totals, goals and assists keep the minimum on every minute played.
  ["sort=touches&basis=total", ["measured", "everywhere", "one half", "one minute", "never"]],
  ["sort=name&direction=asc&stats=touches:1&basis=total", ["everywhere", "measured", "one half", "one minute"]],
  ["ranking=clinical&basis=total", ["measured", "one half"]],
  ["sort=goals&basis=per90", ["one minute", "one half", "measured", "everywhere", "never"]],
  ["sort=assists&basis=perMatch", ["measured", "one minute", "everywhere", "one half", "never"]],
  ["sort=name&direction=asc&stats=goals:1&basis=per90", ["measured", "one half", "one minute"]],
  ["ranking=goals&basis=per90", ["one minute", "one half", "measured", "everywhere"]],
  ["sort=name&direction=asc", ["never", "everywhere", "measured", "one half", "one minute"]],
  // MM8. The other shapes of the statement: a text, a club, a position, the whole selection.
  ["sort=touches&basis=per90&q=mesure", ["measured", "never"]],
  ["sort=touches&basis=per90&q=une", []],
  ["sort=touches&basis=per90&teams=t_aaaaa1", ["measured", "everywhere", "never"]],
  ["sort=touches&basis=per90&pos=A", ["measured", "everywhere", "never"]],
  ["sort=touches&basis=per90&group=O&whole=1", ["measured", "everywhere", "never"]],
];
for (const [label, query] of [["rollup", ""], ["appearances", "&from=2025-08-01"]]) {
  test(`the minimum is asked of the minutes behind the figure (${label})`, { skip }, async () => {
    const wrong = [];
    for (const [asked, expected] of ASKED) {
      const { names } = await listed(`&minTotalMinutes=130&${asked}${query}`);
      if (JSON.stringify(names) !== JSON.stringify(expected)) wrong.push(`${asked}: ${names.join(", ")} instead of ${expected.join(", ")}`);
    }
    assert.deepEqual(wrong, []);
    // The count goes with the list: those two alone are out.
    const count = async (basis) => (await listed(`&minTotalMinutes=130&sort=touches&basis=${basis}${query}`)).total;
    assert.equal(await count("per90"), (await count("total")) - 2);
  });

  // MM13. A source that followed seven matchdays of eighteen gives nobody 900 measured minutes: half of the minimum is enough, on every rate.
  test(`half of the minimum is enough for the measured minutes (${label})`, { skip }, async () => {
    const wrong = [];
    for (const asked of [
      "sort=touches&basis=per90", "sort=xg&basis=perMatch", "sort=finishingDelta&basis=per90", "sort=passAccuracy&basis=total", "sort=duelRate&basis=per90", "sort=grade",
      "ranking=clinical&basis=per90", "sort=name&stats=touches:30&basis=per90", "sort=name&stats=passAccuracy:50&basis=total", "sort=name&gmin=10",
    ])
      for (const [minutes, kept] of [[90, true], [90.5, false], [91, false]]) {
        const { names } = await listed(`&minTotalMinutes=${minutes}&${asked}${query}`);
        if (names.includes("one half") !== kept) wrong.push(`${asked}, ${minutes} minutes: ${names.join(", ")}`);
      }
    assert.deepEqual(wrong, []);
    // The minutes played are asked for in full: 135 are not 136, all of them measured or not.
    assert.deepEqual((await listed(`&minTotalMinutes=135&sort=touches&basis=per90${query}`)).names, ["measured", "everywhere", "never"]);
    assert.deepEqual((await listed(`&minTotalMinutes=136&sort=touches&basis=per90${query}`)).names, ["measured", "never"]);
  });

  // MM7. 30, 60 or 90 minutes a match on average: the measured matches' own average, one minute for him and not 60.3.
  test(`so is the average per match (${label})`, { skip }, async () => {
    const names = async (asked) => (await listed(`&sort=touches&${asked}${query}`)).names;
    assert.deepEqual(await names("basis=per90&minutes=30"), ["one half", "measured", "everywhere", "never"]);
    assert.deepEqual(await names("basis=per90&minutes=60"), ["measured", "never"]);
    assert.deepEqual(await names("basis=per90&minutes=89.5"), ["measured", "never"]);
    assert.deepEqual(await names("basis=per90&minutes=90"), ["never"]);
    assert.deepEqual((await listed(`&sort=grade&minutes=89.5${query}`)).names, ["measured", "never"]);
    assert.deepEqual(await names("basis=total&minutes=60"), ["measured", "one half", "one minute", "never"]);
    // No minimum asked, nobody out.
    for (const minutes of [0, 1]) assert.deepEqual(await names(`basis=per90&minutes=${minutes}`), ["one minute", "one half", "measured", "everywhere", "never"]);
  });
}
