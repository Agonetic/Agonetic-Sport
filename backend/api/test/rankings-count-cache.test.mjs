// OPT-5C checks the page and count queries when the publication changes between requests.
// The PostgreSQL cases in rankings.test.mjs also change the publication between reads.
import assert from "node:assert/strict";
import test from "node:test";
import {
  createRankingRoute,
  __resetRankingCountCacheForTests,
} from "../src/routes/rankings.mjs";

const passthroughVersioned = (read) => async (_req, _params, _spec, build) => {
  const body = await build(read);
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
};

function rankingReader(kind, displayView, publication) {
  __resetRankingCountCacheForTests();
  const sqlLog = [];
  const read = async (sql, values) => {
    sqlLog.push(sql);
    assert.match(sql, displayView);
    const { total, version, computedAt } = publication();
    const counted = /count\(\*\)/i.test(sql);
    const rank = values.at(-1) + 1;
    if (rank > total) return counted ? [{ player_id: null, total, empty_version: version, empty_computed_at: computedAt }] : [];
    const detail = kind === "level" ? {
      position_rank: rank, position: "centre_forward", score: 85.2, level: 85.2, own: 82, club: 78,
      minutes: 1200, eligible: true, linked: true, measured: true, universe: "men",
    } : { position: "winger", score: 88.4, individual: 86, collective: 1.4, fair_play: 0.2, level: 86 };
    return [{
      rank, player_id: `p_${String(rank).padStart(6, "0")}`, name: `Player ${rank}`, image_url: null,
      team_id: "t_000001", team: "Club A", team_image_url: null, ...detail,
      version, computed_at: computedAt, ...(counted ? { total } : {}),
    }];
  };
  const route = createRankingRoute(read, { versioned: passthroughVersioned(read) });
  const call = async (qs) => {
    const url = new URL(`https://api.test/api/rankings/${kind}?${qs}`);
    const res = await route(new Request(url), url.pathname, url.searchParams);
    return res.json();
  };
  return { call, sqlLog };
}

test("OPT-5C: the level page reuses the total until the next publication", async () => {
  let pub = { version: "score-vega-v10.1", computedAt: "2026-12-07T06:00:00.000Z", total: 24296 };
  const { call, sqlLog } = rankingReader("level", /FROM api\.player_levels p/i, () => pub);

  const p1 = await call("season=2026/2027&universe=men&limit=50&page=1");
  assert.equal(p1.total, 24296);
  assert.equal(sqlLog.length, 1);
  assert.match(sqlLog[0], /count\(\*\)/i, "cold miss must compute total in single query");

  sqlLog.length = 0;
  const p2 = await call("season=2026/2027&universe=men&limit=50&page=2");
  assert.equal(p2.total, 24296);
  assert.equal(p2.rows[0].rank, 51);
  assert.equal(sqlLog.length, 1, "warm hit must run exactly 1 query");
  assert.doesNotMatch(sqlLog[0], /count\(\*\)/i, "warm hit must omit correlated count(*) subquery");

  pub = { version: "score-vega-v11", computedAt: "2026-12-07T18:00:00.000Z", total: 25001 };
  sqlLog.length = 0;
  const p1New = await call("season=2026/2027&universe=men&limit=50&page=1");
  assert.equal(p1New.total, 25001, "must reflect the new publication total");
  assert.equal(p1New.method.version, "score-vega-v11");
  assert.equal(sqlLog.length, 2, "publication change runs page query + 1 count refresh");
  assert.match(sqlLog[1], /SELECT count\(\*\)::int AS total/i);

  sqlLog.length = 0;
  const p2New = await call("season=2026/2027&universe=men&limit=50&page=2");
  assert.equal(p2New.total, 25001);
  assert.equal(sqlLog.length, 1);
  assert.doesNotMatch(sqlLog[0], /count\(\*\)/i);

  const pOut = await call("season=2026/2027&universe=men&limit=50&page=999");
  assert.equal(pOut.total, 25001);
  assert.deepEqual(pOut.rows, []);
  assert.deepEqual(pOut.method, p1New.method);
});

test("OPT-5C: the award page reuses the total until the next publication", async () => {
  let pub = { version: "vega-award-v2.1", computedAt: "2026-12-07T06:00:00.000Z", total: 1420 };
  const { call, sqlLog } = rankingReader("award", /FROM api\.award_race p/i, () => pub);

  const a1 = await call("season=2026/2027&limit=30&page=1");
  assert.equal(a1.total, 1420);
  assert.match(sqlLog[0], /count\(\*\)/i);

  sqlLog.length = 0;
  const a2 = await call("season=2026/2027&limit=30&page=2");
  assert.equal(a2.total, 1420);
  assert.equal(sqlLog.length, 1);
  assert.doesNotMatch(sqlLog[0], /count\(\*\)/i);

  pub = { version: "vega-award-v3", computedAt: "2026-12-07T18:00:00.000Z", total: 1495 };
  sqlLog.length = 0;
  const a1New = await call("season=2026/2027&limit=30&page=1");
  assert.equal(a1New.total, 1495);
  assert.equal(sqlLog.length, 2);
});
