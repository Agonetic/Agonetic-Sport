/** A roster or price update makes the stored shortlist stale during a provider import. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import pg from "pg";
import { counting, skip } from "./context.mjs";

const { model, players, clubs } = JSON.parse(readFileSync(new URL("../../tests/fixtures/signing_pairs.json", import.meta.url), "utf8"));
const previous = `SELECT x.* FROM (
    SELECT DISTINCT ON (p.team_key) p.* FROM api.signing_players p
    WHERE NOT p.data->'league' <@ (SELECT jsonb_agg(DISTINCT c.data->'league') FROM api.signing_clubs c)
    ORDER BY p.team_key, p.market_value_eur DESC NULLS LAST, p.player_key) x
  ORDER BY x.market_value_eur DESC NULLS LAST, (x.data->>'elo')::float8 DESC, x.player_key LIMIT 9`;

test("the public example ranks the full market without sorting every player's profile", { skip }, async (t) => {
  const db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  t.after(() => db.end());
  const x = db.query.bind(db);
  await x("INSERT INTO agg.signing_runs(as_of,players,clubs) VALUES ('2025-09-06',12001,2)");
  await x("INSERT INTO agg.signing_models(id,version,as_of,arrivals,priced,payload) VALUES (41,'signing-v1','2025-09-01',900,700,$1)", [model]);
  await x("INSERT INTO agg.signing_clubs(team_id,data) VALUES (1,$1),(2,$2)", [{ ...clubs.strong, league: 1 }, { ...clubs.weak, league: 1 }]);
  await x("INSERT INTO core.teams(id,name) SELECT i,'Club '||i FROM generate_series(40000,40399) i");
  await x("INSERT INTO core.players(id,name) SELECT i,'Player '||i FROM generate_series(40000,57999) i");
  await x("UPDATE core.players SET merged_into=51996 WHERE id=51987");
  await x(`INSERT INTO agg.signing_players(player_id,data)
     SELECT i,$1::jsonb||jsonb_build_object('club',40000+i%400,'league',CASE WHEN i=52000 THEN 1 ELSE 9301 END)
     FROM generate_series(40000,52000) i`, [players.forward]);
  // A contested key blocks both the reported player and the current owner. Unrelated prices stay eligible.
  await x(`INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
     SELECT 'player','transfermarkt',i::text,i,true FROM generate_series(40000,57999) i WHERE i<>51999`);
  await x(`INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
     SELECT 'player','transfermarkt',i::text,CASE WHEN i=51998 THEN 51999 ELSE i END,
            'candidate',CASE WHEN i=51998 OR i%499=0 THEN '2025-09-01'::timestamptz END
     FROM generate_series(40000,57999) i WHERE i<>51999`);
  await x(`INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
     SELECT i,'2025-08-01'::date - 60*n,CASE WHEN n>0 THEN 110000000 ELSE 1000*i END,'transfermarkt','2025-08-02'
     FROM generate_series(0,10) n, generate_series(40000,57999) i WHERE i%400<>5 AND n<=10-i%5`);
  await x("ANALYZE");
  const ask = counting();
  const example = await ask("/api/forecasts/signing-example");
  assert.equal(example.status, 200);
  assert.equal(example.body.player.name, "Player 51997");
  assert.equal(example.body.ideas.length, 8);
  const full = example.statements.filter((q) => q.includes("api.signing_players") && !q.includes("'ideas'"));
  assert.equal(full.length, 1);
  await x("BEGIN READ ONLY; SET LOCAL ROLE vega_read; SET LOCAL jit=off; SET LOCAL work_mem='4MB'; SET LOCAL random_page_cost=1.1; SET LOCAL max_parallel_workers_per_gather=0");
  const query = full[0];
  const plan = async (q) => (await x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + q)).rows[0]["QUERY PLAN"][0];
  const old = await plan(previous), now = await plan(query);
  for (const [label, p] of [["prior", old], ["current", now]]) {
    t.diagnostic(label + " " + JSON.stringify({ planning: p["Planning Time"], time: p["Execution Time"],
      blocks: p.Plan["Shared Hit Blocks"] + p.Plan["Shared Read Blocks"], temp: p.Plan["Temp Written Blocks"] }));
  }
  assert.deepEqual((await x(query)).rows, (await x(previous)).rows);
  const diff = await x(`WITH prior AS (${previous}), actual AS (${query})
    (TABLE prior EXCEPT ALL TABLE actual) UNION ALL (TABLE actual EXCEPT ALL TABLE prior)`);
  assert.equal(diff.rowCount, 0);
  assert.equal(now.Plan["Temp Written Blocks"], 0);
  await x("ROLLBACK");
});
