// /api/read/players: goals and assists per 90 minutes and per match are over all a player has played.
// docs/audits/2026-12-30/FAILURE_MODES_GOALS_PER_90.md. Where the source does not follow a match, it gives a goal to its
// scorer, an assist to its passer, and nothing to anybody else: on 30 December 2026 a player with one goal in 937 minutes led a
// league's season with 7.50 goals per 90 minutes, the twelve minutes of the match he scored in.
//
// Written after the seed and before the tests (the next test file seeds again): the league's matches 1, 3 and 5, that the
// source followed for some of these players and not for the others.
import { createHash } from "node:crypto";
import { before, after, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { PLANNER_SETTINGS } from "../src/db.mjs";
import { resolveEditions, seasonPlan } from "../src/publication.mjs";
import { parsePlayerRead, playerRollupQuery, resolveDirectoryState } from "../src/routes/players.mjs";
import { context, get, skip } from "./context.mjs";

// (id, key, name, what the tests call him, [match, minutes, statistics]). No statistics: the source gave the minutes alone.
const PLAYERS = [
  [131, "p_aaab31", "But Unique", "one goal", [[1, 90, null], [3, 90, null], [5, 12, { goals: 1 }]]],
  [132, "p_aaab32", "Passe Unique", "one assist", [[1, 90, null], [3, 90, { assists: 1 }], [5, 10, null]]],
  // Every match followed, the xG of one of them missing.
  [133, "p_aaab33", "Suivi Partout", "followed", [[1, 90, { touches: 40, goals: 1, assists: 1, xg: 0.6 }], [3, 90, { touches: 40, goals: 1, assists: 0 }]]],
  // A followed match without a goal, then a goal in one that is not, then nothing in another.
  [134, "p_aaab34", "Suivi Puis Non", "followed once", [[1, 90, { touches: 40, goals: 0, assists: 0, xg: 0.2 }], [3, 60, { goals: 1 }], [5, 30, null]]],
  [135, "p_aaab35", "Zero Partout", "none", [[1, 90, { touches: 40, goals: 0, assists: 0, xg: 0.1 }], [3, 90, { touches: 40, goals: 0, assists: 0, xg: 0.1 }]]],
  [136, "p_aaab36", "Aucun Chiffre", "never named", [[1, 90, null], [3, 90, null]]],
  // The minutes the source gave to the eleven of a cup match of July 2025.
  [137, "p_aaab37", "Minutes Impossibles", "impossible", [[1, 90, { touches: 40, goals: 1, assists: 0 }], [3, 60, { touches: 40, goals: 0, assists: 0 }], [5, 8307, null]]],
];
const CALLED = Object.fromEntries(PLAYERS.map(([, key, , called]) => [key, called]));

let owner;
before(async () => {
  if (skip) return;
  owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  const x = (sql, values) => owner.query(sql, values);
  for (const [id, key, name, , rows] of PLAYERS) {
    await x("INSERT INTO core.players(id,name) VALUES ($1,$2)", [id, name]);
    await x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('player','pitchapi',$1,$2)", [key, id]);
    for (const [match, minutes, stats] of rows) {
      const columns = Object.keys(stats || {});
      await x(
        `INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played${columns.map((column) => `,${column}`).join("")})
         VALUES (2025,$1,1,$2,$3${columns.map((_, i) => `,$${i + 4}`).join("")})`,
        [match, id, minutes, ...Object.values(stats || {})],
      );
      await x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES (2025,$1,1,$2,true,91)", [match, id]);
    }
  }
  // What the calculator does after a collected match of the edition.
  await x("SELECT agg.refresh_player_list(1)");
});
after(() => owner?.end());

/** These players, in the order a list gives them. */
const listed = async (query, play = "&minTotalMinutes=100") => {
  const { response, body } = await get(`/api/read/players?depth=full&season=2025/2026&leagues=all&limit=100${play}${query}`);
  assert.equal(response.status, 200, query);
  return body.data.players.filter((p) => CALLED[p.id]).map((p) => ({ ...p, called: CALLED[p.id] }));
};
const close = (actual, expected, label) =>
  assert.ok(expected === null ? actual === null : actual !== null && Math.abs(actual - expected) < 1e-9, `${label}: ${actual} instead of ${expected}`);

// (figure, basis, what each has done of it): his goals or his assists over all the minutes, or all the matches, he has played.
// GP12. With 8,307 minutes in one match, over those of the matches that gave the number.
const RATES = [
  ["goals", "per90", { followed: 1, impossible: 0.6, "followed once": 0.5, "one goal": 90 / 192, none: 0, "never named": null, "one assist": null }],
  ["goals", "perMatch", { followed: 1, impossible: 0.5, "followed once": 1 / 3, "one goal": 1 / 3, none: 0, "never named": null, "one assist": null }],
  ["assists", "per90", { followed: 0.5, "one assist": 90 / 190, "followed once": 0, impossible: 0, none: 0, "never named": null, "one goal": null }],
  ["assists", "perMatch", { followed: 0.5, "one assist": 1 / 3, "followed once": 0, impossible: 0, none: 0, "never named": null, "one goal": null }],
];
// (what is asked, who is listed, in order)
const ASKED = [
  // GP4. A filter on the figure, and with another one.
  ["sort=name&direction=asc&stats=goals:0.4&basis=per90", ["one goal", "impossible", "followed", "followed once"]],
  ["sort=name&direction=asc&stats=goals:0.48&basis=per90", ["impossible", "followed", "followed once"]],
  ["sort=name&direction=asc&stats=goals:0.5&basis=perMatch", ["impossible", "followed"]],
  ["sort=name&direction=asc&stats=goals:0.4,assists:0.4&basis=per90", ["followed"]],
  // The two rankings.
  ["ranking=goals&basis=per90", ["followed", "impossible", "followed once", "one goal"]],
  ["ranking=goals&basis=perMatch", ["followed", "impossible", "followed once", "one goal"]],
  ["ranking=assists&basis=per90", ["followed", "one assist"]],
  ["ranking=assists&basis=perMatch", ["followed", "one assist"]],
  // GP5. Totals are what they were.
  ["sort=goals&basis=total", ["followed", "one goal", "impossible", "followed once", "none", "never named", "one assist"]],
  ["sort=name&direction=asc&stats=goals:1&basis=total", ["one goal", "impossible", "followed", "followed once"]],
  ["ranking=assists&basis=total", ["one assist", "followed"]],
];

for (const [label, query] of [["rollup", ""], ["appearances", "&from=2025-08-01"]]) {
  // GP1, GP2. The figure shown, and the order it gives. Without a number at all, he has no figure and comes last.
  test(`goals and assists are over all the play (${label})`, { skip }, async () => {
    const wrong = [];
    for (const [key, basis, expected] of RATES) {
      for (const [direction, order] of [["desc", (a, b) => b - a], ["asc", (a, b) => a - b]]) {
        const players = await listed(`&sort=${key}&basis=${basis}&direction=${direction}${query}`);
        for (const p of players)
          try { close(p[key], expected[p.called], `${key} ${basis}, ${p.called}`); } catch (error) { if (direction === "desc") wrong.push(error.message); }
        const shown = players.map((p) => expected[p.called]);
        const sorted = [...shown.filter((v) => v !== null).sort(order), ...shown.filter((v) => v === null)];
        if (JSON.stringify(shown) !== JSON.stringify(sorted)) wrong.push(`${key} ${basis} ${direction}: ${players.map((p) => p.called).join(", ")}`);
      }
    }
    assert.deepEqual(wrong, []);
  });

  test(`the filters and the rankings read the same figure (${label})`, { skip }, async () => {
    const wrong = [];
    for (const [asked, expected] of ASKED) {
      const names = (await listed(`&${asked}${query}`)).map((p) => p.called);
      if (JSON.stringify(names) !== JSON.stringify(expected)) wrong.push(`${asked}: ${names.join(", ")} instead of ${expected.join(", ")}`);
    }
    assert.deepEqual(wrong, []);
  });

  // GP6. What was measured is still said as it was: a rank, or « 1 match sur 3 », reads it. GP3. Every other figure keeps its own minutes.
  test(`what the source measured is unchanged (${label})`, { skip }, async () => {
    const players = Object.fromEntries((await listed(`&sort=name&basis=per90${query}`)).map((p) => [p.called, p]));
    const goal = players["one goal"], once = players["followed once"], followed = players.followed;
    assert.deepEqual([goal.matches, goal.profile.minutes, goal.totals], [3, 192, { goals: 1, assists: null, xg: null }]);
    assert.deepEqual(goal.profile.stats.goals, { sum: 1, count: 1, minutes: 12 });
    assert.deepEqual(once.profile.stats.goals, { sum: 1, count: 2, minutes: 150 });
    assert.deepEqual(once.profile.stats.assists, { sum: 0, count: 1, minutes: 90 });
    close(once.xg, 0.2, "the xG of his one measured match");
    close(once.touches, 40, "the touches of his one measured match");
    close(followed.xg, 90 * followed.profile.stats.xg.sum / followed.profile.stats.xg.minutes, "the xG over its own minutes");
    // GP9. One match asked by its id is all he has played of it.
    const [scorer] = (await listed("&match=m_aaaaa5&sort=goals&basis=per90", "&minutes=0")).filter((p) => p.called === "one goal");
    close(scorer.goals, 7.5, "one goal in twelve minutes");
  });
}

/** What a list reads: the rows of each scan, those it leaves out, and the blocks written to the disk. */
async function reads(sort) {
  const params = new URLSearchParams(`season=2025/2026&leagues=all&depth=full&sort=${sort}&basis=per90&minTotalMinutes=100`), filters = parsePlayerRead(params);
  const editions = await resolveEditions(context.reader.read, filters.scope);
  const { sql, values } = playerRollupQuery(filters, params, editions, { includePower: false }), scans = [];
  await owner.query("BEGIN READ ONLY");
  try {
    for (const name of seasonPlan(filters.scope).plan) await owner.query(`SET LOCAL ${PLANNER_SETTINGS[name]}`);
    const plan = (await owner.query(`EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ${sql}`, values)).rows[0]["QUERY PLAN"][0].Plan;
    (function walk(node) {
      if (node["Relation Name"]) scans.push([node["Relation Name"], Math.round(node["Actual Rows"] * node["Actual Loops"]), node["Rows Removed by Filter"] || 0].join(" "));
      for (const child of node.Plans || []) walk(child);
    })(plan);
    return { scans: scans.sort(), written: plan["Temp Written Blocks"] };
  } finally {
    await owner.query("ROLLBACK");
  }
}
// GP10. The list by goals reads the rows of the list by touches, which kept its rate, and nothing goes to disk.
test("the order by goals per 90 minutes reads the same rows, and writes nothing", { skip }, async () => {
  const goals = await reads("goals");
  assert.ok(goals.scans.some((scan) => scan.startsWith("player_list_editions")), goals.scans.join(", "));
  assert.deepEqual(goals, await reads("touches"));
  assert.equal(goals.written, 0);
});

// GP11. The state of the season has not moved, the list has: under main's number (5) or the next one (6), a browser would keep it.
test("a list kept before the rate changed is not said unchanged", async () => {
  const state = { season_id: 2025, ids: [1], editions: [[1, 5]], list: [3, 9, 700, 0], grade_runs: [2], level_run: 4 }, now = Date.parse("2025-09-06T12:00:00Z");
  const { version } = await resolveDirectoryState(async () => [state], { season: "2025/2026", leagueIds: null }, now);
  const under = (shape) => createHash("sha256").update(JSON.stringify([`players-dir-${shape}`, ...Object.values(state), Math.floor(now / 86_400_000)])).digest("hex").slice(0, 16);
  assert.ok(Array.from({ length: 50 }, (_, i) => under(i + 7)).includes(version), "a later shape than 6, of the same state");
});
