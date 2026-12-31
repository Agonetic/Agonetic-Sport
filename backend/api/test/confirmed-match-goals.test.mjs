// The same score change can arrive twice, naming different players. Only a
// complete set of scoring shots can distinguish the attributions. Exercise
// the public sheets and the curve through the production read role.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { createHandler } from "../src/handler.mjs";
import { context, counting, skip } from "./context.mjs";

const ids = ["m_dub001", "m_dub002"];
const events = (id) => "/api/matches/" + id + "/events";
const curve = (id) => "/api/forecasts/live?match=" + id;
const sheets = "/api/matches/events?ids=" + ids.join(",");
const curves = "/api/forecasts/live?matches=" + ids.join(",");
let db;
before(async () => {
  if (skip) return;
  db = new pg.Client({ connectionString: process.env.VEGA_V2_API_NODE_TEST_DSN });
  await db.connect();
  for (const [i, id] of ids.entries()) {
    const key = 890001 + i;
    await db.query(`INSERT INTO core.matches(id,competition_season_id,season_id,source,status,
        home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at)
      VALUES ($1,1,2025,'pitchapi','finished',1,2,2,2,'2025-08-03','2025-08-03T19:00:00Z')`, [key]);
    await db.query("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','pitchapi',$1,$2)", [id, key]);
    await db.query("INSERT INTO core.match_coverage(season_id,match_id,events,shots) VALUES (2025,$1,'ok','ok')", [key]);
    // Two real goals in one minute. Two claims for the first away goal and
    // two for the equaliser, which was scored by a home player. On one
    // sheet both claims call it an own goal, on the other only one does.
    await db.query(`INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,minute_added,
      period,player_id,score_home,score_away,is_own_goal,is_penalty) VALUES
      (2025,$1,1,1,'goal',32,0,'first_half',101,0,0,false,false),
      (2025,$1,1,2,'goal',32,0,'first_half',102,1,0,false,true),
      (2025,$1,2,3,'goal',67,0,'second_half',104,2,0,false,false),
      (2025,$1,2,4,'goal',67,0,'second_half',103,2,0,false,false),
      (2025,$1,2,5,'goal',90,6,'second_half',102,2,1,true,false),
      (2025,$1,2,6,'red_card',90,6,'second_half',103,NULL,NULL,NULL,NULL),
      (2025,$1,2,7,'goal',90,6,'second_half',104,2,1,$2,false),
      (2025,$1,2,8,'goal',120,0,'penalties',104,NULL,NULL,false,true)`, [key, i === 1]);
    await db.query(`INSERT INTO core.shots(season_id,match_id,team_id,shot_no,period,minute,minute_added,player_id,
      outcome,situation,is_own_goal) VALUES
      (2025,$1,1,0,'first_half',32,NULL,101,'goal','regular_play',NULL),
      (2025,$1,1,1,'first_half',32,NULL,102,'goal','penalty',false),
      (2025,$1,2,2,'second_half',67,NULL,104,'saved','regular_play',NULL),
      (2025,$1,2,3,'second_half',67,NULL,103,'goal','regular_play',NULL),
      (2025,$1,1,4,'second_half',90,6,102,'goal','regular_play',true),
      (2025,$1,2,5,'penalties',120,NULL,104,'goal','penalty',false)`, [key]);
  }
});
after(() => db?.end());

test("one scorer per score change, including the scorer's club for own goals, across full and grouped sheets", { skip }, async () => {
  const ask = counting();
  const group = await ask(sheets);
  assert.equal(group.status, 200);
  for (const id of ids) {
    const one = await ask(events(id));
    assert.equal(one.status, 200);
    assert.deepEqual(one.body.data.events.map(e => [e.event_type, e.minute, e.minute_added, e.player.id,
      e.team_id, e.is_own_goal, e.score_home, e.score_away]), [
      ["goal", 32, 0, "p_aaaab1", "t_aaaaa1", false, 0, 0],
      ["goal", 32, 0, "p_aaaab2", "t_aaaaa1", false, 1, 0],
      ["goal", 67, 0, "p_aaaab3", "t_aaaaa2", false, 2, 0],
      ["goal", 90, 6, "p_aaaab2", "t_aaaaa1", true, 2, 1],
      ["redcard", 90, 6, "p_aaaab3", "t_aaaaa2", undefined, undefined, undefined],
      ["goal", 120, 0, "p_aaaab4", "t_aaaaa2", false, undefined, undefined],
    ]);
    assert.deepEqual(group.body.data[id], one.body);
    const page = await ask("/api/matches/" + id + "/page");
    assert.equal(page.status, 200);
    assert.deepEqual(page.body.data.parts[events(id)], { status: 200, body: one.body });
    assert.deepEqual(page.body.data.parts[curve(id)], { status: 200, body: (await ask(curve(id))).body });
  }
  assert.equal((await ask(sheets, { "if-none-match": group.etag })).status, 304);
});

test("the prediction credits the other team once, preserves dismissals and ignores shootouts", { skip }, async () => {
  const ask = counting();
  const group = await ask(curves);
  for (const id of ids) {
    const one = await ask(curve(id));
    assert.equal(one.status, 200);
    assert.deepEqual(group.body.matches[id], one.body);
    assert.deepEqual(one.body.events.map(e => [e.kind, e.side, e.minute, e.added]), [
      ["goal", "home", 32, 0], ["goal", "home", 32, 0], ["goal", "away", 67, 0],
      ["goal", "away", 90, 6], ["red", "away", 90, 6],
    ]);
    assert.deepEqual([31, 32, 67, 90].map(t => one.body.points[t].score), [[0, 0], [2, 0], [2, 1], [2, 2]]);
  }
});

test("a shot-only correction invalidates the event and prediction validators", { skip }, async () => {
  const ask = counting();
  const paths = [events(ids[0]), sheets, curve(ids[0]), curves];
  const before = await Promise.all(paths.map(path => counting()(path)));
  await db.query("UPDATE core.shots SET player_id=NULL WHERE season_id=2025 AND match_id=890001 AND shot_no=0");
  try {
    for (const [i, path] of paths.entries()) {
      const after = await ask(path, { "if-none-match": before[i].etag });
      if (path === curve(ids[0])) assert.equal(after.status, 404);
      else {
        assert.equal(after.status, 200, path);
        if (path === curves) assert.equal(after.body.matches[ids[0]], null);
        else assert.equal((path === sheets ? after.body.data[ids[0]] : after.body).data.events.length, 8);
      }
    }
  } finally {
    await db.query("UPDATE core.shots SET player_id=101 WHERE season_id=2025 AND match_id=890001 AND shot_no=0");
  }
});

test("no partial deletion on ambiguous evidence or an inconsistent score progression", { skip }, async () => {
  const ask = counting();
  const update = (table, row, change) =>
    db.query(`UPDATE core.${table} SET ${change} WHERE season_id=2025 AND match_id=890001 AND ${row}`);
  for (const [table, row, change, undo] of [
    ["shots", "shot_no=4", "minute_added=5", "minute_added=6"],
    ["shots", "shot_no=4", "period='extra_time'", "period='second_half'"],
    ["shots", "shot_no=4", "team_id=2", "team_id=1"],
    ["shots", "shot_no=4", "is_own_goal=false", "is_own_goal=true"],
    ["shots", "shot_no=1", "situation='regular_play'", "situation='penalty'"],
    ["shots", "shot_no=3", "outcome='miss'", "outcome='goal'"],
    ["shots", "shot_no=2", "outcome='goal'", "outcome='saved'"],
    ["match_events", "seq=3", "player_id=103", "player_id=104"],
    ["match_events", "seq=3", "score_away=1", "score_away=0"],
    ["match_events", "seq=2", "score_home=NULL", "score_home=1"],
    ["match_events", "seq=7", "team_id=1", "team_id=2"],
    ["match_events", "seq=7", "minute_added=7", "minute_added=6"],
    ["match_coverage", "true", "shots='pending'", "shots='ok'"],
  ]) {
    await update(table, row, change);
    try {
      const one = await ask(events(ids[0]));
      assert.equal(one.body.data.events.length, 8, table + " " + change);
      if (table === "match_coverage") {
        assert.equal(one.statements.length, 2, "the sheet already says the shots are pending");
        const group = await ask("/api/matches/events?ids=" + ids[0] + ",m_aaaaa1");
        assert.equal(group.statements.length, 3, "pending shots need no further checks for a group either");
        assert.deepEqual(group.body.data[ids[0]], one.body);
      }
      assert.equal((await ask(curve(ids[0]))).status, 404, table + " " + change);
    } finally {
      await update(table, row, undo);
    }
  }
  assert.equal((await ask(events(ids[0]))).body.data.events.length, 6);
});

test("one bounded read for the affected matches of a season, none for a settled score", { skip }, async () => {
  await db.query(`INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
      SELECT 900000+i,1,2025,'pitchapi','finished',1,2,'2025-08-03' FROM generate_series(1,500) i;
    INSERT INTO core.match_coverage(season_id,match_id,events,shots)
      SELECT 2025,900000+i,'ok','ok' FROM generate_series(1,500) i;
    INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,player_id)
      SELECT 2025,900000+i,1,n,'goal',10*n,101 FROM generate_series(1,500) i CROSS JOIN generate_series(1,8) n;
    INSERT INTO core.shots(season_id,match_id,team_id,shot_no,outcome,minute,player_id)
      SELECT 2025,900000+i,1,n,'goal',10*n,101 FROM generate_series(1,500) i CROSS JOIN generate_series(1,8) n;
    ANALYZE core.matches; ANALYZE core.match_coverage; ANALYZE core.match_events; ANALYZE core.shots;`);
  const trace = [];
  const read = context.reader.read;
  const handle = createHandler({ versions: { strict: true }, read: (sql, args, ...rest) => {
    trace.push([sql, args]);
    return read(sql, args, ...rest);
  } });
  const ask = async path => {
    trace.length = 0;
    const r = await handle(new Request("https://api.test" + path));
    assert.equal(r.status, 200);
    return r.json();
  };
  const versions = async () => (await db.query(`SELECT match_id, seq, xmin, updated_at FROM core.match_events
      WHERE season_id=2025 AND match_id IN (890001,890002)
    UNION ALL SELECT match_id, shot_no, xmin, updated_at FROM core.shots
      WHERE season_id=2025 AND match_id IN (890001,890002) ORDER BY 1,2,4`)).rows;
  const before = await versions();
  for (const path of [events("m_aaaaa1"), curve("m_aaaaa1")]) {
    await ask(path);
    assert.equal(trace.length, 2);
  }
  const mixed = sheets + ",m_aaaaa1";
  const first = await ask(mixed);
  assert.deepEqual(await ask(mixed), first);
  assert.deepEqual(await versions(), before);
  assert.equal(trace.length, 4);
  const [sql, args] = trace.at(-1);
  assert.deepEqual([args[0], [...args[1]].sort()], [2025, [890001, 890002]]);
  await ask(curves + ",m_aaaaa1");
  assert.equal(trace.length, 3);
  const [forecastSql, [season, matches]] = trace.at(-1);
  assert.equal(forecastSql, sql);
  assert.deepEqual([season, [...matches].sort()], [2025, [890001, 890002]]);
  const diff = await read(`WITH grouped AS (SELECT to_jsonb(g) FROM (${sql}) g),
      singles AS (SELECT to_jsonb(s) FROM unnest($2::int[]) wanted(id)
        CROSS JOIN LATERAL (${sql.replaceAll("$2::int[]", "ARRAY[wanted.id]")}) s)
      (TABLE grouped EXCEPT ALL TABLE singles) UNION ALL (TABLE singles EXCEPT ALL TABLE grouped)`, args);
  assert.deepEqual(diff, []);
  const [{ "QUERY PLAN": [{ Plan }] }] = await read("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, args);
  const nodes = p => [p, ...(p.Plans ?? []).flatMap(nodes)];
  assert.equal(Plan["Temp Written Blocks"], 0);
  assert.equal(Plan["Actual Rows"], 2);
  const scans = nodes(Plan).filter(n => n["Actual Loops"] && /^(match_events|shots|match_coverage)_/.test(n["Relation Name"]));
  assert.ok(scans.some(n => n["Relation Name"].startsWith("shots_")));
  for (const n of scans) {
    assert.match(n["Relation Name"], /_s2025$/);
    assert.notEqual(n["Node Type"], "Seq Scan", n["Relation Name"]);
    assert.ok(n["Actual Rows"] * n["Actual Loops"] <= 16, n["Relation Name"]);
  }
});
