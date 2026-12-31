// The day's analysis needs each whole curve for later selection, including after going offline.
import test from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { createHandler } from "../src/handler.mjs";
import { LIVE_SQL } from "../src/routes/rankings.mjs";
import { context, counting, skip } from "./context.mjs";

const route = "/api/forecasts/live?";
const path = (ids) => route + new URLSearchParams({ matches: ids.join() });
const played = ["m_xtime3", "m_stop90", "m_shoot2", "m_xtime1", "m_shoot1", "m_xtime2"];

test("a group refuses bad, repeated or excessive ids and mixed parameters before any statement", async () => {
  const calls = [];
  const handle = createHandler({ read: async (sql) => (calls.push(sql), []) });
  const tooMany = Array.from({ length: 17 }, (_, i) => "m_v" + String(i).padStart(7, "0"));
  for (const bad of [[], [played[0]], [...played, ""], [...played, played[1]], [...played, "t_aaaaa1"], tooMany])
    assert.equal((await handle(new Request("https://api.test" + path(bad)))).status, 400, bad.join());
  for (const more of ["match=m_aaaaa1", "matches=m_aaaaa1", "generation=1", "extra=yes"])
    assert.equal((await handle(new Request("https://api.test" + path(played) + "&" + more))).status, 400);
  assert.deepEqual(calls, []);
});

test("curves of two seasons, two public ids for one match, delayed status and missing models", { skip }, async () => {
  const ask = counting();
  const finished = [...played, "m_aaaaa1", "m_v0000001"];
  const first = await ask(path(finished));
  assert.equal(first.status, 200);
  assert.equal(first.statements.length, 2);
  assert.equal(first.cache, (await ask(route + "match=m_aaaaa1")).cache);
  const held = await ask(path(finished), { "if-none-match": first.etag });
  assert.deepEqual([held.status, held.etag, held.statements.length], [304, first.etag, 1]);
  const head = await ask(path(finished), {}, "HEAD");
  assert.deepEqual([head.status, head.body, head.etag], [200, null, first.etag]);

  const ids = [...finished, "m_live91", "m_aaaaa6", "m_zzzzzz"];
  const group = await ask(path(ids), { "if-none-match": first.etag });
  assert.deepEqual([group.status, group.statements.length], [200, 2]);
  assert.equal(group.cache, (await ask(route + "match=m_live91")).cache);
  assert.deepEqual(Object.keys(group.body.matches), ids);
  for (const id of ids) {
    const single = await ask(route + "match=" + id);
    assert.equal(single.status, id === "m_zzzzzz" ? 404 : 200);
    assert.deepEqual(group.body.matches[id], single.status === 404 ? null : single.body, id);
  }
  const owner = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await owner.connect();
  try {
    const versions = async () => (await owner.query("SELECT id, xmin, updated_at FROM core.matches ORDER BY id")).rows;
    const before = await versions();
    assert.deepEqual((await ask(path(ids))).body, group.body);
    assert.deepEqual(await versions(), before);
    await owner.query("BEGIN; DELETE FROM agg.inplay_models; SET LOCAL ROLE vega_read");
    const read = async (sql, args) => (await owner.query(sql, args)).rows;
    const handle = createHandler({ read, mediaBase: "https://media.test/", versions: { strict: true } });
    const noModel = await handle(new Request("https://api.test" + path(ids), { headers: { "if-none-match": group.etag } }));
    assert.equal(noModel.status, 200);
    assert.deepEqual((await noModel.json()).matches, Object.fromEntries(ids.map((id) => [id, null])));
    assert.equal((await handle(new Request("https://api.test" + route + "match=m_aaaaa1"))).status, 404);
  } finally {
    await owner.query("ROLLBACK");
    await owner.end();
  }
});

test("the grouped statement returns exactly the single rows and prunes the other seasons", { skip }, async () => {
  const ids = [...played, "m_zzzzzz"];
  const result = await counting()(path(ids));
  assert.equal(result.status, 200);
  const sql = result.statements[1];
  // PostgreSQL's json column has no equality operator. Compare entire rows as jsonb, keeping event order.
  const diff = await context.reader.read(`WITH singles AS (
      SELECT id, to_jsonb(s) AS record FROM unnest($1::text[]) r(id)
      CROSS JOIN LATERAL (${LIVE_SQL.replace("$1", "r.id")}) s
    ), grouped AS (
      SELECT q.requested, to_jsonb(q) - 'requested' AS record FROM (${sql}) q
    )
    (TABLE singles EXCEPT ALL TABLE grouped) UNION ALL (TABLE grouped EXCEPT ALL TABLE singles)`, [ids]);
  assert.deepEqual(diff, []);
  const [{ "QUERY PLAN": [{ Plan }] }] = await context.reader.read(`EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ${sql}`, [ids]);
  const nodes = (p) => [p, ...(p.Plans ?? []).flatMap(nodes)];
  assert.equal(Plan["Temp Written Blocks"], 0);
  assert.equal(Plan["Actual Rows"], played.length);
  const scans = nodes(Plan).filter((n) => n["Actual Loops"] && n["Relation Name"]);
  const partitions = scans.filter((n) => /^(match_events|match_momentum|shots)/.test(n["Relation Name"]));
  assert.ok(partitions.some((n) => n["Relation Name"].startsWith("match_events")));
  assert.ok(partitions.some((n) => n["Relation Name"].startsWith("shots")));
  for (const n of partitions) {
    assert.match(n["Relation Name"], /_s2023$/);
    assert.ok(n["Actual Loops"] <= played.length);
  }
});
