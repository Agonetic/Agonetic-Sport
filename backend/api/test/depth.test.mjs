// The public half of the reads a plan completes (docs/COMPTES_SITE.md section 15, D1 to D6): without `depth=full` an answer
// holds the main figures alone, and nothing in it or in its order gives the others away.
import assert from "node:assert/strict";
import { before, test } from "node:test";
import pg from "pg";
import { CORE_STATS, isCoreStat } from "../../../dashboard/shared/core-stats.js";
import { PLAYER_COUNT_METRICS } from "../src/routes/players.mjs";
import { appearanceRecord } from "../src/routes/performance.mjs";
import { get, skip } from "./context.mjs";

const scope = "season=2025/2026&leagues=all";
const LIST = `/api/read/players?${scope}&minutes=0`;
const reserved = PLAYER_COUNT_METRICS.filter((key) => !isCoreStat(key));

// The seed's players have main figures alone: here each has recoveries too, in his matches and in his season's rows.
before(async () => {
  if (skip) return;
  const owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  try {
    await owner.query("UPDATE core.player_match_stats SET recoveries=4");
    await owner.query("UPDATE agg.player_list_editions SET recoveries_sum=4*matches, recoveries_count=matches, recoveries_minutes=total_minutes");
  } finally {
    await owner.end();
  }
});

test("D1: some figures are everyone's, some are a plan's, and every public one exists", () => {
  assert.ok(reserved.length >= 10 && reserved.includes("npxg") && reserved.includes("recoveries"), reserved.join());
  for (const key of ["goals", "assists", "xg", "xa", "shots", "tackles", "saves"]) assert.ok(isCoreStat(key), key);
  assert.equal(new Set(CORE_STATS).size, CORE_STATS.length);
});

test("D2: a list without its depth is the full one less the reserved figures, for a page and for profiles", { skip }, async () => {
  for (const detail of ["", "&detail=profile&whole=1&basis=total&sort=name&direction=asc"]) {
    const open = (await get(LIST + detail)), full = (await get(`${LIST}${detail}&depth=full`));
    assert.equal(open.response.status, 200);
    assert.notEqual(open.response.headers.get("etag"), full.response.headers.get("etag"));
    const [a, b] = [open.body.data.players, full.body.data.players];
    assert.ok(a.length > 0);
    assert.deepEqual(a.map((p) => p.id), b.map((p) => p.id));
    assert.ok(b.some((p) => reserved.some((key) => p.profile.stats[key])), "the full answer has them");
    a.forEach((player, i) => {
      for (const key of reserved) assert.ok(!(key in player.profile.stats) && !(key in player), key);
      for (const key of Object.keys(player.profile.stats)) assert.deepEqual(player.profile.stats[key], b[i].profile.stats[key], key);
      assert.deepEqual(player.profile.ratios, b[i].profile.ratios);
      assert.deepEqual([player.profile.minutes, player.profile.role, player.name], [b[i].profile.minutes, b[i].profile.role, b[i].name]);
    });
  }
});

test("D3: a period, a context, a condition or an order on a reserved figure asks for the depth", { skip }, async () => {
  for (const query of ["from=2025-08-01", "to=2025-12-31", "role=starter", "venue=home", "result=win", "stats=goals:1", "sort=recoveries", "sort=npxg"]) {
    assert.equal((await get(`${LIST}&${query}`)).response.status, 400, query);
    assert.equal((await get(`${LIST}&${query}&depth=full`)).response.status, 200, query);
  }
  for (const query of ["sort=goals", "sort=score", "ranking=clinical", "role=all", "from="]) assert.equal((await get(`${LIST}&${query}`)).response.status, 200, query);
  for (const depth of ["1", "", "FULL"]) assert.equal((await get(`${LIST}&depth=${depth}`)).response.status, 400, depth);
});

test("D4: a player's and a club's season give each match's main figures, all of them with the depth", { skip }, async () => {
  for (const url of [`/api/read/player?${scope}&player=p_aaaab1`, `/api/read/club?${scope}&team=t_aaaaa1&include=appearances`]) {
    const open = (await get(url)), full = (await get(`${url}&depth=full`));
    assert.notEqual(open.response.headers.get("etag"), full.response.headers.get("etag"));
    const [a, b] = [open.body.data.appearances, full.body.data.appearances];
    assert.ok(a.length > 0);
    assert.deepEqual(a.map((r) => [r.id, r.minutes, r.goals, r.xg]), b.map((r) => [r.id, r.minutes, r.goals, r.xg]));
    for (const row of a) for (const key of [...reserved, "longBallsAccurate", "aerialsWon", "xgotFaced", "fantasyPoints"]) assert.ok(!(key in row), key);
    assert.ok(b.some((row) => reserved.some((key) => key in row)), url);
  }
});

test("D5: a figure added to the records is reserved until core-stats.js names it", () => {
  const row = { player_key: "p_a", match_key: "m_a", npxg: 1, recoveries: 2, goals: 1, minutes: 90, grade: 70, long_balls_accurate: 3 };
  const open = appearanceRecord(row, { omitNulls: true, core: true });
  assert.deepEqual([open.goals, open.minutes, open.grade], [1, 90, 70]);
  assert.ok(!("npxg" in open) && !("recoveries" in open) && !("longBallsAccurate" in open));
  assert.equal(appearanceRecord(row, { omitNulls: true }).recoveries, 2);
});
