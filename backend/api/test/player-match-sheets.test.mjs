// The same public sheets as the match page, including missing coverage, aliases and order.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { context, counting, get, skip } from "./context.mjs";
import { createHandler } from "../src/handler.mjs";

const ids = ["m_aaaaa3", "m_v0000001", "m_aaaaa5", "m_aaaaa1", "m_aaaaa2", "m_zzzzzz"];
const path = (family, list = ids) => '/api/matches/' + family + '?ids=' + list.join();
let db;
before(async () => {
  if (skip) return;
  db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  await db.query("UPDATE core.match_coverage SET lineups='ok' WHERE season_id=2025 AND match_id IN (1,3,5)");
});
after(() => db?.end());

test("only two to twenty distinct native ids and no other parameters, before any read", async () => {
  let queries = 0;
  const handle = createHandler({ read: async () => { queries++; return []; } });
  for (const family of ["lineups", "events"]) {
    for (const query of ["", "?ids=", "?ids=m_aaaaa1", "?ids=m_aaaaa1,x", "?ids=m_aaaaa1,m_aaaaa1", "?ids=m_aaaaa1,m_aaaaa2&ids=",
      "?ids=m_aaaaa1,m_aaaaa2&limit=5", "?ids=" + Array.from({ length: 21 }, (_, i) => "m_" + String(i).padStart(6, "0")).join()]) {
      const r = await handle(new Request('https://api.test/api/matches/' + family + query));
      assert.equal(r.status, 400, family + query);
    }
  }
  assert.equal(queries, 0);
});

test("the two MiB limit applies before either GET or HEAD can receive an entity tag", async () => {
  const name = "x".repeat(1024 * 1024);
  const list = ["m_aaaaa1", "m_aaaaa3"];
  const handle = createHandler({ read: async (sql) => {
    if (sql.includes("api.data_version")) return [{ version: "1" }];
    if (sql.includes("api.match_detail_fixtures"))
      return list.map((id, i) => ({ id, requested: id, match_id: i, season_id: 2025, status: "finished",
        home_name: name, lineups: "ok", events: "ok" }));
    return list.map((_, i) => ({ match_id: i, teams: [], players: [], events: [{ player_id: "p_aaaab1", player_name: name }] }));
  } });
  for (const section of ["lineups", "events"]) {
    for (const method of ["GET", "HEAD"]) {
      const r = await handle(new Request("https://api.test" + path(section, list), { method, headers: { "if-none-match": "*" } }));
      assert.equal(r.status, 413, section + " " + method);
      assert.match(r.headers.get("cache-control"), /no-store/);
      assert.equal(r.headers.get("etag"), null);
      if (method === "GET") assert.equal((await r.json()).error.code, "PAGE_TOO_LARGE");
      else assert.equal(await r.text(), "");
    }
  }
});

for (const family of ["lineups", "events"]) {
  test(family + ": full per-id answers, conditional reads and least stable freshness", { skip }, async () => {
    const ask = counting();
    assert.equal((await get("/api/dashboard/manifest")).body.capabilities.matchSheets, 20);
    const group = await ask(path(family));
    assert.deepEqual([group.status, group.statements.length], [200, 3]);
    assert.deepEqual(Object.keys(group.body.data), ids);
    assert.match(group.cache, /max-age=0, s-maxage=15/);
    for (const id of ids) {
      const single = await ask('/api/matches/' + id + '/' + family);
      if (single.status === 404) assert.deepEqual(group.body.data[id], { error: single.body.error });
      else {
        const canonical = single.body.data.match_id;
        assert.deepEqual(group.body.data[id], { ...single.body, ...(canonical !== id && { aliasOf: canonical }) });
      }
    }
    const head = await ask(path(family), {}, "HEAD");
    assert.deepEqual([head.status, head.body, head.etag, head.cache], [200, null, group.etag, group.cache]);
    const fresh = await ask(path(family), { "if-none-match": group.etag });
    assert.deepEqual([fresh.status, fresh.etag, fresh.cache, fresh.statements.length], [304, group.etag, group.cache, 1]);
    const older = await ask(path(family, ["m_aaaaa1", "m_aaaaa3"]), { "if-none-match": group.etag });
    assert.equal(older.status, 200);
    assert.match(older.cache, /s-maxage=3600/);
    const recent = await ask(path(family, ["m_aaaaa1", "m_aaaaa5"]));
    assert.match(recent.cache, /s-maxage=120/);
  });
}

test("a merged side and its own goal retain the match page's team ids", { skip }, async () => {
  const ask = counting();
  const list = ["m_aaaaa1", "m_aaaaa3"];
  await db.query("UPDATE core.teams SET merged_into=4 WHERE id=1");
  try {
    for (const section of ["lineups", "events"]) {
      const group = await ask(path(section, list));
      for (const id of list) assert.deepEqual(group.body.data[id], (await ask("/api/matches/" + id + "/" + section)).body);
      if (section === "events") {
        assert.equal(group.body.data.m_aaaaa3.data.events.find((e) => e.is_own_goal).team_id, "t_aaaaa4");
        assert.ok(group.body.data.m_aaaaa1.data.events.some((e) => e.team_id === "t_aaaaa4"));
      }
    }
  } finally {
    await db.query("UPDATE core.teams SET merged_into=NULL WHERE id=1");
  }
});

test("the roster may use a club alias while the match already uses the retained club", { skip }, async () => {
  const ask = counting();
  const list = ["m_aaaaa1", "m_aaaaa3"];
  const one = "/api/matches/m_aaaaa1/lineups";
  const expected = (await ask(one)).body;
  assert.ok(expected.data.home.starters.length);
  const move = async (before, after) => {
    for (const table of ["lineups", "lineup_players"])
      await db.query(`UPDATE core.${table} SET team_id=$2 WHERE season_id=2025 AND match_id=1 AND team_id=$1`, [before, after]);
  };
  await db.query("UPDATE core.teams SET merged_into=1 WHERE id=4");
  try {
    await move(1, 4);
    assert.deepEqual((await ask(one)).body, expected);
    assert.deepEqual((await ask(path("lineups", list))).body.data.m_aaaaa1, expected);
    // Both sides now point at the same club. Assigning the players to either would be guesswork.
    await db.query("UPDATE core.teams SET merged_into=1 WHERE id=(SELECT away_team_id FROM core.matches WHERE id=1)");
    const sheet = (await ask(one)).body.data;
    assert.equal(sheet.home, undefined);
    assert.equal(sheet.away, undefined);
  } finally {
    await move(4, 1);
    await db.query("UPDATE core.teams SET merged_into=NULL WHERE id=4 OR id=(SELECT away_team_id FROM core.matches WHERE id=1)");
  }
});

test("the roster may already belong to the kept club while the fixture keeps its former id", { skip }, async () => {
  const ask = counting();
  const list = ["m_aaaaa1", "m_aaaaa3"];
  const one = "/api/matches/m_aaaaa1/lineups";
  await db.query("UPDATE core.teams SET merged_into=4 WHERE id=1");
  const move = async (before, after) => {
    for (const table of ["lineups", "lineup_players"])
      await db.query(`UPDATE core.${table} SET team_id=$2 WHERE season_id=2025 AND match_id=1 AND team_id=$1`, [before, after]);
  };
  try {
    const expected = (await ask(one)).body;
    assert.ok(expected.data.home.starters.length);
    await move(1, 4);
    await db.query("UPDATE core.lineups SET side='away' WHERE season_id=2025 AND match_id=1 AND team_id=4");
    assert.deepEqual((await ask(one)).body, expected);
    assert.deepEqual((await ask(path("lineups", list))).body.data.m_aaaaa1, expected);
    // A previous import left an empty header under the fixture's original identifier.
    await db.query("INSERT INTO core.lineups(season_id, match_id, team_id, side) VALUES(2025,1,1,'home')");
    assert.deepEqual((await ask(one)).body, expected);
    assert.deepEqual((await ask(path("lineups", list))).body.data.m_aaaaa1, expected);
    // A surviving bench player does not make the older sheet the starting eleven.
    const bench = await db.query(`INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter)
      SELECT 2025,1,1,p.id,false FROM core.players p
      WHERE NOT EXISTS (SELECT 1 FROM core.lineup_players l WHERE l.season_id=2025 AND l.match_id=1 AND l.player_id=p.id)
      LIMIT 1 RETURNING player_id`);
    assert.equal(bench.rowCount, 1);
    assert.deepEqual((await ask(one)).body, expected);
    assert.deepEqual((await ask(path("lineups", list))).body.data.m_aaaaa1, expected);
  } finally {
    await db.query(`DELETE FROM core.lineup_players WHERE season_id=2025 AND match_id=1 AND team_id=1
      AND EXISTS (SELECT 1 FROM core.lineups WHERE season_id=2025 AND match_id=1 AND team_id=4)`);
    await db.query("DELETE FROM core.lineups WHERE season_id=2025 AND match_id=1 AND team_id=1 AND formation IS NULL");
    await move(4, 1);
    await db.query("UPDATE core.lineups SET side='home' WHERE season_id=2025 AND match_id=1 AND team_id=1");
    await db.query("UPDATE core.teams SET merged_into=NULL WHERE id=1");
  }
});

test("a name can change without a new match revision, and a revision invalidates the event tag", { skip }, async () => {
  const ask = counting();
  const first = await ask(path("lineups"));
  assert.equal(first.status, 200);
  await db.query("UPDATE core.players SET name = 'Corrected name' WHERE id = 101");
  const next = await ask(path("lineups"), { "if-none-match": first.etag });
  assert.equal(next.status, 200);
  assert.notEqual(next.etag, first.etag);
  assert.equal(next.body.data.m_aaaaa1.data.home.starters.find((p) => p.player_id === "p_aaaab1").name, "Corrected name");
  const before = await ask(path("events"));
  await db.query("UPDATE core.matches SET revision=revision+1 WHERE id=1");
  const after = await ask(path("events"), { "if-none-match": before.etag });
  assert.equal(after.status, 200);
  assert.notEqual(after.etag, before.etag);
});

test("cup and league in different seasons, empty collected events vs missing coverage", { skip }, async () => {
  const ask = counting();
  await db.query("INSERT INTO core.match_coverage(season_id, match_id, events) VALUES (2023,api.internal_id('match','m_xtime1'),'ok') ON CONFLICT (season_id,match_id) DO UPDATE SET events='ok'");
  await db.query("UPDATE core.match_coverage SET events='ok' WHERE season_id=2025 AND match_id=6");
  const mixed = await ask(path("events", ["m_xtime1", "m_aaaaa1", "m_aaaaa6", "m_aaaaa2"]));
  assert.deepEqual([mixed.status, mixed.statements.length], [200, 4]);
  for (const id of ["m_xtime1", "m_aaaaa1", "m_aaaaa6"])
    assert.deepEqual(mixed.body.data[id], (await ask('/api/matches/' + id + '/events')).body);
  assert.deepEqual(mixed.body.data.m_aaaaa6.data.events, []);
  assert.equal(mixed.body.data.m_aaaaa2.error.code, "RESOURCE_NOT_FOUND");
});

function nodes(plan) {
  return [plan, ...(plan.Plans || []).flatMap(nodes)];
}

test("twenty sheets, only the requested matches and season, the single reads' rows in both directions", { skip }, async () => {
  await db.query(`
    INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
      SELECT 900000+i,1,2025,'pitchapi','finished',1,2,'2025-09-01' FROM generate_series(1,500) i;
    INSERT INTO core.match_coverage(season_id,match_id,lineups,events)
      SELECT 2025,900000+i,'ok','ok' FROM generate_series(1,500) i;
    INSERT INTO core.lineups(season_id,match_id,team_id,side,confirmed)
      SELECT 2025,900000+i,1,'home',true FROM generate_series(1,500) i;
    INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter)
      SELECT 2025,900000+i,1,p,p<>104 FROM generate_series(1,500) i CROSS JOIN generate_series(101,104) p;
    INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,player_id)
      SELECT 2025,900000+i,1,n,'yellow_card',10*n,101 FROM generate_series(1,500) i CROSS JOIN generate_series(1,4) n;
    ANALYZE core.matches; ANALYZE core.match_coverage; ANALYZE core.lineups; ANALYZE core.lineup_players; ANALYZE core.match_events;`);
  const read = context.reader.read;
  const list = Array.from({ length: 20 }, (_, i) => "m_v0" + (900001 + i * 10));
  const revisions = async () => (await db.query(`
    SELECT id, xmin, updated_at FROM core.matches WHERE id BETWEEN 900001 AND 900500 ORDER BY id`)).rows;
  const before = await revisions();
  const trace = [];
  const handle = createHandler({ read: (sql, args) => (trace.push([sql, args]), read(sql, args)), versions: { strict: true } });
  for (const family of ["lineups", "events"]) {
    trace.length = 0;
    const url = "https://api.test" + path(family, list);
    const group = await handle(new Request(url));
    assert.deepEqual([group.status, trace.length], [200, 3]);
    const body = await group.json();
    assert.equal(Object.keys(body.data).length, 20);
    const again = await context.handle(new Request(url));
    assert.deepEqual(await again.json(), body);
    assert.deepEqual(await revisions(), before);
    for (const [sql, args] of trace.slice(1)) {
      const [row] = await read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, args);
      const root = row["QUERY PLAN"][0].Plan;
      assert.equal(root["Temp Written Blocks"], 0);
      for (const node of nodes(root)) {
        const name = node["Relation Name"];
        if (!node["Actual Loops"]) continue;
        if (name === "matches") assert.ok(node["Actual Rows"] * node["Actual Loops"] <= 20, "only named fixtures");
        if (/^(match_coverage|lineups|lineup_players|match_events)_/.test(name)) {
          assert.ok(name.endsWith("_s2025"), name);
          assert.ok(node["Actual Rows"] * node["Actual Loops"] <= 80, name);
          assert.notEqual(node["Node Type"], "Seq Scan", name);
        }
      }
    }
    const [sql, args] = trace.at(-1);
    const single = await counting()('/api/matches/' + list[0] + '/' + family);
    const one = single.statements.at(-1).replaceAll("$2", "wanted.id");
    const reference = family === "events" ? `SELECT json_agg(e ORDER BY e.seq) AS events FROM (${one}) e` : one;
    const diff = await read(`WITH expected AS (SELECT wanted.id, to_jsonb(s) AS value FROM unnest($2::int[]) wanted(id)
        CROSS JOIN LATERAL (${reference}) s),
      grouped AS (SELECT g.match_id, to_jsonb(g) - 'match_id' FROM (${sql}) g)
      (TABLE grouped EXCEPT ALL TABLE expected) UNION ALL (TABLE expected EXCEPT ALL TABLE grouped)`, args);
    assert.deepEqual(diff, []);
  }
});
