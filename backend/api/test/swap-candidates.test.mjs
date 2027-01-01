import assert from "node:assert/strict";
import test from "node:test";
import pg from "pg";
import { counting, context, get, skip } from "./context.mjs";
import { createHandler } from "../src/handler.mjs";

const swap = "/api/forecasts/swap?season=2025/2026&out=p_aaaab2&";
const candidates = swap + "candidates=";
const ids = ["p_aaaab1", "p_zzzzzz", "p_aaaab3", "p_aaaab4", "p_aaaab1"];

test("the simulator rejects malformed candidates before reading even a version", async () => {
  const reads = [];
  const handle = createHandler({ read: async (sql) => { reads.push(sql); return []; } });
  for (const list of ["", "p_aaaab2", "p_aaaab1,", "bad", "p_aaaab1&in=p_aaaab3", "p_aaaab1&candidates=p_aaaab3", Array(21).fill(ids[0]).join(",")]) {
    const response = await handle(new Request("https://api.test" + candidates + list));
    assert.equal(response.status, 400, list);
  }
  assert.deepEqual(reads, []);
});

test("Recruter keeps the simulator's order, repeats, gaps and reasons, and the same prices and birthdays", { skip }, async () => {
  const ask = counting();
  const path = candidates + ids.join(",");
  const first = await ask(path);
  assert.equal(first.status, 200);
  assert.equal(first.statements.length, 4);
  const { swaps, sheets } = first.body;
  assert.equal(swaps.length, ids.length);
  for (const [i, id] of ids.entries()) {
    const one = await ask(swap + "in=" + id);
    if (one.status === 404) assert.equal(swaps[i], null);
    else {
      assert.equal(one.status, 200);
      const { reason, model, estimate } = one.body;
      assert.deepEqual(swaps[i], { in: { id }, ...(reason ? { reason } : {
        estimate: { pointsPerSeason: estimate.pointsPerSeason }, model: { error: model.error, eloPerUnit: model.eloPerUnit },
      }) });
    }
    const profile = await ask("/api/players/" + id);
    const sheet = sheets.find((s) => s.id === id);
    if (profile.status === 404) assert.equal(sheet, undefined);
    else {
      assert.equal(profile.status, 200);
      const { birth_date, market_value_eur } = profile.body.data;
      assert.deepEqual(sheet, { id, birth_date: birth_date ?? null, market_value_eur: market_value_eur ?? null });
    }
  }
  const headers = { "if-none-match": first.etag };
  const again = await ask(path, headers);
  assert.deepEqual([again.status, again.statements.length], [304, 1]);
  assert.equal((await ask(candidates + [...ids].reverse().join(","), headers)).status, 200);
  assert.equal((await ask(swap + "in=" + ids[0], headers)).status, 200);
  const absent = await ask(path.replace("2025/2026", "2024/2025"));
  assert.deepEqual(absent.body.swaps, ids.map(() => null));
  assert.deepEqual(absent.body.sheets, sheets);
  const roles = await ask(candidates + "p_aaaab3,p_aaaab4,p_zzzzzz");
  assert.deepEqual(roles.body.swaps.map((s) => s?.reason), ["goalkeeper", "role", undefined]);
  assert.ok(!roles.statements.some((sql) => sql.includes("api.team_league_matches")));
});

test("swaps resolve retired ids without dropping peers when a candidate resolves to the outgoing player", { skip }, async (t) => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    await db.query(`INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
      VALUES ('player','pitchapi','p_old52a',101,false),('player','pitchapi','p_old52b',102,false)`);
    const ask = counting(), alias = swap.replace("p_aaaab2", "p_old52b");
    const live = (await ask(swap + "in=p_aaaab1")).body;
    await t.test("single", async () => {
      const single = await ask(alias + "in=p_old52a");
      assert.equal(single.status, 200);
      assert.deepEqual(single.body, { ...live, out: { ...live.out, id: "p_old52b" }, in: { ...live.in, id: "p_old52a" } });
    });
    await t.test("shortlist", async () => {
      const { swaps, sheets } = (await ask(alias + "candidates=p_aaaab1,p_old52a,p_zzzzzz,p_old52a")).body;
      assert.deepEqual(swaps.map(s => s?.in.id), ["p_aaaab1", "p_old52a", undefined, "p_old52a"]);
      assert.deepEqual(sheets.map(s => s.id), ["p_aaaab1", "p_old52a", "p_old52a"]);
      assert.deepEqual(swaps[1].estimate, { pointsPerSeason: live.estimate.pointsPerSeason });
      assert.deepEqual(swaps[3], swaps[1]);
    });
    for (const [path, retired] of [[swap, "p_old52b"], [alias, "p_aaaab2"]]) {
      await t.test("same player via " + retired, async () => {
        const reply = await ask(path + "candidates=p_aaaab1," + retired);
        assert.equal(reply.status, 200);
        assert.equal(reply.body.swaps.length, 2);
        assert.deepEqual(reply.body.swaps[0].estimate, { pointsPerSeason: live.estimate.pointsPerSeason });
        assert.equal(reply.body.swaps[1], null);
        assert.equal((await ask(path + "in=" + retired)).status, 404);
      });
    }
    assert.equal((await ask(swap + "in=p_aaaab2")).status, 400);
  } finally { await db.end(); }
});

test("a canceled fixture cannot add a game or an opponent to a swap, a scheduled game still counts", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    const path = swap + "in=p_aaaab1";
    const before = (await get(path)).body;
    const inserted = await db.query(`INSERT INTO core.matches(id,competition_season_id,season_id,source,status,
        home_team_id,away_team_id,match_date,kickoff_at)
      SELECT 97600 + n,1,2025,'pitchapi','canceled',2,p.team_id,DATE '2025-11-01' + n,
        TIMESTAMPTZ '2025-11-01 15:00Z' + n * INTERVAL '1 day'
      FROM (SELECT team_id FROM agg.team_power WHERE season_id=2025 AND scope='clubs' AND team_id>4 LIMIT 1) p,
        generate_series(1,10) n`);
    assert.equal(inserted.rowCount, 10);
    assert.deepEqual((await get(path)).body, before);
    await db.query("UPDATE core.matches SET status='not_started' WHERE id=97601");
    assert.equal((await get(path)).body.club.league.matches, before.club.league.matches + 1);
  } finally {
    await db.query("DELETE FROM core.matches WHERE id BETWEEN 97601 AND 97610");
    await db.end();
  }
});

test("a corrected price invalidates the group but leaves a single swap's tag alone", { skip }, async () => {
  const base = swap.replace("p_aaaab2", "p_aaaab1");
  const path = base + "candidates=p_aaaab2,p_aaaab3", one = base + "in=p_aaaab2";
  const before = await get(path), single = await get(one);
  assert.equal(before.response.status, 200);
  const old = before.body.sheets.find((s) => s.id === "p_aaaab2");
  assert.equal(old.market_value_eur, 15000000);
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  const price = (value) => db.query(
    "UPDATE core.player_market_values SET value_eur=$1 WHERE player_id=102 AND source='transfermarkt' AND valued_at='2026-06-02'", [value],
  );
  await db.connect();
  try {
    await price(0);
    const after = await get(path, { "if-none-match": before.response.headers.get("etag") });
    assert.equal(after.response.status, 200);
    assert.deepEqual(after.body.sheets.find((s) => s.id === "p_aaaab2"), { ...old, market_value_eur: 0 });
    assert.deepEqual(after.body.swaps, before.body.swaps);
    assert.equal((await get(one, { "if-none-match": single.response.headers.get("etag") })).response.status, 304);
  } finally {
    await price(old.market_value_eur);
    await db.end();
  }
});

test("twenty candidates read only their profiles and two seasons of totals, without a spill", { skip }, async () => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  try {
    await db.query(`
      INSERT INTO core.players(id,name,birth_date)
        SELECT i,'Candidate '||i,'1993-01-01'::date+i%3500 FROM generate_series(40000,44999) i;
      INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
        SELECT i,'2025-06-02',i*100,'transfermarkt','2025-07-06' FROM generate_series(40000,44999) i;
      INSERT INTO agg.player_power(season_id,player_id,role,team_id,matches,minutes,total,rate,eligible,run_id,own_total,level_total)
        SELECT season,i,'centre_forward',1,29,2160,1.235,.123,false,(SELECT max(run_id) FROM agg.player_power WHERE season_id=2025),
               (i%9-4)*16.5,-.15 FROM generate_series(40000,44999) i,generate_series(2024,2025) season;
      ANALYZE core.players; ANALYZE core.player_market_values; ANALYZE agg.player_power;
    `);
    const picks = Array.from({ length: 20 }, (_, i) => "p_v00" + (40000 + i * 137));
    const queries = [];
    const read = (sql, args, opts) => {
      if (sql.includes("api.player_profiles") || sql.includes("api.player_own_totals") || sql.includes("api.team_league_matches"))
        queries.push([sql, args, opts]);
      return context.reader.read(sql, args, opts);
    };
    const handler = createHandler({ read, versions: { strict: true } });
    const answer = await handler(new Request("https://api.test" + candidates + picks.join(",")));
    assert.equal(answer.status, 200);
    const { swaps, sheets } = await answer.json();
    assert.deepEqual(swaps.map((s) => s?.in.id), picks);
    const points = swaps.map((s) => s.estimate?.pointsPerSeason);
    assert.ok(points.every(Number.isFinite));
    assert.ok(Math.min(...points) < 0 && Math.max(...points) > 0);
    assert.ok(new Set(points).size < points.length);
    assert.equal(sheets.length, 20);
    assert.equal(queries.length, 3);
    for (const [sql, args, opts] of queries) {
      const [report] = await context.reader.read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, args, opts);
      const root = report["QUERY PLAN"][0].Plan;
      assert.equal(root["Temp Written Blocks"], 0);
      const walk = (n) => [n, ...(n.Plans || []).flatMap(walk)];
      for (const n of walk(root).filter((node) => node["Actual Loops"])) {
        const table = n["Relation Name"];
        if (table?.match(/_s\d{4}$/)) assert.match(table, /_s202[45]$/);
        if (["players", "player_power", "player_market_values"].includes(table)) {
          assert.match(n["Node Type"], /Index/);
          assert.ok((n["Actual Rows"] + (n["Rows Removed by Filter"] || 0)) * n["Actual Loops"] <= 42, table);
        }
      }
    }
    const expected = [];
    for (const id of picks) {
      const { body: one } = await get(swap + "in=" + id);
      const { body: { data } } = await get("/api/players/" + id);
      expected.push({ id, points: one.estimate.pointsPerSeason, price: data.market_value_eur, birth: data.birth_date });
    }
    const actual = swaps.map(({ in: { id }, estimate }) => {
      const { market_value_eur, birth_date } = sheets.find((s) => s.id === id);
      return { id, points: estimate.pointsPerSeason, price: market_value_eur, birth: birth_date };
    });
    const delta = await context.reader.read(`WITH a AS (SELECT value FROM jsonb_array_elements($1::jsonb)),
      b AS (SELECT value FROM jsonb_array_elements($2::jsonb))
      (TABLE a EXCEPT ALL TABLE b) UNION ALL (TABLE b EXCEPT ALL TABLE a)`, [JSON.stringify(actual), JSON.stringify(expected)]);
    assert.deepEqual(delta, []);
  } finally { await db.end(); }
});
