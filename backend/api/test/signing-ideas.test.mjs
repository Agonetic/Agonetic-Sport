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

  await t.test("a stale example reads current prices without a price lookup for every player", async (t) => {
    const path = "/api/forecasts/signing-example";
    const kept = Array.from({ length: 40 }, (_, i) => 51997-i);
    await x("UPDATE agg.signing_models SET payload=jsonb_set(payload,'{ideas}',$1::jsonb)",
      [JSON.stringify({ asOf:"2025-09-06", players:kept })]);
    // Nine expensive clubs, a teammate with a better price, a disputed key,
    // a merged player and an outsider missing from the stale shortlist.
    await x(`INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
      SELECT i,'2025-09-07',120000000+(i-51958)*1000,'transfermarkt','2025-09-07'
      FROM generate_series(51958,52000) i;
      INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
      VALUES (51597,'2025-09-07',121000000,'transfermarkt','2025-09-07'),
             (41051,'2025-09-07',170000000,'transfermarkt','2025-09-07'),
             (41052,'2025-09-07',190000000,'transfermarkt','2025-09-07'),
             (41052,'2025-09-08',0,'transfermarkt','2025-09-08'),
             (41053,'2025-09-07',120031000,'transfermarkt','2025-09-07');
      ANALYZE core.player_market_values`);
    const proof = async (label, { withoutHashJoin = false } = {}) => {
      const current = await ask(path);
      assert.equal(current.status, 200);
      const [sql, ...rest] = current.statements.filter((q) => q.includes("api.signing_players") && !q.includes("'ideas'"));
      assert.ok(sql && !rest.length);
      const held = await ask(path, { "if-none-match": current.etag });
      assert.equal(held.status, 304);
      assert.equal(held.statements.length, 1);
      const marks = () => x("SELECT xmin::text,payload, (SELECT count(*) FROM ops.signing_idea_changes) AS writes FROM agg.signing_models");
      const state = (await marks()).rows;
      await x("BEGIN READ ONLY; SET LOCAL ROLE vega_read; SET LOCAL jit=off; SET LOCAL work_mem='4MB'; SET LOCAL random_page_cost=1.1; SET LOCAL max_parallel_workers_per_gather=0");
      let planNow;
      try {
        // Exercise the non-hash plan selected at market scale on a smaller fixture.
        if (withoutHashJoin) await x("SET LOCAL enable_hashjoin=off");
        planNow = (await plan(sql)).Plan;
        const want = (await x(previous)).rows;
        assert.deepEqual((await x(sql)).rows, want);
        const delta = await x(`WITH expected AS (${previous}), got AS (${sql})
          (TABLE got EXCEPT ALL TABLE expected) UNION ALL (TABLE expected EXCEPT ALL TABLE got)`);
        assert.equal(delta.rowCount, 0);
        assert.equal(planNow["Temp Written Blocks"], 0);
        assert.deepEqual([current.body.player?.name, ...current.body.ideas.map(p => p.name)], want.map(p=>p.name));
      } finally { await x("ROLLBACK"); }
      assert.deepEqual((await marks()).rows, state);
      const reads = planNow["Shared Hit Blocks"] + planNow["Shared Read Blocks"];
      const prices = [], scans = [], ranges = [];
      const visit = n => {
        if (n["Relation Name"]==="player_market_values") {
          prices.push(n["Actual Loops"]);
          if (n["Index Name"]==="signing_price_range" && n["Actual Loops"]>0) {
            ranges.push((n["Actual Rows"]+(n["Rows Removed by Filter"] ?? 0))*n["Actual Loops"]);
          }
          if (n["Actual Loops"]>0) scans.push([n["Node Type"], n["Rows Removed by Filter"] ?? 0]);
        }
        n.Plans?.forEach(visit);
      };
      visit(planNow);
      t.diagnostic(label+" "+JSON.stringify({ reads, prices, ranges }));
      return { reads, prices, scans, ranges, current };
    };
    const first = await proof("outsider");
    assert.equal(first.current.body.player.name, "Player 41051");
    await t.test("the read role can only get current eligible players from the price range", async () => {
      await x("BEGIN READ ONLY; SET LOCAL ROLE vega_read");
      try {
        const players = await x("SELECT * FROM api.signing_price_candidates ORDER BY player_key");
        assert.deepEqual(players.fields.map(f=>f.name), ["player_key","team_key","market_value_eur","elo"]);
        assert.ok(players.rows.some(p=>Number(p.player_key)===41051));
        assert.ok(!players.rows.some(p=>[41052,51987,51998,51999,52000].includes(Number(p.player_key))));
        const delta = await x(`SELECT * FROM api.signing_price_candidates EXCEPT ALL
          SELECT player_key,team_key,market_value_eur,data->>'elo' FROM api.signing_players`);
        assert.equal(delta.rowCount, 0);
      } finally { await x("ROLLBACK"); }
      // The reader cannot even resolve names in private schemas. Inspect
      // the grants from the fixture owner without granting any new rights.
      const access = await x(`SELECT has_table_privilege('vega_read','api.signing_price_candidates','UPDATE, INSERT, DELETE') OR
        has_table_privilege('vega_read','core.player_market_values','SELECT') OR
        has_table_privilege('vega_read','core.provider_ids','SELECT') OR
        has_table_privilege('vega_read','ops.provider_links','SELECT') AS leaked`);
      assert.equal(access.rows[0].leaked, false);
    });
    await x("UPDATE core.player_market_values SET value_eur=0 WHERE player_id=41051 AND valued_at='2025-09-07'");
    const refreshed = await ask(path, { "if-none-match": first.current.etag });
    assert.equal(refreshed.status, 200);
    assert.equal(refreshed.body.player.name, "Player 51597");
    await proof("new zero");
    // Omitted observations remain eligible. The latest one can be a new leader.
    await x("UPDATE core.player_market_values SET value_eur=180000000, absent_since='2025-09-10' WHERE player_id=41053 AND valued_at='2025-09-07'");
    assert.equal((await proof("returned")).current.body.player.name, "Player 41053");
    // A broad tie defeats any useful bound. Ranking still uses the full eligible set.
    await x(`INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
      SELECT i,'2025-09-09',200000000,'transfermarkt','2025-09-09'
      FROM generate_series(40000,51999) i`);
    await proof("ties");
    await x("UPDATE agg.signing_models SET payload=jsonb_set(payload,'{ideas,players}','[41051,41053]')");
    await proof("fewer than nine");
    assert.ok(first.prices.length && Math.max(...first.prices)<256, "avoid a valuation index probe for each player during an import");
    assert.ok(first.reads < now.Plan["Shared Hit Blocks"] / 2);

    // Few high observations in a long price history. At the index boundary a
    // tie from an unlisted club can win. One euro below it all clubs must run.
    await x("UPDATE agg.signing_models SET payload=jsonb_set(payload,'{ideas,players}',$1::jsonb)", [JSON.stringify(kept)]);
    await x(`UPDATE core.player_market_values SET value_eur=value_eur/10;
      UPDATE core.player_market_values SET value_eur=25000000
      WHERE valued_at='2025-09-09' AND (player_id BETWEEN 51958 AND 51970 OR player_id=41051);
      ANALYZE core.player_market_values`);
    const edge = await proof("at boundary");
    assert.equal(edge.current.body.player.name, "Player 41051");
    // With many provider identities, plans ordered by player can walk the entire
    // valuation history just to join the disputed keys. The winners do not change.
    await x(`INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
        SELECT 'player','opta','pl'||i,i,true FROM generate_series(40000,57999) i;
      UPDATE ops.provider_links SET quarantined_at='2025-09-10'
        WHERE provider='transfermarkt' AND entity_type='player' AND entity_id BETWEEN 57400 AND 57999;
      UPDATE core.player_market_values SET value_eur=25000000
        WHERE source='transfermarkt' AND player_id BETWEEN 42000 AND 42310 AND valued_at<'2025-08-01';
      ANALYZE core.player_market_values; ANALYZE core.provider_ids; ANALYZE ops.provider_links`);
    const mixed = await proof("both providers and more disputed keys", { withoutHashJoin: true });
    assert.deepEqual(mixed.current.body, edge.current.body);
    assert.ok(mixed.scans.length && mixed.scans.every(([kind,removed]) => kind!=="Seq Scan" && removed<256),
      "do not walk old prices in player order when checking disputed keys");
    await x("UPDATE core.player_market_values SET value_eur=24999999 WHERE value_eur=25000000");
    const below = await proof("below boundary");
    assert.equal(below.current.body.player.name, "Player 41051");
    assert.ok(edge.scans.every(([kind,removed]) => kind!=="Seq Scan" && removed<256),
      "do not walk all historical prices to find the few high ones");
    assert.ok(Math.max(...edge.prices)<256);
    assert.ok(Math.max(...below.prices)>10000);
    // At a widespread tie, bound the raw observations before inspecting
    // their owners. No arbitrary subset of tied players may decide a rank.
    await x("UPDATE core.player_market_values SET value_eur=25000000; ANALYZE core.player_market_values");
    const allTied = await proof("every observation at the index boundary");
    assert.deepEqual(allTied.ranges, [8193]);
    assert.ok(Math.max(...allTied.prices)>10000);
    assert.equal((await x("SELECT * FROM api.signing_price_candidates")).rowCount, 0);
  });
});
